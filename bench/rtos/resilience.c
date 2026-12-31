/* resilience | temporary KW407A SRAM experiment */
#include "FreeRTOS.h"
#include "task.h"
#include "rx_fault.h"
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
enum { N=128, WIRE=1066, PACKETS=26, RUNS=48, MAX_FIFO=256 };
#define RC ((4u<<25)|B(16)|B(10)|B(8)|B(4)|B(3)|B(2)|B(1))
#define TC ((4u<<25)|B(10)|B(6))
#define SERIAL (B(13)|B(3)|B(2))
#define LINK (B(6)|B(3))
enum { CHIP=1, CLOCK, DWT, LINE, DMA, UART, IRQ, TIMEOUT, EVENTS, CAPACITY, FAULT,
       TAIL, ASSERTION, STACK, START, PRIORITY };

typedef struct {
    uint32_t seq, split, cause, before, observed, sr, dr, armed;
    uint32_t ndtr, attempts, dma_status, flags, discarded, rxcr, after, source;
} Incident;
typedef struct { uint32_t tick, seq, digest; } Packet;
typedef struct {
    volatile uint32_t id, seed, start, end, n, rx, count, errors;
    volatile uint32_t markers, alerts, refusals, incidents, retries, restarts, failures, pending;
    volatile uint32_t irq, peak, tails, pops, dma, sr, tx, final_ndtr;
    volatile uint32_t tick_start, tick_end, watermark, rx_hash, tx_hash, state, cycles, reserved;
    volatile Incident fault[2];
    uint8_t bytes[1068];
    Packet packets[26];
    uint8_t pad[364];
} Trial;
typedef struct {
    volatile uint32_t magic, version, state, done, error, hz, baud, brr;
    volatile uint32_t chip, size, ring, packets, hash, line, start_ticks, end_ticks;
    volatile uint32_t rprio, uprio, maxpri, syscall, tick_hz, kernel, mode, af;
    volatile uint32_t water[3], od, pull, cycles, external, reserved;

    Trial trials[RUNS];
    uint8_t pad[97928-128-RUNS*2000];
} Report;
_Static_assert(sizeof(Trial)==2000 && sizeof(Report)==97928, "UDR4 ABI");
__attribute__((section(".capture"))) static Report rep;
static StaticTask_t tcbs[2];
static StackType_t stacks[2][384];
static TaskHandle_t control, consumer;
static volatile uint8_t ring[N] __attribute__((aligned(4)));
static uint16_t storage[MAX_FIFO], snap[MAX_FIFO];
static udr_recovery pipe_rx;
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

static Trial *volatile t;
static uint8_t tx[WIRE] __attribute__((aligned(4)));
static udr_frame_decoder decoder;
static udr_fault fault;

