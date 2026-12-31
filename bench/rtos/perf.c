/* UDRP: five receive paths on KW407A, 16 MHz, same 1066-byte wire image. SRAM only. */
#include "FreeRTOS.h"
#include "task.h"
#include "rx_fifo.h"
#include "rx_recovery.h"
#include <stdint.h>
#define R(x) (*(volatile uint32_t *)(uintptr_t)(x))
#define B(n) (1u << (n))
#define GPIO(x) R(0x40020400u+(x))
#define U(x) R(0x40011000u+(x))
#define D(x) R(0x40026400u+(x))
#define RXCR D(0x40)
#define RXLEFT D(0x44)
#define TXCR D(0xb8)
#define TXLEFT D(0xbc)
#define RXERR (B(16)|B(18)|B(19))
#define RXFLAGS (RXERR|B(20)|B(21))
#define TXFLAGS (B(22)|B(24)|B(25)|B(26)|B(27))
#define CYC R(0xe0001004)
#define IRQMASK (B(26)|B(5))
#define PRIO(i) (*(volatile uint8_t *)(uintptr_t)(0xe000e400u+(i)))
#define HZ 16000000u
#define DIV ((HZ + RTOS_BAUD/2u)/RTOS_BAUD)
#define FRAME (10u*DIV)
enum { N=128, IDLE=4, WIRE=1066, PACKETS=26, RUNS=15, MAX_FIFO=512, SLOTS=1120,
       CAL=8192, WAIT_MS=(WIRE+4)*FRAME/16000u+6u };
enum { POLL, RXNE, NOTIFY, FIFO, FRAMED };
enum { CHIP=1, CLOCK, DWT, LINE, DMA, UART, IRQ, TIMEOUT, EVENTS, CAPACITY, FAULT,
       TAIL, ASSERTION, STACK, START, PRIORITY };

typedef struct {
    uint32_t id, mode, repeat, tx, rx, start, end, idle_iterations;
    uint32_t irq_count, irq_sum, irq_max, uart_irqs, dma_irqs, reads, wake, peak;
    uint32_t errors, ore_count, dma_errors, dropped, packets, invalid, markers, timeout;
    uint32_t sr, dma, final_rx, final_tx, rxcr, txcr, cr1, cr3;
    uint32_t tick_start, tick_end, ram_bytes, complete, idle_tick, fifo_capacity, alerts, reserved;
} Meta;
typedef struct { uint16_t seq; uint8_t length, payload[33]; } Packet;
typedef struct {
    volatile Meta m;
    uint8_t tx[1068], rx[1068];
    volatile uint16_t durations[SLOTS];
    Packet packets[PACKETS];
    uint8_t pad[928];
} Trial;
typedef struct {
    volatile uint32_t magic, version, state, done, error, hz, baud, brr;
    volatile uint32_t chip, size, ring, packets, hash, line, start_ticks, end_ticks;
    volatile uint32_t rprio, uprio, maxpri, syscall, tick_hz, kernel, mode, af;
    volatile uint32_t water[2], iterations, od, pull, cycles, calibration, reserved;
    Trial trials[RUNS];
    uint8_t pad[97928-128-RUNS*6400];
} Report;
_Static_assert(sizeof(Meta)==160 && sizeof(Packet)==36 && sizeof(Trial)==6400 &&
               sizeof(Report)==97928, "UDRP ABI");
