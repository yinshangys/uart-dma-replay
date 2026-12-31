/* UDR3: on-target streaming recovery on the KW407A. SRAM only. */
#include "FreeRTOS.h"
#include "task.h"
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
enum { N=128, IDLE=4, WIRE=1066, PACKETS=26, RUNS=16, SLOTS=24, MAX_FIFO=512 };
enum { CHIP=1, CLOCK, DWT, LINE, DMA, UART, IRQ, TIMEOUT, EVENTS, CAPACITY, FAULT,
       TAIL, ASSERTION, STACK, START, PRIORITY };
typedef struct { uint32_t entered, sampled, flags, rem, left, event, accepted, depth; } Event;
typedef struct { uint32_t tick, signals, got, start; } Read;
typedef struct { uint32_t tick; uint16_t seq; uint8_t length, pad; uint8_t payload[48]; } Packet;
typedef struct {
    uint32_t id, capacity, count, reads, start, idle, rx, packets;
    uint32_t alerts, refusals, markers, invalid, wake, peak, sr, dma;
    uint32_t final_rx, final_tx, rxcr, txcr, cr1, cr3, tick_start, tick_end;
    uint32_t busy_start, busy_end, pending, complete, last_parse, tx, reserved[2];
} Meta;
typedef struct {
    volatile Meta m;
    uint8_t tx[1068], rx[1068];
    volatile Event irq[SLOTS];
    volatile Read read[SLOTS];
    Packet packet[PACKETS];
    uint8_t pad[248];
} Trial;
typedef struct {
    volatile uint32_t magic, version, state, done, error, hz, baud, brr;
    volatile uint32_t chip, size, ring, packets, hash, line, start_ticks, end_ticks;
    volatile uint32_t rprio, uprio, maxpri, syscall, tick_hz, kernel, mode, af;
    volatile uint32_t water[3], od, pull, cycles, external, reserved;
    Trial trials[RUNS];
    uint8_t pad[97928-128-RUNS*5120];
} Report;
_Static_assert(sizeof(Meta)==128 && sizeof(Trial)==5120 && sizeof(Report)==97928, "UDR3 ABI");
__attribute__((section(".capture"))) static Report rep;
static StaticTask_t tcbs[2];
static StackType_t stacks[2][384];
static TaskHandle_t control, consumer;
static volatile uint8_t ring[N] __attribute__((aligned(4)));
static uint16_t storage[MAX_FIFO], snap[MAX_FIFO];
static udr_recovery pipe_rx;
static Trial *volatile current;
static volatile Meta *volatile m;
static udr_frame_decoder decoder;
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

/* Inject latency before reading the DMA flags. The RX and TX streams
 * continue uninterrupted. Schedule by IRQ ordinal, not by packet id. */
static unsigned delay_for(unsigned id,unsigned k) {
    if (id==1 && !k) return 32;
    if (id==2 && !k) return 64;
    if (id==3 && !k) return 80;
    if (id==4 && k==4) return 80;
    if (id==5 && (k==1 || k==8)) return 80;
    if (id==6 && !k) return 144;
    if (id==12 && k==2) return 80;
    return 0;
}
static void observe(unsigned flags,unsigned enter) {
    unsigned tick=CYC, rem=RXLEFT, left=TXLEFT;
    unsigned k=m->count;
    if (k>=SLOTS || rem>N) stop(EVENTS);
    udr_admission a=udr_recovery_push(&pipe_rx,ring,flags,rem);
    volatile Event *e=&current->irq[k];
    e->entered=enter; e->sampled=tick; e->flags=flags; e->rem=rem; e->left=left;
    e->event=a.event|(a.marker<<8); e->accepted=a.accepted; e->depth=a.depth;
    if (a.event==UDR_GAP_DMA) ++m->alerts;
    if (a.event==UDR_GAP_FIFO) ++m->refusals;
    if (a.depth>m->peak) m->peak=a.depth;
    m->count=k+1;
    if (flags==IDLE) m->idle=tick;
    BaseType_t sw=pdFALSE;
    vTaskNotifyGiveFromISR(consumer,&sw);
    portYIELD_FROM_ISR(sw);
    fence();
}
void DMA2_Stream2_IRQHandler(void) {
    unsigned enter=CYC;
    unsigned hold=delay_for(m->id,m->count)*FRAME;
    while (CYC-enter<hold) { }
    uint32_t raw=D(0)&RXFLAGS;
    D(8)=raw;
    if (!raw || raw&RXERR) stop(DMA);
    observe(raw>>20,enter);
}
void USART1_IRQHandler(void) {
    unsigned enter=CYC, sr=U(0);
    (void)U(4);
    m->sr=sr;
    if (sr&15u) stop(UART);
    if (!(sr&B(4)) || TXLEFT || !(sr&B(6))) stop(TAIL);
    observe(IDLE,enter);
}
static void receive_task(void *arg) {
    (void)arg;
    for (;;) {
        unsigned signals=ulTaskNotifyTake(pdTRUE,portMAX_DELAY);
        unsigned k=m->reads;
        if (k>=SLOTS) stop(EVENTS);
        if (!k && m->capacity==256) {
            unsigned start=CYC;
            m->busy_start=start;
            unsigned delay=m->id==11 ? 512 : 352;
            while (CYC-start < delay*FRAME) { }
            m->busy_end=CYC;
        }
        unsigned last=m->idle, tick=CYC;
        unsigned n=udr_recovery_take(&pipe_rx,snap,MAX_FIFO);
        unsigned offset=m->rx;
        if (offset+n>WIRE) stop(CAPACITY);
        volatile Read *r=&current->read[k];
        r->tick=tick; r->signals=signals; r->got=n; r->start=offset;
        m->reads=k+1; m->wake+=signals;
        for (unsigned j=0;j<n;j++) {
            unsigned word=snap[j];
            current->rx[offset+j]=(uint8_t)word;
            if (word>>8) ++m->markers;
            int result=udr_recovery_feed(&decoder,(uint16_t)word);
            if (result<0) ++m->invalid;
            if (result>0) {
                unsigned index=m->packets;
                if (index>=PACKETS) stop(CAPACITY);
                Packet *p=&current->packet[index];
                p->seq=decoder.seq; p->length=decoder.length;
                for (unsigned i=0;i<decoder.length;i++) p->payload[i]=decoder.payload[i];
                p->tick=CYC;
                m->packets=index+1;
            }
        }
        m->rx=offset+n;
        if (last) {
            m->last_parse=CYC;
            m->wake+=ulTaskNotifyTake(pdTRUE,0);
            m->complete=1;
            xTaskNotifyGive(control);
        }
    }
}