static uint32_t digest(const uint8_t *s,unsigned n) {
    uint32_t h=2166136261u;
    for (unsigned j=0;j<n;j++) h=(h^s[j])*16777619u;
    return h;
}
static uint32_t next(uint32_t *p) {
    uint32_t x=*p;
    x^=x<<13; x^=x>>17; x^=x<<5;
    return *p=x;
}
static void wait_cycles(uint32_t n) {
    unsigned a=CYC;
    while (CYC-a<n) { }
}
static void wait_sr(unsigned mask) {
    unsigned a=CYC;
    while ((U(0)&mask)!=mask) if (CYC-a>HZ/5) stop(TIMEOUT);
}
static void disable_rx(void) {
    /* Disabling EN can itself raise TC. Retire it while masked. */
    R(0xe000e184)=B(26);
    fence();
    U(20)=B(3);
    RXCR&=~1u;
    unsigned a=CYC;
    while (RXCR&1u) if (CYC-a>4096) stop(DMA);
    D(8)=RXFLAGS;
    R(0xe000e284)=B(26);
    fence();
}
static void arm(void) {
    D(0x48)=(uint32_t)(uintptr_t)&U(4);
    D(0x4c)=(uint32_t)(uintptr_t)ring;
    D(0x54)=0;
    RXLEFT=N;
    RXCR=RC|1u;
    fence();
    if (!(RXCR&1u) || RXLEFT!=N) stop(DMA);
    R(0xe000e104)=B(26);
}
static void push(unsigned flags) {
    unsigned n=RXLEFT;
    if (n>N || fault.state!=UDR_RX_RUNNING) stop(EVENTS);
    udr_admission a=udr_recovery_push(&pipe_rx,ring,flags,n);
    if (a.event==UDR_GAP_DMA) t->alerts++;
    if (a.event==UDR_GAP_FIFO) t->refusals++;
    if (a.depth>t->peak) t->peak=a.depth;
}
void DMA2_Stream2_IRQHandler(void) {
    unsigned raw=D(0)&RXFLAGS;
    D(8)=raw;
    if (!raw || (raw&RXERR)) stop(DMA);
    ++t->irq;
    push(raw>>20);
    BaseType_t sw=pdFALSE;
    vTaskNotifyGiveFromISR(consumer,&sw);
    portYIELD_FROM_ISR(sw);
    fence();
}
static void receive_task(void *arg) {
    (void)arg;
    for (;;) {
        (void)ulTaskNotifyTake(pdTRUE,portMAX_DELAY);
        unsigned n=udr_recovery_take(&pipe_rx,snap,MAX_FIFO);
        ++t->pops;
        unsigned r=t->rx;
        if (r+n>WIRE) stop(CAPACITY);
        for (unsigned j=0;j<n;j++) {
            unsigned word=snap[j];
            t->bytes[r+j]=(uint8_t)word;
            if (word>>8) ++t->markers;
            int status=udr_recovery_feed(&decoder,(uint16_t)word);
            if (status<0) ++t->errors;
            if (status>0) {
                unsigned k=t->count;
                if (k>=PACKETS || decoder.length!=33) stop(CAPACITY);
                Packet *p=&t->packets[k];
                p->tick=CYC;
                p->seq=decoder.seq;
                p->digest=digest(decoder.payload,decoder.length);
                t->count=k+1;
            }
        }
        t->rx=r+n;
    }
}
/* One TX segment. No further bytes can arrive after the terminal idle.
 * The RX task runs above the supervisor and drains the last partial block. */
static void burst(unsigned from, unsigned end) {
    if (from>=end || end>WIRE || (TXCR&1u)) stop(START);
    D(12)=TXFLAGS;
    D(0xc0)=(uint32_t)(uintptr_t)&U(4);
    D(0xc4)=(uint32_t)(uintptr_t)(tx+from);
    D(0xcc)=B(2); /* TX FIFO with single-beat transfers */
    TXLEFT=end-from;
    TXCR=TC|1u;
    fence();
    wait_cycles(96);
    U(20)=LINK|B(7);
    unsigned a=CYC;
    while (TXLEFT || (TXCR&1u)) if (CYC-a>HZ/5) stop(TIMEOUT);
    wait_sr(B(6)|B(4));
    U(20)=LINK;
    t->sr=U(0);
    (void)U(4);
    if (t->sr&15u) stop(UART);
    t->dma=D(4)&TXFLAGS;
    if ((D(0)&RXFLAGS) || t->dma!=(B(26)|B(27))) stop(TAIL);
    taskENTER_CRITICAL();
    push(UDR_END);
    ++t->tails;
    t->final_ndtr=RXLEFT;
    t->tx+=end-from;
    taskEXIT_CRITICAL();
    xTaskNotifyGive(consumer);
    if (atomic_load(&pipe_rx.produced)!=atomic_load(&pipe_rx.consumed)) stop(EVENTS);
}
/* Feed three real characters with DMAR suppressed, or request a USART
 * break. The wire is quiet on both sides of each programmed incident. */