__attribute__((section(".capture"))) static Report rep;
static StaticTask_t tcbs[2];
static StackType_t stacks[2][384];
static TaskHandle_t control, monitor;
static uint8_t ring[N] __attribute__((aligned(4)));
static uint8_t plain[MAX_FIFO];
static uint16_t storage[MAX_FIFO], snap[MAX_FIFO];
static udr_fifo q;
static udr_recovery pipe_rx;
static udr_frame_decoder decoder;
static Trial *volatile current;
static volatile Meta *volatile m;
static volatile unsigned progress;
static unsigned cursor;
static inline void fence(void) { __asm volatile("dsb" ::: "memory"); }
__attribute__((noreturn)) static void stop(uint32_t code) {
    __asm volatile("cpsid i\nisb" ::: "memory");
    if (code==0 || (code>=LINE && code!=FAULT)) {
        U(12)=0;
        RXCR &= ~1u; TXCR &= ~1u;
        GPIO(0) &= ~0x3000u; GPIO(12) &= ~0x3000u;
    }
    rep.error=code;
    fence(); rep.state=code?3:2; fence();
    for (;;) __asm volatile("wfi");
}
void udr_assert(unsigned line) { rep.line=line; stop(ASSERTION); }
void vApplicationStackOverflowHook(TaskHandle_t t,char *name) {
    (void)t; (void)name; stop(STACK);
}
static void unexpected(void) { stop(FAULT); }

/* Fixed instruction loop for calibration and all idle intervals. Only the
 * monitor writes progress during a trial. Preemption anywhere inside the
 * loop is harmless: snapshots never reset progress, and subtraction wraps. */
__attribute__((noinline)) static void spin(void) {
    unsigned v, n=CAL;
    __asm volatile("1: ldr %0,[%2]\n"
                   "adds %0,%0,#1\n"
                   "str %0,[%2]\n"
                   "subs %1,%1,#1\n"
                   "bne 1b\n"
                   : "=&r"(v), "+&r"(n) : "r"(&progress) : "cc","memory");
}
static void background(void *arg) {
    (void)arg;
    for (;;) spin();
}
static void calibrate(void) {
    taskENTER_CRITICAL();
    unsigned before=progress, a=CYC;
    spin();
    unsigned elapsed=CYC-a;
    if (progress-before!=CAL || elapsed<CAL) stop(DWT);
    rep.iterations=CAL; rep.calibration=elapsed;
    taskEXIT_CRITICAL();
}
static void notify_rx(void) {
    BaseType_t sw=pdFALSE;
    vTaskNotifyGiveFromISR(control,&sw);
    portYIELD_FROM_ISR(sw);
}
/* Each ISR's body interval excludes exception entry/return, this final
 * sample's write to the report and handler epilogue. Both IRQs have the
 * same preemption priority. Busy time additionally includes these costs. */
