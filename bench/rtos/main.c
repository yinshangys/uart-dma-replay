/* STM32F407 PB6 single-wire USART1. TX and RX DMA keep running while a
 * higher-priority task preempts the consumer. No heap or Flash programming. */
#include "FreeRTOS.h"
#include "task.h"
#include "cursor.h"
#include "rx_fifo.h"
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
enum { SHORT=1027, LONG=16387, N=128, HT=1, TC=2, IDLE=4 };
enum { CHIP=1, CLOCK, DWT, LINE, DMA, UART, IRQ, TIMEOUT, EVENTS, CAPACITY, FAULT,
       TAIL, ASSERTION, STACK, START, PRIORITY };
typedef struct { uint32_t tick, flags, rem, left, accepted_depth; } Event;
typedef struct { uint32_t tick, rem_signals, got; } Read;
typedef struct {
    uint32_t cap, delay, length, rx, count, reads, start, idle;
    uint32_t busy_begin, busy_end, wake_count, peak, dropped, sr, dma, final_rx;
    uint32_t final_tx, duration, finished, mismatch, first, cr1, cr3, tx_cr;
    uint32_t rx_cr, brr, first_irq, last_read, first_read, tick_start, tick_end, first_drop;
} Meta;
#ifdef UDR_GATE_PHASE
typedef struct {
    uint32_t quarters, edge, release, rem, left, status, pending, copied, pushed, systick;
    uint32_t checked_mask, valid_mask, pad[8];
} Gate;
#endif
typedef struct {
    volatile Meta m;
    uint8_t out[1028];
    volatile Event irq[17];
    volatile Read read[18];
#ifdef UDR_GATE_PHASE
    volatile Gate gate;
#else
    uint8_t pad[80];
#endif
} Trial;
typedef struct {
    uint32_t rx, count, calls, peak, dropped, mismatch, duration, signals;
    uint32_t busy_time, first_to_read, txflags, sr, rleft, tleft, start_tick, end_tick;
} Segment;
typedef struct {
    /* The RX task owns out[] / last[] until it notifies the supervisor.
       Keep those byte arrays ordinary and qualify the shared metadata. */
    volatile uint32_t magic, version, state, done, error, hz, baud, brr;
    volatile uint32_t chip, size, loops, checked, hash, line, start_ticks, end_ticks;
    volatile uint32_t rprio, uprio, maxpri, syscall, tick_hz, kernel, mode, af;
    volatile uint32_t water[3], od, pull, cycles, reserved[2];
    Trial trials[18];
    volatile uint8_t tx[16388];
    uint8_t last[16388];
    volatile Segment history[512];
} Report;
_Static_assert(sizeof(Trial)==1792 && sizeof(Report)==97928 && RTOS_LOOPS>=1 && RTOS_LOOPS<=512,"report");
__attribute__((section(".capture"))) static Report rep;
static StaticTask_t tcbs[3];
static StackType_t stacks[3][256];
static TaskHandle_t control, load, consumer;
static volatile uint8_t ring[N] __attribute__((aligned(4)));
#ifndef UDR_FIFO_CAP
#define UDR_FIFO_CAP 512
#endif
_Static_assert(UDR_FIFO_CAP==512 || UDR_FIFO_CAP==1024,"unsupported queue size");
static uint8_t storage[UDR_FIFO_CAP];
static udr_fifo queue;
static uint16_t old;
static volatile Meta extended;
static volatile Meta *volatile m;
static volatile Trial *volatile current;
static uint8_t *volatile output;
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

#ifdef UDR_GATE_PHASE
#include "gate.h"
#endif

