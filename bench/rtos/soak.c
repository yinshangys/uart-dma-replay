/* soak | temporary KW407A SRAM experiment */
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
enum { N=128, PACKETS=1024, WIRE=41*PACKETS, RUNS=256, MAX_FIFO=512 };
#define RXCFG ((4u<<25)|B(16)|B(10)|B(8)|B(4)|B(3)|B(2)|B(1))
#define TXCFG ((4u<<25)|B(10)|B(8)|B(6))
#define FNV 2166136261u
enum { CHIP=1, CLOCK, DWT, LINE, DMA, UART, IRQ, TIMEOUT, EVENTS, CAPACITY, FAULT,
       TAIL, ASSERTION, STACK, START, PRIORITY };

typedef struct {
    uint32_t cycle, end, consumed, frames, invalid, resync, bad, rx_hash;
    uint32_t app_hash, irq, pops, peak, markers, alerts, refusals, sr;
} Period;
typedef struct {
    volatile uint32_t magic, version, state, done, error, hz, baud, brr;
    volatile uint32_t chip, size, ring, packets, hash, line, start_ticks, end_ticks;
    volatile uint32_t rprio, uprio, maxpri, syscall, tick_hz, kernel, mode, af;
    volatile uint32_t water[3], od, pull, cycles, external, reserved;

    uint8_t tx[WIRE];
    volatile Period records[RUNS];
    volatile uint32_t start, end, rxcr, txcr, cr1, cr3, dma_rx, dma_tx;
    volatile uint32_t left_rx, left_tx, irq, total, peak, rxstate, guard, mismatches;
    uint8_t pad[97928-128-WIRE-RUNS*64-64];
} Report;
_Static_assert(sizeof(Period)==64 && sizeof(Report)==97928, "UDRS ABI");
__attribute__((section(".capture"))) static Report rep;
static StaticTask_t tcbs[2];
static StackType_t stacks[2][384];
static TaskHandle_t control, consumer;
static volatile uint8_t ring[N] __attribute__((aligned(4)));
static uint16_t storage[MAX_FIFO], snap[MAX_FIFO];
#ifndef UDR_PORT_SOAK
static udr_recovery pipe_rx;
#endif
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

#ifdef UDR_PORT_SOAK
#include "udr_port.h"
static udr_port port;
#else
static udr_frame_decoder decoder;
#endif
static volatile unsigned alerts, refusals, peak, irq;
static unsigned frames, invalid, resync, marks, raw_hash, app_hash, expected, bad;
static inline uint32_t mix(uint32_t h, unsigned v) { return (h^v)*16777619u; }
static inline void deliver(unsigned seq, const uint8_t *data, unsigned len) {
    if (seq!=expected || len!=33) ++bad;
    if (seq==9 || seq==270 || seq==720) ++resync;
    app_hash=mix(app_hash,seq);
    for (unsigned i=0;i<len;i++) app_hash=mix(app_hash,data[i]);
    ++frames;
    if (++expected==8) ++expected;
    else if (expected==268 || expected==718) expected+=2;
}
#ifdef UDR_PORT_SOAK
static void sink(void *ctx,const udr_packet *pkt) {
    (void)ctx;
    deliver(pkt->seq,pkt->data,pkt->length);
}
#endif
void DMA2_Stream2_IRQHandler(void) {
    unsigned raw=D(0)&RXFLAGS;
    D(8)=raw;
    unsigned rem=RXLEFT;
    if (!raw || (raw&RXERR) || rem>N) stop(DMA);
    ++irq;
#ifdef UDR_PORT_SOAK
    udr_port_irq(&port,raw>>20,rem);
    alerts=port.input.window_gaps;
    refusals=port.input.fifo_refusals;
    peak=port.input.peak_slots;
#else
    udr_admission a=udr_recovery_push(&pipe_rx,ring,raw>>20,rem);
    if (a.event==UDR_GAP_DMA) ++alerts;
    if (a.event==UDR_GAP_FIFO) ++refusals;
    if (a.depth>peak) peak=a.depth;
#endif
    BaseType_t sw=pdFALSE;
    vTaskNotifyGiveFromISR(consumer,&sw);
    portYIELD_FROM_ISR(sw);
    fence();
}
/* TX stays circular throughout. Only the exact prefix ending on the
 * final verified frame counts. Store how far the transmitter ran ahead. */