static inline void trace_irq(unsigned begin) {
    unsigned k=m->irq_count;
    if (k>=SLOTS) stop(EVENTS);
    m->irq_count=k+1;
    unsigned elapsed=CYC-begin;
    if (elapsed>65535) stop(EVENTS);
    current->durations[k]=(uint16_t)elapsed;
}
/* ISR owner for FIFO and FRAMED. NOTIFY reads NDTR only in the task. */
static void boundary(unsigned flags) {
    if (m->mode==NOTIFY) return;
    unsigned rem=RXLEFT;
    if (rem>N) stop(DMA);
    __asm volatile("dmb" ::: "memory");
    if (m->mode==FIFO) {
        unsigned at=(N-rem)%N;
        if (at<cursor) {
            udr_fifo_push(&q,ring+cursor,N-cursor);
            cursor=0;
        }
        if (at!=cursor) udr_fifo_push(&q,ring+cursor,at-cursor);
        cursor=at;
    } else {
        udr_admission a=udr_recovery_push(&pipe_rx,ring,flags,rem);
        if (a.event) ++m->alerts;
        if (a.depth>m->peak) m->peak=a.depth;
    }
}
void DMA2_Stream2_IRQHandler(void) {
    unsigned begin=CYC;
    unsigned flags=D(0)&RXFLAGS;
    D(8)=flags;
    m->dma_errors|=flags&RXERR;
    if (flags&(B(20)|B(21))) boundary(flags>>20);
    ++m->dma_irqs;
    notify_rx();
    fence();
    trace_irq(begin);
}
static inline void status(unsigned sr, unsigned data) {
    if (sr&15u) {
        m->errors|=sr&15u;
        if (sr&B(3)) ++m->ore_count;
    }
    if ((sr&B(5)) && m->mode<=RXNE) {
        unsigned count=m->rx;
        if (count>=WIRE) stop(CAPACITY);
        current->rx[count]=(uint8_t)data;
        m->rx=count+1;
    }
}
void USART1_IRQHandler(void) {
    unsigned begin=CYC, sr=U(0), data=U(4);
    status(sr,data);
    if ((sr&0xd0u)==0xd0u && !TXLEFT) {
        m->sr=sr;
        m->idle_tick=begin;
        if (m->mode>=NOTIFY) boundary(IDLE);
        notify_rx();
    }
    trace_irq(begin);
}
static void poll_wire(void) {
    unsigned begin=m->start;
    for (;;) {
        unsigned sr=U(0);
        if (sr&63u) {
            unsigned data=U(4);
            status(sr,data);
            if ((sr&0xd0u)==0xd0u && !TXLEFT) {
                m->sr=sr;
                m->idle_tick=CYC;
                return;
            }
        }
        if (CYC-begin>WAIT_MS*16000u) { m->timeout=1; return; }
    }
}
static void accept_word(uint16_t word) {
    if (word>>8) ++m->markers;
    int result=udr_recovery_feed(&decoder,word);
    if (result<0) ++m->invalid;
    if (result>0) {
        unsigned index=m->packets;
        if (index>=PACKETS || decoder.length>33) stop(CAPACITY);
        Packet *p=&current->packets[index];
        p->seq=decoder.seq; p->length=decoder.length;
        for (unsigned i=0;i<decoder.length;i++) p->payload[i]=decoder.payload[i];
        m->packets=index+1;
    }
}
static void drain(void) {
    unsigned used=m->rx;
    ++m->reads;
    if (m->mode==NOTIFY) {
        unsigned rem=RXLEFT;
        if (rem>N) stop(DMA);
        __asm volatile("dmb" ::: "memory");
        unsigned at=(N-rem)%N;
        uint8_t *out=current->rx;
        while (cursor!=at) {
            if (used>=WIRE) stop(CAPACITY);
            out[used++]=ring[cursor];
            cursor=(cursor+1)%N;
        }
    } else if (m->mode==FIFO) {
        used+=udr_fifo_pop(&q,current->rx+used,WIRE-used);
    } else {
        unsigned n=udr_recovery_take(&pipe_rx,snap,MAX_FIFO);
        if (used+n>WIRE) stop(CAPACITY);
        uint8_t *out=current->rx;
        for (unsigned i=0;i<n;i++) {
            out[used++]=(uint8_t)snap[i];
            accept_word(snap[i]);
        }
    }
    m->rx=used;
}
static void receive(unsigned mode) {
    if (mode==POLL) { poll_wire(); return; }
    for (;;) {
        unsigned signals=ulTaskNotifyTake(pdTRUE,pdMS_TO_TICKS(WAIT_MS));
        if (!signals) { m->timeout=1; return; }
        unsigned last=m->idle_tick;
        if (mode>=NOTIFY) {
            m->wake+=signals;
            drain();
            if (last) m->wake+=ulTaskNotifyTake(pdTRUE,0);
        }
        if (last) return;
    }
}

static void prepare(Trial *trial) {
    for (unsigned k=0;k<PACKETS;k++) {
        uint8_t body[33];
        for (unsigned j=0;j<33;j++) body[j]=(uint8_t)(19+73*j+31*k);
        if (udr_frame_encode(trial->tx+41*k,41,(uint16_t)k,body,33)!=41) stop(CAPACITY);
    }
}