static void dispatch(unsigned flags) {
    uint32_t tick=CYC, rem=RXLEFT, left=TXLEFT;
#ifdef UDR_GATE_PHASE
    unsigned k=m->count, cap=m->cap, at=diagnostic_position(k,flags,rem);
#ifdef UDR_MONITOR
    /* Observe the decision in the ISR. Still collect the raw diagnostic stream
       for independent verification against TX, including rejected records. */
    if (flags!=IDLE) {
        int ok=udr_window_check(&monitor,flags,rem);
        current->gate.checked_mask |= B(k);
        if (ok) current->gate.valid_mask |= B(k);
    }
#endif
#else
    unsigned k=m->count, cap=m->cap, at=(k+1u)*64u;
    /* A higher priority exception or kernel critical section may postpone
       this ISR by several characters. Sample the live position, not Size. */
    if (flags==IDLE) at=m->length;
    else {
        unsigned late=(N-rem+N-at%N)%N;
        if (late>=64) stop(IRQ);
        at+=late;
    }
    if (k>m->length/64 || (flags==IDLE)!=(k==m->length/64) ||
        (flags!=IDLE && flags!=(k%2 ? TC:HT)) || at>m->length ||
        rem>N || (N-rem)%N!=at%N) stop(IRQ);
#endif
    if (!k) m->first_irq=tick;
    unsigned accepted=0, depth=0;
    if (cap) {
        uint8_t bytes[N];
        unsigned got=udr_deliver(&old,N,(uint16_t)rem,1,ring,bytes);
        if (got>=N) stop(IRQ);
#ifdef UDR_GATE_PHASE
        if (!k) current->gate.copied=CYC;
#endif
        accepted=udr_fifo_push(&queue,bytes,got);
#ifdef UDR_GATE_PHASE
        if (!k) current->gate.pushed=CYC;
#endif
        if (got && !accepted && m->first_drop==UINT32_MAX) m->first_drop=at-got;
        depth=atomic_load_explicit(&queue.write_pos,memory_order_relaxed)-
              atomic_load_explicit(&queue.read_pos,memory_order_relaxed);
    }
    if (current) {
        if (k>=17) stop(EVENTS);
        volatile Event *e=&current->irq[k];
        e->tick=tick; e->flags=flags; e->rem=rem; e->left=left;
        e->accepted_depth=accepted|(depth<<16);
    }
    m->count=k+1;
    if (flags==IDLE) m->idle=tick;
    BaseType_t switch_task=pdFALSE;
    if (!k && m->delay) vTaskNotifyGiveFromISR(load,&switch_task);
    vTaskNotifyGiveFromISR(consumer,&switch_task);
    portYIELD_FROM_ISR(switch_task);
    fence();
}
void DMA2_Stream2_IRQHandler(void) {
    uint32_t raw=D(0)&RXFLAGS;
    D(8)=raw;
    if (!raw || raw&RXERR) stop(DMA);
    dispatch(raw>>20);
}
void USART1_IRQHandler(void) {
    uint32_t s=U(0);
    (void)U(4);
    m->sr=s;
    if (s&15u) stop(UART);
    if (!(s&B(4)) || TXLEFT || !(s&B(6))) stop(TAIL);
    dispatch(IDLE);
}

static void busy_task(void *arg) {
    (void)arg;
    for (;;) {
        (void)ulTaskNotifyTake(pdTRUE,portMAX_DELAY);
        uint32_t start=CYC;
        m->busy_begin=start;
        uint32_t cycles=m->delay*FRAME;
        while (CYC-start<cycles) { }
        m->busy_end=CYC;
    }
}
static void receive_task(void *arg) {
    (void)arg;
    for (;;) {
        unsigned signals=ulTaskNotifyTake(pdTRUE,portMAX_DELAY);
        unsigned k=m->reads, offset=m->rx;
        uint32_t last=m->idle;
        uint32_t tick=CYC, rem=RXLEFT;
        unsigned got;
        if (m->cap) {
            got=udr_fifo_pop(&queue,output+offset,m->length-offset);
        } else {
            unsigned pos=(N-rem)%N;
            if (offset+(pos+N-old)%N>m->length) stop(CAPACITY);
            got=udr_deliver(&old,N,(uint16_t)rem,1,ring,output+offset);
        }
        if (offset+got>m->length) stop(CAPACITY);
        if (!k) m->first_read=tick;
        m->last_read=tick; m->wake_count+=signals;
        if (current) {
            if (k>=18) stop(EVENTS);
            volatile Read *r=&current->read[k];
            r->tick=tick; r->rem_signals=rem|(signals<<16); r->got=got;
        }
        m->reads=k+1; m->rx=offset+got;
        if (last) {
            m->wake_count+=ulTaskNotifyTake(pdTRUE,0);
            m->finished=1;
            xTaskNotifyGive(control);
        }
    }
}