static void incident(volatile Incident *e,unsigned seq,unsigned split,unsigned cause,
                     unsigned retry) {
    e->seq=seq; e->split=split; e->cause=cause; e->before=CYC;
    disable_rx();
    e->dma_status=D(0)&RXFLAGS;
    if (cause==UDR_FAULT_ORE) {
        e->source=1;
        for (unsigned j=0;j<3;j++) {
            wait_sr(B(7));
            U(4)=tx[split+j];
        }
        wait_sr(B(6));
        e->discarded=3; t->tx+=3;
    } else if (cause==UDR_FAULT_FE) {
        e->source=1;
        U(12)=SERIAL|1u;
        wait_cycles(3*FRAME);
        wait_sr(B(6));
    } else if (cause==UDR_FAULT_TIMEOUT) {
        e->source=2;
        wait_cycles(HZ/200);
    } else {
        /* Exercise the fault entry without fabricating register bits. */
        e->source=3;
    }
    unsigned sr=U(0);
    unsigned dr=U(4);
    e->observed=CYC;
    e->sr=sr; e->dr=dr;
    unsigned flags=e->source==1 ? sr&15u : cause;
    e->flags=flags;
    if (!flags || flags!=cause || (e->source!=1 && (sr&15u))) stop(UART);
    if (udr_fault_raise(&fault,flags)!=UDR_RX_BLOCKED) stop(START);
    /* Optional transient driver-busy outcomes before hardware is ready. */
    for (unsigned j=0;j<retry;j++) {
        if (udr_fault_step(&fault,&pipe_rx,0)!=UDR_RX_BLOCKED) stop(START);
        wait_cycles(2*FRAME);
    }
    (void)U(0); (void)U(4);
    arm();
    e->ndtr=RXLEFT;
    e->rxcr=RXCR;
    if (udr_fault_step(&fault,&pipe_rx,1)!=UDR_RX_RUNNING) stop(START);
    U(20)=LINK;
    e->after=U(0);
    e->attempts=fault.attempts;
    e->armed=CYC;
}
static void run(Trial *trial,unsigned j,uint32_t *seed) {
    static const unsigned schedule[]={0,8,2,16,4,32,8,16};
    t=trial;
    t->id=j; t->seed=*seed;
    unsigned id=j%8u, n=id==0?0:(id<6?1:2);
    t->n=n;
    if (!udr_recovery_init(&pipe_rx,storage,MAX_FIFO,N) || !udr_fault_init(&fault,3)) stop(START);
    udr_frame_init(&decoder);
    t->tx_hash=digest(tx,WIRE);
    U(12)=0;
    disable_rx();
    (void)U(0); (void)U(4);
    U(8)=DIV; U(16)=0;
    arm();
    U(20)=LINK; U(12)=SERIAL;
    t->tick_start=xTaskGetTickCount(); t->start=CYC;
    unsigned from=0;
    for (unsigned i=0;i<n;i++) {
        unsigned seq=(i?14:2)+next(seed)%6u;
        unsigned split=seq*41u+1u+next(seed)%35u;
        burst(from,split);
        unsigned cause=i ? (id==6?2:8) : schedule[id];
        incident(&t->fault[i],seq,split,cause,(id==7&&!i)?2:0);
        from=split+t->fault[i].discarded;
    }
    burst(from,WIRE);
    t->end=CYC;
    t->tick_end=xTaskGetTickCount();
    t->cycles=t->end-t->start;
    U(12)=0;
    disable_rx();
    t->incidents=fault.incidents; t->retries=fault.retries; t->restarts=fault.restarts;
    t->failures=fault.failures; t->pending=pipe_rx.pending; t->state=fault.state;
    t->watermark=uxTaskGetStackHighWaterMark(consumer);
    t->rx_hash=digest(t->bytes,t->rx);
}
static void supervisor(void *arg) {
    (void)arg;
    uint32_t seed=0x407a1301u ^ RTOS_BAUD;
    rep.external=seed;
    for (unsigned k=0;k<PACKETS;k++) {
        uint8_t body[33];
        for (unsigned j=0;j<33;j++) body[j]=(uint8_t)(19+73*j+31*k);
        if (udr_frame_encode(tx+k*41,41,k,body,33)!=41) stop(START);
    }
    rep.start_ticks=xTaskGetTickCount();
    for (unsigned i=0;i<RUNS;i++) {
        run(&rep.trials[i],i,&seed);
        rep.done=i+1;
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
    rep.magic=0x34524455u;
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
    consumer=xTaskCreateStatic(receive_task,"RX",384,0,2,stacks[1],&tcbs[1]);
    control=xTaskCreateStatic(supervisor,"Test",384,0,1,stacks[0],&tcbs[0]);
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
    [16+37]=unexpected, [16+58]=DMA2_Stream2_IRQHandler
};