/* Only the supervisor knows the test vector. The receiver sees neither
 * the expected payload nor the nominal frame boundaries. */
static void prepare(Trial *trial,unsigned id) {
    for (unsigned k=0;k<PACKETS;k++) {
        uint8_t body[33];
        for (unsigned j=0;j<33;j++) body[j]=(uint8_t)(19+73*j+31*k);
        uint8_t *dst=trial->tx+41*k;
        if (udr_frame_encode(dst,41,(uint16_t)k,body,33)!=41) stop(CAPACITY);
        if ((id==7 && k==12) || (id==8 && (k==6 || k==7)) ||
            (id==12 && k==15) || (id==13 && k==19) || (id==14 && k==4)) {
            /* These test CRCs have a nonzero final encoded octet. */
            dst[39]^=1;
            if (!dst[39]) stop(START);
        }
        if ((id==9 && k==12) || (id==14 && k==14)) dst[40]=1;
    }
}

static void run(Trial *trial, unsigned id) {
    current=trial; m=&trial->m;
    m->id=id; m->capacity=(id==10 || id==11 || id==13) ? 256 : 512;
    m->tx=WIRE;
    prepare(trial,id);
    udr_frame_init(&decoder);
    if (!udr_recovery_init(&pipe_rx,storage,m->capacity,N)) stop(CAPACITY);
    U(12)=0; U(20)=0; RXCR &= ~1u; TXCR &= ~1u;
    uint32_t d=100000;
    while (((RXCR|TXCR)&1u) && --d) { }
    if (!d) stop(DMA);
    D(8)=RXFLAGS; D(12)=TXFLAGS; (void)U(0); (void)U(4);
    R(0xe000e284)=IRQMASK; R(0xe000e104)=IRQMASK;
    D(0x48)=D(0xc0)=(uint32_t)(uintptr_t)&U(4);
    D(0x4c)=(uint32_t)(uintptr_t)ring;
    D(0xc4)=(uint32_t)(uintptr_t)trial->tx;
    D(0x54)=D(0xcc)=0; RXLEFT=N; TXLEFT=WIRE;
    RXCR=(4u<<25)|B(16)|B(10)|B(8)|B(4)|B(3)|B(2)|B(1)|1u;
    TXCR=(4u<<25)|B(10)|B(6)|1u;
    U(8)=DIV; U(16)=0; U(20)=B(6)|B(3);
    m->tick_start=xTaskGetTickCount();
    taskENTER_CRITICAL();
    U(12)=B(13)|B(4)|B(3)|B(2);
    m->start=CYC;
    U(20)=B(7)|B(6)|B(3);
    m->cr1=U(12); m->cr3=U(20); m->txcr=TXCR; m->rxcr=RXCR;
    taskEXIT_CRITICAL();
    if (!ulTaskNotifyTake(pdTRUE,pdMS_TO_TICKS(2000))) stop(TIMEOUT);
    m->tick_end=xTaskGetTickCount(); m->dma=D(4)&TXFLAGS;
    m->final_rx=RXLEFT; m->final_tx=TXLEFT; m->pending=pipe_rx.pending;
    if (!m->complete || m->wake!=m->count) stop(EVENTS);
    if (m->dma!=(B(26)|B(27)) || m->final_tx || (D(0)&RXFLAGS) ||
        m->final_rx!=N-WIRE%N) stop(DMA);
    R(0xe000e184)=IRQMASK;
    fence();
    U(12)=0; RXCR &= ~1u;
}
static void supervisor(void *arg) {
    (void)arg;
    rep.start_ticks=xTaskGetTickCount();
    for (unsigned j=0;j<RUNS;j++) {
        run(&rep.trials[j],j);
        ++rep.done;
    }
    rep.end_ticks=xTaskGetTickCount();
    rep.water[0]=uxTaskGetStackHighWaterMark(control);
    rep.water[1]=uxTaskGetStackHighWaterMark(consumer);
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
    rep.magic=0x33524455u; /* UDR3 */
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
    consumer=xTaskCreateStatic(receive_task,"RX",384,0,1,stacks[1],&tcbs[1]);
    control=xTaskCreateStatic(supervisor,"Test",384,0,3,stacks[0],&tcbs[0]);
    if (!consumer || !control) stop(START);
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