static void run(Trial *trial,unsigned delay,unsigned cap) {
    current=trial;
    m=trial ? &trial->m : &extended;
    output=trial ? trial->out : rep.last;
    unsigned n=trial ? SHORT:LONG;
    for (unsigned i=0;i<sizeof(Meta);i++) ((volatile uint8_t *)m)[i]=0;
    m->cap=cap; m->delay=delay; m->length=n; m->first_drop=UINT32_MAX; old=0;
    if (cap && !udr_fifo_init(&queue,storage,cap)) stop(CAPACITY);
    U(12)=0; U(20)=0; RXCR &= ~1u; TXCR &= ~1u;
    uint32_t d=100000;
    while (((RXCR|TXCR)&1u) && --d) { }
    if (!d) stop(DMA);
    D(8)=RXFLAGS; D(12)=TXFLAGS; (void)U(0); (void)U(4);
    R(0xe000e284)=IRQMASK;
#ifdef UDR_GATE_PHASE
    R(0xe000e184)=B(26);
    R(0xe000e104)=B(5);
    trial->gate.systick=R(0xe000e018);
#ifdef UDR_MONITOR
    if (!udr_window_reset(&monitor,N)) stop(IRQ);
#endif
#else
    R(0xe000e104)=IRQMASK;
#endif
    D(0x48)=D(0xc0)=(uint32_t)(uintptr_t)&U(4);
    D(0x4c)=(uint32_t)(uintptr_t)ring;
    D(0xc4)=(uint32_t)(uintptr_t)rep.tx;
    D(0x54)=D(0xcc)=0;
    RXLEFT=N; TXLEFT=n;
    RXCR=(4u<<25)|B(16)|B(10)|B(8)|B(4)|B(3)|B(2)|B(1)|1u;
    TXCR=(4u<<25)|B(10)|B(6)|1u;
    U(8)=DIV; U(16)=0; U(20)=B(6)|B(3);
    m->tick_start=xTaskGetTickCount();
    taskENTER_CRITICAL();
    U(12)=B(13)|B(4)|B(3)|B(2);
    m->start=CYC;
    U(20)=B(7)|B(6)|B(3);
    m->cr1=U(12); m->cr3=U(20); m->tx_cr=TXCR; m->rx_cr=RXCR; m->brr=U(8);
    taskEXIT_CRITICAL();
#ifdef UDR_GATE_PHASE
    hold_first_irq();
#endif
    if (!ulTaskNotifyTake(pdTRUE,pdMS_TO_TICKS(5000))) stop(TIMEOUT);
    m->tick_end=xTaskGetTickCount();
    m->duration=m->idle-m->start; m->dma=D(4)&TXFLAGS;
    m->final_rx=RXLEFT; m->final_tx=TXLEFT;
    if (!m->finished || m->wake_count!=m->count) stop(EVENTS);
    if (m->dma!=(B(26)|B(27)) || m->final_tx || (D(0)&RXFLAGS) ||
        m->final_rx!=125) stop(DMA);
#ifdef UDR_GATE_PHASE
    if (m->count+joined()!=n/64+1) stop(DMA);
#else
    if (m->count!=n/64+1) stop(DMA);
#endif
    /* Disabling a live circular stream may raise TCIF. Do not deliver a
       teardown interrupt as a new data boundary. Clear flags before reuse. */
    R(0xe000e184)=IRQMASK;
    fence();
    U(12)=0; RXCR &= ~1u;
    if (cap) { m->peak=queue.peak; m->dropped=queue.dropped; }
    unsigned mismatch=0, first=UINT32_MAX;
    for (unsigned i=0;i<n;i++) {
        if (i>=m->rx || output[i]!=rep.tx[i]) {
            if (!mismatch) first=i;
            ++mismatch;
        }
    }
    m->first=first; m->mismatch=mismatch;
}
static void supervisor(void *arg) {
    (void)arg;
    rep.start_ticks=xTaskGetTickCount();
#ifdef UDR_GATE_PHASE
    uint32_t start=CYC;
    rep.reserved[0]=UDR_GATE_PHASE;
#ifdef UDR_MONITOR
    rep.reserved[1]=1;
#endif
    while (CYC-start<(UDR_GATE_PHASE*16000u)/3u) { }
    for (unsigned j=0;j<18;j++) {
        run(&rep.trials[rep.done],0,512);
        ++rep.done;
    }
#else
    const unsigned delays[]={0,32,96,224,480,736}, caps[]={0,128,UDR_FIFO_CAP};
    for (unsigned j=0;j<6;j++) for (unsigned k=0;k<3;k++) {
        run(&rep.trials[rep.done],delays[j],caps[k]);
        ++rep.done;
    }
    for (unsigned k=0;k<RTOS_LOOPS;k++) {
        /* Rotate the body of the known stream between blocks to catch stale data. */
        unsigned salt=(k*37u)&255;
        for (unsigned i=0;i<LONG;i++) rep.tx[i]=(uint8_t)(19+73*i+13*(i>>8)+salt);
        run(0,224,512);
        volatile Segment *s=rep.history+k;
        s->rx=m->rx; s->count=m->count; s->calls=m->reads; s->peak=m->peak;
        s->dropped=m->dropped; s->mismatch=m->mismatch; s->duration=m->duration;
        s->signals=m->wake_count; s->busy_time=m->busy_end-m->busy_begin;
        s->first_to_read=m->first_read-m->first_irq;
        s->txflags=m->dma; s->sr=m->sr; s->rleft=m->final_rx; s->tleft=m->final_tx;
        s->start_tick=m->tick_start; s->end_tick=m->tick_end;
        ++rep.checked;
    }
#endif
    rep.end_ticks=xTaskGetTickCount();
    for (unsigned i=0;i<3;i++) rep.water[i]=uxTaskGetStackHighWaterMark(i==0 ? control : i==1 ? load : consumer);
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
#ifdef UDR_GATE_PHASE
    rep.magic=0x32524455u; /* UDR2 */
#else
    rep.magic=0x31524455u; /* UDR1 */
#endif
    rep.version=1; rep.state=1; rep.size=sizeof rep;
    rep.chip=R(0xe0042000);
    if ((rep.chip&0xfff)!=0x413) stop(CHIP);
    if (R(0x40023808)&0xfcffu) stop(CLOCK);
    rep.hz=HZ; rep.baud=RTOS_BAUD; rep.brr=DIV;
#ifndef UDR_GATE_PHASE
    rep.loops=RTOS_LOOPS;
#endif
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
    for (unsigned i=0;i<LONG;i++) rep.tx[i]=(uint8_t)(19+73*i+13*(i>>8));
    PRIO(58)=0x60; PRIO(37)=0x60;
    rep.rprio=PRIO(58); rep.uprio=PRIO(37);
    if (rep.rprio!=0x60 || rep.uprio!=0x60) stop(PRIORITY);
    consumer=xTaskCreateStatic(receive_task,"RX",256,0,1,stacks[2],&tcbs[2]);
    load=xTaskCreateStatic(busy_task,"Work",256,0,2,stacks[1],&tcbs[1]);
    control=xTaskCreateStatic(supervisor,"Test",256,0,3,stacks[0],&tcbs[0]);
    if (!consumer || !control || !load) stop(START);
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
