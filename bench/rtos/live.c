/* live | temporary KW407A SRAM experiment */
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
#define LINK (B(6)|B(3)|B(0))
#define ACTIVE (LINK|B(7))
enum { CHIP=1, CLOCK, DWT, LINE, DMA, UART, IRQ, TIMEOUT, EVENTS, CAPACITY, FAULT,
       TAIL, ASSERTION, STACK, START, PRIORITY };

typedef struct {
    uint32_t trigger_k, admitted_before, cause, trigger, observed, sr, dr, armed;
    uint32_t ndtr, attempts, startleft, oreleft, armleft, rxcr, after, rem_snapshot;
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
_Static_assert(sizeof(Trial)==2000 && sizeof(Report)==97928, "UDRL ABI");
__attribute__((section(".capture"))) static Report rep;
static StaticTask_t tcbs[2];
static StackType_t stacks[2][384];
static TaskHandle_t control, consumer;
static volatile uint8_t ring[N] __attribute__((aligned(4)));
static uint16_t storage[MAX_FIFO], snap[MAX_FIFO];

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
#include "udr_port.h"
static udr_port port;
static volatile unsigned scheduled, observed;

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

/* The sender runs without pauses. The test harness can stop the RX stream
 * at a selected DMA boundary, but never calls the UART handler directly. */
static void mask_rx(void) {
    R(0xe000e184)=B(26);
    fence();
    RXCR&=~1u;
    unsigned start=CYC;
    while (RXCR&1u) if (CYC-start>4096) stop(DMA);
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
void DMA2_Stream2_IRQHandler(void) {
    unsigned raw=D(0)&RXFLAGS;
    D(8)=raw;
    unsigned rem=RXLEFT;
    if (!raw || (raw&RXERR) || rem>N) stop(DMA);
    unsigned k=++t->irq;
    if (udr_port_irq(&port,raw>>20,rem)!=UDR_ADMITTED) stop(EVENTS);
    if (scheduled<t->n && k==t->fault[scheduled].trigger_k) {
        volatile Incident *e=&t->fault[scheduled++];
        e->admitted_before=port.input.accepted;
        e->rem_snapshot=rem; e->startleft=TXLEFT;
        e->trigger=CYC;
        mask_rx();
    }
    BaseType_t sw=pdFALSE;
    vTaskNotifyGiveFromISR(consumer,&sw);
    portYIELD_FROM_ISR(sw);
    fence();
}
void USART1_IRQHandler(void) {
    unsigned sr=U(0);
    if (!(sr&15u)) return;   /* a second pending vector after acknowledgement */
    unsigned stamp=CYC;
    U(20)=B(7)|B(3);  /* leave TX DMA on */
    if (observed>=t->n || observed>=scheduled) stop(UART);
    volatile Incident *e=&t->fault[observed++];
    e->observed=stamp; e->sr=sr; e->oreleft=TXLEFT;
    e->dr=U(4); e->cause=sr&15u;
    if (udr_port_fault(&port,e->cause)!=UDR_RX_BLOCKED) stop(START);
    arm();
    e->ndtr=RXLEFT; e->rxcr=RXCR;
    if (udr_port_rearm(&port,1,e->ndtr)!=UDR_RX_RUNNING) stop(START);
    /* New characters may have arrived during reconfiguration. Discard the
     * pending DR, then resume DMA immediately. The next byte carries a gap. */
    (void)U(0); (void)U(4);
    U(20)=ACTIVE;
    e->armed=CYC; e->armleft=TXLEFT;
    e->after=U(0); e->attempts=port.fault.attempts;
    fence();
}
static void deliver(void *ctx,const udr_packet *packet) {
    (void)ctx;
    unsigned n=t->count;
    if (n>=PACKETS || packet->length!=33) stop(CAPACITY);
    Packet *p=&t->packets[n];
    p->tick=CYC; p->seq=packet->seq;
    p->digest=digest(packet->data,packet->length);
    t->count=n+1;
}
static void receive_task(void *arg) {
    (void)arg;
    for (;;) {
        (void)ulTaskNotifyTake(pdTRUE,portMAX_DELAY);
        unsigned n=udr_port_drain(&port,snap,MAX_FIFO);
        ++t->pops;
        unsigned r=t->rx;
        if (r+n>WIRE) stop(CAPACITY);
        for (unsigned j=0;j<n;j++) t->bytes[r+j]=(uint8_t)snap[j];
        t->rx=r+n;
    }
}
static void run(Trial *trial,unsigned j,uint32_t *seed) {
    t=trial;
    scheduled=observed=0;
    t->id=j; t->seed=*seed; t->n=j%3;
    for (unsigned i=0;i<t->n;i++) t->fault[i].trigger_k=(i?9:2)+next(seed)%3u;
    udr_port_config cfg={.ring=ring,.ring_bytes=N,.slots=storage,.slot_count=MAX_FIFO,
                         .retry_limit=3,.max_payload=48,.deliver=deliver};
    if (!udr_port_init(&port,&cfg)) stop(START);
    t->tx_hash=digest(tx,WIRE);
    U(12)=0; U(20)=0;
    mask_rx();
    R(0xe000e284)=IRQMASK;
    R(0xe000e104)=B(5);
    (void)U(0); (void)U(4);
    U(8)=DIV; U(16)=0;
    arm();
    if (TXCR&1u) stop(START);
    D(12)=TXFLAGS;
    D(0xc0)=(uint32_t)(uintptr_t)&U(4);
    D(0xc4)=(uint32_t)(uintptr_t)tx;
    D(0xcc)=B(2);
    TXLEFT=WIRE; TXCR=TC|1u;
    U(20)=LINK;
    t->tick_start=xTaskGetTickCount();
    taskENTER_CRITICAL();
    U(12)=SERIAL;
    t->start=CYC;
    U(20)=ACTIVE;
    taskEXIT_CRITICAL();
    while (TXLEFT || (TXCR&1u) || (U(0)&0x50u)!=0x50u) {
        if (CYC-t->start>HZ/5) stop(TIMEOUT);
    }
    t->sr=U(0); (void)U(4);
    t->dma=D(4)&TXFLAGS;
    if (t->sr&15u || (D(0)&RXFLAGS) || t->dma!=(B(26)|B(27))) stop(TAIL);
    taskENTER_CRITICAL();
    t->final_ndtr=RXLEFT;
    udr_port_irq(&port,UDR_PORT_IDLE,t->final_ndtr);
    ++t->tails;
    taskEXIT_CRITICAL();
    /* A notification can retire before PendSV runs. Wait for the
     * consumer's post-parse publication before recording completion. */
    unsigned target=port.input.accepted;
    xTaskNotifyGive(consumer);
    while (t->rx!=target) if (CYC-t->start>HZ/5) stop(TIMEOUT);
    fence();
    t->end=CYC;
    t->tick_end=xTaskGetTickCount(); t->tx=WIRE-TXLEFT;
    t->cycles=t->end-t->start;
    R(0xe000e184)=IRQMASK;
    U(12)=0; U(20)=0; mask_rx();
    t->incidents=port.fault.incidents; t->retries=port.fault.retries;
    t->restarts=port.fault.restarts; t->failures=port.fault.failures;
    t->pending=port.queue.pending; t->state=port.fault.state;
    t->markers=port.output.gaps;
    t->errors=port.output.crc_errors+port.output.header_errors+port.output.format_errors;
    t->alerts=port.input.window_gaps;
    t->refusals=port.input.fifo_refusals;
    t->peak=port.input.peak_slots;
    t->watermark=uxTaskGetStackHighWaterMark(consumer);
    t->rx_hash=digest(t->bytes,t->rx);
}
static void supervisor(void *arg) {
    (void)arg;
    uint32_t seed=0x407a1501u ^ RTOS_BAUD;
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
    rep.magic=0x4c524455u;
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
    [16+37]=USART1_IRQHandler, [16+58]=DMA2_Stream2_IRQHandler
};