static void retire(void) {
    R(0xe000e184)=B(26);
    U(20)=B(3);
    fence();
    rep.end=CYC;
    rep.left_rx=RXLEFT; rep.left_tx=TXLEFT;
    rep.rxcr=RXCR; rep.txcr=TXCR;
    rep.cr1=U(12);
    rep.dma_rx=D(0)&RXFLAGS; rep.dma_tx=D(4)&TXFLAGS;
    rep.irq=irq; rep.peak=peak;
    rep.rxstate=U(0);
    rep.guard=(WIRE-rep.left_tx)%WIRE;
    U(12)=0;
    RXCR&=~1u; TXCR&=~1u;
}
static void receive_task(void *arg) {
    (void)arg;
    unsigned pops=0;
    for (unsigned k=0;k<RUNS;k++) {
        unsigned pos=0;
        raw_hash=app_hash=FNV;
        frames=invalid=marks=resync=expected=bad=0;
        while (pos<WIRE) {
            unsigned space=WIRE-pos;
            unsigned limit=space>MAX_FIFO ? MAX_FIFO : space;
#ifdef UDR_PORT_SOAK
            unsigned n=udr_port_drain(&port,snap,limit);
#else
            unsigned n=udr_recovery_take(&pipe_rx,snap,limit);
#endif
            if (!n) {
                if (!ulTaskNotifyTake(pdTRUE,pdMS_TO_TICKS(500))) stop(TIMEOUT);
                continue;
            }
            ++pops;
            for (unsigned j=0;j<n;j++) {
                unsigned word=snap[j];
                if (word>>8) ++marks;
                unsigned b=word&255u;
                raw_hash=mix(raw_hash,b);
                if (b!=rep.tx[pos]) ++bad;
#ifndef UDR_PORT_SOAK
                int status=udr_recovery_feed(&decoder,(uint16_t)word);
                if (status<0) ++invalid;
                if (status>0) deliver(decoder.seq,decoder.payload,decoder.length);
#endif
                ++pos;
            }
        }
#ifdef UDR_PORT_SOAK
        invalid=port.output.crc_errors+port.output.header_errors+port.output.format_errors-4*k;
        if (port.output.frames!=(k+1)*1019u || port.output.gaps) ++bad;
#endif
        if (expected!=PACKETS) ++bad;
        volatile Period *r=&rep.records[k];
        r->cycle=k; r->end=CYC; r->consumed=pos; r->frames=frames; r->invalid=invalid;
        r->resync=resync; r->bad=bad; r->rx_hash=raw_hash; r->app_hash=app_hash;
        r->irq=irq; r->pops=pops; r->peak=peak; r->markers=marks;
        r->alerts=alerts; r->refusals=refusals; r->sr=U(0);
        rep.mismatches+=bad;
        rep.done=k+1; rep.total+=pos;
        if (bad || alerts || refusals || marks || (r->sr&15u)) stop(EVENTS);
    }
    retire();
    xTaskNotifyGive(control);
    for (;;) (void)ulTaskNotifyTake(pdTRUE,portMAX_DELAY);
}
static void supervisor(void *arg) {
    (void)arg;
    for (unsigned k=0;k<PACKETS;k++) {
        uint8_t body[33], *dst=&rep.tx[k*41];
        for (unsigned j=0;j<33;j++) body[j]=(uint8_t)(19+73*j+31*k+7*(k>>8));
        if (udr_frame_encode(dst,41,k,body,33)!=41) stop(START);
        if (k==8 || k==268 || k==269) dst[39]^=1;
        if (k==718) dst[40]=1;
        if (!dst[39]) stop(START);
    }
#ifdef UDR_PORT_SOAK
    udr_port_config cfg={.ring=ring,.ring_bytes=N,.slots=storage,.slot_count=MAX_FIFO,
                         .retry_limit=3,.max_payload=48,.deliver=sink};
    if (!udr_port_init(&port,&cfg)) stop(START);
    rep.magic=0x41524455;
#else
    udr_frame_init(&decoder);
    if (!udr_recovery_init(&pipe_rx,storage,MAX_FIFO,N)) stop(START);
#endif
    U(12)=0; U(20)=0;
    RXCR&=~1u; TXCR&=~1u;
    unsigned n=100000;
    while (((RXCR|TXCR)&1u) && --n) { }
    if (!n) stop(DMA);
    D(8)=RXFLAGS; D(12)=TXFLAGS; (void)U(0); (void)U(4);
    R(0xe000e284)=IRQMASK; R(0xe000e104)=B(26);
    D(0x48)=D(0xc0)=(uint32_t)(uintptr_t)&U(4);
    D(0x4c)=(uint32_t)(uintptr_t)ring; D(0xc4)=(uint32_t)(uintptr_t)rep.tx;
    D(0x54)=0; D(0xcc)=B(2);
    RXLEFT=N; TXLEFT=WIRE;
    RXCR=RXCFG|1u; TXCR=TXCFG|1u;
    U(8)=DIV; U(16)=0; U(20)=B(6)|B(3);
    rep.start_ticks=xTaskGetTickCount();
    taskENTER_CRITICAL();
    U(12)=B(13)|B(3)|B(2);
    rep.start=CYC;
    U(20)=B(7)|B(6)|B(3);
    rep.cr3=U(20);
    taskEXIT_CRITICAL();
    if (!ulTaskNotifyTake(pdTRUE,pdMS_TO_TICKS(130000))) stop(TIMEOUT);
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
    rep.magic=0x53524455u;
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