static void run(Trial *trial,unsigned id) {
    static const unsigned buffers[]={0,0,N,N+MAX_FIFO,N+sizeof(storage)+sizeof(snap)};
    current=trial; m=&trial->m;
    unsigned mode=id%5;
    m->id=id; m->mode=mode; m->repeat=id/5; m->tx=WIRE;
    m->ram_bytes=buffers[mode]; m->fifo_capacity=mode>=FIFO?MAX_FIFO:0;
    cursor=0;
    prepare(trial);
    if (mode==FIFO && !udr_fifo_init(&q,plain,MAX_FIFO)) stop(CAPACITY);
    if (mode==FRAMED) {
        udr_frame_init(&decoder);
        if (!udr_recovery_init(&pipe_rx,storage,MAX_FIFO,N)) stop(CAPACITY);
    }
    U(12)=0; U(20)=0; RXCR &= ~1u; TXCR &= ~1u;
    uint32_t d=100000;
    while (((RXCR|TXCR)&1u) && --d) { }
    if (!d) stop(DMA);
    D(8)=RXFLAGS; D(12)=TXFLAGS; (void)U(0); (void)U(4);
    R(0xe000e284)=IRQMASK;
    (void)ulTaskNotifyTake(pdTRUE,0);
    R(0xe000e104)=mode==POLL?0:mode==RXNE?B(5):IRQMASK;
    D(0x48)=D(0xc0)=(uint32_t)(uintptr_t)&U(4);
    D(0x4c)=(uint32_t)(uintptr_t)ring;
    D(0xc4)=(uint32_t)(uintptr_t)trial->tx;
    D(0x54)=D(0xcc)=0; RXLEFT=mode>=NOTIFY?N:0; TXLEFT=WIRE;
    RXCR=mode>=NOTIFY?(4u<<25)|B(16)|B(10)|B(8)|B(4)|B(3)|B(2)|B(1)|1u:0;
    TXCR=(4u<<25)|B(10)|B(6)|1u;
    unsigned config=B(3)|(mode>=NOTIFY?B(6):0);
    unsigned cr1=B(13)|B(3)|B(2)|(mode!=POLL?B(4):0)|(mode==RXNE?B(5):0);
    U(8)=DIV; U(16)=0; U(20)=config;
    m->tick_start=xTaskGetTickCount();
    taskENTER_CRITICAL();
    m->txcr=TXCR; m->rxcr=RXCR;
    unsigned idle_before=progress;
    U(12)=cr1;
    m->start=CYC;
    U(20)=B(7)|config;
    m->cr1=U(12); m->cr3=U(20);
    taskEXIT_CRITICAL();
    receive(mode);
    taskENTER_CRITICAL();
    m->end=CYC;
    m->idle_iterations=progress-idle_before;
    R(0xe000e184)=IRQMASK;
    fence();
    m->dma=D(4)&TXFLAGS;
    m->final_rx=RXLEFT; m->final_tx=TXLEFT;
    U(12)=0; RXCR &= ~1u; TXCR &= ~1u;
    taskEXIT_CRITICAL();
    m->tick_end=xTaskGetTickCount();
    m->uart_irqs=m->irq_count-m->dma_irqs;
    if (mode==FIFO) { m->peak=q.peak; m->dropped=q.dropped; }
    if (mode==FRAMED) m->dropped=WIRE-m->rx;
    for (unsigned i=0;i<m->irq_count;i++) {
        unsigned n=trial->durations[i];
        m->irq_sum+=n;
        if (n>m->irq_max) m->irq_max=n;
    }
    m->complete=1;
}
static void supervisor(void *arg) {
    (void)arg;
    calibrate();
    rep.start_ticks=xTaskGetTickCount();
    for (unsigned j=0;j<RUNS;j++) {
        run(&rep.trials[j],j);
        ++rep.done;
    }
    rep.end_ticks=xTaskGetTickCount();
    rep.water[0]=uxTaskGetStackHighWaterMark(control);
    rep.water[1]=uxTaskGetStackHighWaterMark(monitor);
    uint32_t sum=2166136261u;
    volatile uint8_t *data=(volatile uint8_t *)&rep;
    for (unsigned k=128;k<sizeof rep;k++) sum=(sum^data[k])*16777619u;
    rep.hash=sum; rep.cycles=CYC;
    stop(0);
}

extern uint32_t _sbss[], _ebss[];
extern void vPortSVCHandler(void), xPortPendSVHandler(void), xPortSysTickHandler(void);
__attribute__((used,noreturn)) void boot(void) {
    for (volatile uint32_t *p=_sbss;p<_ebss;++p) *p=0;
    volatile uint8_t *raw=(volatile uint8_t *)&rep;
    for (unsigned k=0;k<sizeof rep;k++) raw[k]=0;
#ifdef UDR_PERF_O2
    rep.magic=0x46524455u; /* UDRF */
#else
    rep.magic=0x50524455u; /* UDRP */
#endif
    rep.version=1; rep.state=1; rep.size=sizeof rep;
    rep.chip=R(0xe0042000);
    if ((rep.chip&0xfff)!=0x413) stop(CHIP);
    if (R(0x40023808)&0xfcffu) stop(CLOCK);
    rep.hz=HZ; rep.baud=RTOS_BAUD; rep.brr=DIV;
    rep.ring=N; rep.packets=PACKETS;
    rep.maxpri=configMAX_PRIORITIES; rep.syscall=configMAX_SYSCALL_INTERRUPT_PRIORITY;
    rep.tick_hz=configTICK_RATE_HZ;
    rep.kernel=(tskKERNEL_VERSION_MAJOR<<16)|(tskKERNEL_VERSION_MINOR<<8)|tskKERNEL_VERSION_BUILD;
    R(0xe000ed08)=0x20000000u; R(0xe000ed0c)=0x05fa0000u;
    R(0xe000edfc)|=B(24); CYC=0; R(0xe0001000)|=1; fence();
    uint32_t a=CYC;
    fence(); if (CYC==a) stop(DWT);
    R(0x40023830)|=B(22)|B(1); R(0x40023844)|=B(4);
    (void)R(0x40023830);
    GPIO(4)|=B(6);
    GPIO(0x20)=(GPIO(0x20)&0xf0ffffffu)|0x07000000u;
    GPIO(12)=(GPIO(12)&~0x3000u)|0x1000u;
    for (volatile unsigned k=0;k<2000;k++) { }
    if (!(GPIO(16)&B(6))) stop(LINE);
    GPIO(0)=(GPIO(0)&~0x3000u)|0x2000u;
    rep.mode=(GPIO(0)>>12)&15; rep.od=(GPIO(4)>>6)&1;
    rep.pull=(GPIO(12)>>12)&3; rep.af=(GPIO(0x20)>>24)&15;
    PRIO(58)=0x60; PRIO(37)=0x60;
    rep.rprio=PRIO(58); rep.uprio=PRIO(37);
    if (rep.rprio!=0x60 || rep.uprio!=0x60) stop(PRIORITY);
    monitor=xTaskCreateStatic(background,"Spare",384,0,1,stacks[1],&tcbs[1]);
    control=xTaskCreateStatic(supervisor,"Test",384,0,3,stacks[0],&tcbs[0]);
    if (!monitor || !control) stop(START);
    vTaskStartScheduler();
    stop(START);
}
__attribute__((naked,noreturn)) void Reset_Handler(void) {
    __asm volatile("cpsid i\nldr r0, =0x20008000\nmsr msp,r0\n"
                   "movs r0,#0\nmsr control,r0\nmsr basepri,r0\n"
                   "ldr r1, =0xe000ed88\nldr r2, =0x00f00000\nstr r2, [r1]\ndsb\nisb\nb boot");
}
typedef void (*Vector)(void);
__attribute__((section(".vectors"),used)) const Vector vectors[75]={
    [0]=(Vector)0x20008000u, [1]=Reset_Handler,
    [2]=unexpected, [3]=unexpected, [4]=unexpected, [5]=unexpected, [6]=unexpected,
    [11]=vPortSVCHandler,[14]=xPortPendSVHandler,[15]=xPortSysTickHandler,
    [16+37]=USART1_IRQHandler, [16+58]=DMA2_Stream2_IRQHandler
};
