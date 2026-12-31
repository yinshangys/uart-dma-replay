/* KW407A / STM32F407. Continuous USART1 TX DMA with RX circular DMA.
 * PB6 only, AF7 open drain. All code/data in SRAM. Does not program Flash.
 * RX is allowed to run while the first half-transfer IRQ is held pending.
 * No further polling or gating of TX once the normal-mode transfer starts. */
#include <stdint.h>
#include "cursor.h"

#ifndef STREAM_BAUD
#define STREAM_BAUD 115200
#endif
#define R(x) (*(volatile uint32_t *)(uintptr_t)(x))
#define B(n) (1u << (n))
#define GPIO(x) R(0x40020400u+(x))
#define U(x) R(0x40011000u+(x))
#define D(x) R(0x40026400u+(x))
#define SR U(0)
#define DR U(4)
#define RXCR D(0x40)
#define RXLEFT D(0x44)
#define TXCR D(0xb8)
#define TXLEFT D(0xbc)
#define RXERR (B(16)|B(18)|B(19))
#define TXERR (B(22)|B(24)|B(25))
#define RXFLAGS (RXERR|B(20)|B(21))
#define TXFLAGS (TXERR|B(26)|B(27))
#define CYC R(0xe0001004)
#define ISPR1 R(0xe000e204)
#define IRQMASK (B(26)|B(5))
#define PRIO(i) (*(volatile uint8_t *)(uintptr_t)(0xe000e400u+(i)))
#define HZ 16000000u
#define DIV ((HZ + STREAM_BAUD/2u)/STREAM_BAUD)
#define FRAME (10u*DIV)
enum { TRIALS=33, SHORT=243, LONG=16383, MAX_N=80, HT=1, TC=2, IDLE=4 };
enum { CHIP=1, CLOCK, DWT, LINE, DMA, UART, GATE, TIMEOUT, EVENTS, OVERFLOW, FAULT, TAIL };
typedef struct {
    uint32_t tick, flags, rem, tx_left, copied, cycles;
} Event;
typedef struct {
    uint32_t n, delay, tx, rx, count, start, half, release;
    uint32_t gate_rem, gate_tx, pending, gate_flags, idle, sr, uart_errors, tx_flags;
    uint32_t tx_final, rx_final, rx_cr, tx_cr, cr1, cr3, brr, max_copy;
    uint32_t joined, first_tick, first_rem, first_flags, first_copied, first_tx, ht, tc;
} Meta;
typedef struct {
    volatile Meta m;
    uint8_t tx[256], out[256], ring[MAX_N], pad[48];
    volatile Event event[32];
} Trial;
typedef struct {
    volatile Meta m;
    uint8_t tx[16384], out[16384], ring[MAX_N], pad[48];
} Endurance;
typedef struct {
    /* Only the ISR writes out[]. Keep it ordinary through the cursor API. */
    volatile uint32_t magic, version, state, completed, error, hz, brr, chip;
    volatile uint32_t baud, hash, mode, od, pull, af, dwt, size;
    uint32_t reserved[16];
    Trial trial[TRIALS];
    Endurance endurance;
} Report;
_Static_assert(sizeof(Meta)==128 && sizeof(Trial)==1536 && sizeof(Report)==83840,"ABI");
__attribute__((section(".capture"))) static Report logbook;
static volatile uint8_t ring[MAX_N] __attribute__((aligned(4)));
static volatile Meta *volatile current;
static volatile Event *volatile events;
static uint8_t *volatile dest;
static uint16_t cursor;
static inline void fence(void) { __asm volatile("dsb" ::: "memory"); }
static inline void lock(void) { __asm volatile("cpsid i\nisb" ::: "memory"); }
static inline void unlock(void) { __asm volatile("dsb\ncpsie i\nisb" ::: "memory"); }

__attribute__((noreturn)) static void stop(uint32_t code) {
    lock();
    if (code==0 || (code>=LINE && code!=FAULT)) {
        U(12)=0;
        RXCR &= ~1u;
        TXCR &= ~1u;
        GPIO(0) &= ~0x3000u;
        GPIO(12) &= ~0x3000u;
    }
    logbook.error=code;
    fence();
    logbook.state=code ? 3 : 2;
    fence();
    for (;;) __asm volatile("wfi");
}
static void unexpected(void) { stop(FAULT); }

/* A combined HT+TC is a single observation. Do not invent two snapshots. */
static void observe(uint32_t flags) {
    volatile Meta *m=current;
    uint32_t t=CYC, rem=RXLEFT, left=TXLEFT;
    uint32_t i=m->count, offset=m->rx;
    uint32_t n=m->n, end=rem ? n-rem : 0;
    if (rem>n || offset+(end<cursor ? end+n-cursor : end-cursor)>m->tx) stop(OVERFLOW);
    uint16_t got=udr_deliver(&cursor,(uint16_t)m->n,(uint16_t)rem,1,ring,dest+offset);
    uint32_t cost=CYC-t;
    if (got>m->n || offset+got>m->tx) stop(OVERFLOW);
    if (flags & HT) ++m->ht;
    if (flags & TC) ++m->tc;
    if (flags==(HT|TC)) ++m->joined;
    if (cost>m->max_copy) m->max_copy=cost;
    if (!i) {
        m->first_tick=t; m->first_rem=rem; m->first_flags=flags;
        m->first_copied=got; m->first_tx=left;
    }
    if (events) {
        if (i>=32) stop(EVENTS);
        volatile Event *e=events+i;
        e->tick=t; e->flags=flags; e->rem=rem;
        e->tx_left=left; e->copied=got; e->cycles=cost;
    }
    m->rx=offset+got;
    m->count=i+1;
    fence();
}
void DMA2_Stream2_IRQHandler(void) {
    uint32_t raw=D(0)&RXFLAGS;
    D(8)=raw;
    if (!raw || raw&RXERR) stop(DMA);
    observe(raw>>20);
}
void USART1_IRQHandler(void) {
    volatile Meta *m=current;
    m->idle=CYC;
    uint32_t s=SR;
    (void)DR;
    m->sr=s;
    m->uart_errors |= s&15u;
    if (m->uart_errors) stop(UART);
    if (!(s&B(4)) || TXLEFT || !(s&B(6))) stop(TAIL);
    observe(IDLE);
}

static void run(volatile Meta *m,volatile uint8_t *tx,uint8_t *out,
                volatile uint8_t *tail,volatile Event *ev,uint32_t n,uint32_t delay,uint32_t length) {
    U(12)=0; U(20)=0;
    RXCR &= ~1u; TXCR &= ~1u;
    uint32_t d=100000;
    while (((RXCR|TXCR)&1u) && --d) { }
    if (!d) stop(DMA);
    D(8)=RXFLAGS; D(12)=TXFLAGS;
    (void)SR; (void)DR;
    R(0xe000e284)=IRQMASK;
    m->n=n; m->delay=delay; m->tx=length;
    current=m; events=ev; dest=out; cursor=0;
    for (uint32_t k=0;k<n;k++) ring[k]=0;
    for (uint32_t k=0;k<length;k++) tx[k]=(uint8_t)(19u+73u*k+13u*(k>>8));
    D(0x48)=D(0xc0)=(uint32_t)(uintptr_t)&DR;
    D(0x4c)=(uint32_t)(uintptr_t)ring;
    D(0xc4)=(uint32_t)(uintptr_t)tx;
    D(0x54)=D(0xcc)=0;
    RXLEFT=n; TXLEFT=length;
    RXCR=(4u<<25)|B(16)|B(10)|B(8)|B(4)|B(3)|B(2)|B(1)|1u;
    TXCR=(4u<<25)|B(10)|B(6);
    U(8)=DIV; U(16)=0;
    U(20)=B(6)|B(3); /* DMAR, HDSEL */
    TXCR |= 1u; /* Arm the stream before enabling the USART TX request. */
    U(12)=B(13)|B(4)|B(3)|B(2);
    m->brr=U(8); m->cr1=U(12); m->rx_cr=RXCR;
    fence();
    m->start=CYC;
    U(20)=B(7)|B(6)|B(3); /* Only TX launch of this trial. */
    m->cr3=U(20); m->tx_cr=TXCR;
    /* Observe the first half boundary, then busy-wait for delay more 8N1
       frames. RX and TX hardware keep running throughout PRIMASK. */
    while (!(D(0)&B(20))) {
        m->uart_errors |= SR&15u;
        if (CYC-m->start>(n+5u)*FRAME) stop(GATE);
    }
    uint32_t edge=CYC;
    m->half=edge;
    while (CYC-edge<delay*FRAME) { }
    m->gate_rem=RXLEFT; m->gate_tx=TXLEFT;
    m->pending=ISPR1&IRQMASK; m->gate_flags=D(0)&RXFLAGS;
    m->release=CYC;
    unlock();
    while (!m->idle) {
        m->uart_errors |= SR&15u;
        if (CYC-m->start>(length+50u)*FRAME) stop(TIMEOUT);
    }
    lock();
    m->tx_flags=D(4)&TXFLAGS; m->tx_final=TXLEFT; m->rx_final=RXLEFT;
    if (m->uart_errors) stop(UART);
    if ((m->tx_flags&TXERR) || !(m->tx_flags&B(27)) ||
        m->tx_final || (D(0)&RXFLAGS)) stop(DMA);
    U(12)=0; RXCR &= ~1u;
    for (uint32_t k=0;k<n;k++) tail[k]=ring[k];
}

__attribute__((used,noreturn)) void stream_start(void) {
    volatile uint8_t *raw=(volatile uint8_t *)&logbook;
    for (uint32_t i=0;i<sizeof logbook;++i) raw[i]=0;
    logbook.magic=0x41314455u; /* UD1A */
    logbook.version=1; logbook.state=1; logbook.size=sizeof logbook;
    logbook.chip=R(0xe0042000);
    if ((logbook.chip&0xfff)!=0x413) stop(CHIP);
    if (R(0x40023808)&0xfcffu) stop(CLOCK);
    logbook.hz=HZ; logbook.baud=STREAM_BAUD; logbook.brr=DIV;
    R(0xe000ed08)=0x20000000u;
    R(0xe000ed0c)=0x05fa0700u;
    R(0xe000edfc)|=B(24); CYC=0; R(0xe0001000)|=1;
    fence();
    uint32_t a=CYC;
    fence();
    if (CYC==a) stop(DWT);
    logbook.dwt=1;
    R(0x40023830)|=B(22)|B(1); R(0x40023844)|=B(4);
    (void)R(0x40023830);
    GPIO(4)|=B(6);
    GPIO(0x20)=(GPIO(0x20)&0xf0ffffffu)|0x07000000u;
    GPIO(12)=(GPIO(12)&~0x3000u)|0x1000u;
    for (volatile unsigned k=0;k<2000;k++) { }
    if (!(GPIO(16)&B(6))) stop(LINE);
    GPIO(0)=(GPIO(0)&~0x3000u)|0x2000u;
    logbook.mode=(GPIO(0)>>12)&15; logbook.od=(GPIO(4)>>6)&1;
    logbook.pull=(GPIO(12)>>12)&3; logbook.af=(GPIO(0x20)>>24)&15;
    PRIO(58)=0x10; PRIO(37)=0x20;
    R(0xe000e104)=IRQMASK;
    for (uint32_t n=20;n<=MAX_N;n*=2) {
        uint32_t h=n/2u;
        uint32_t delays[]={0,1,h-2,h-1,h,h+1,n-1,n,2*n,15,30};
        for (unsigned i=0;i<11;i++) {
            Trial *t=&logbook.trial[logbook.completed];
            run(&t->m,t->tx,t->out,t->ring,t->event,n,delays[i],SHORT);
            ++logbook.completed;
        }
    }
    Endurance *e=&logbook.endurance;
    run(&e->m,e->tx,e->out,e->ring,0,20,0,LONG);
    ++logbook.completed;
    uint32_t sum=2166136261u;
    for (unsigned i=128;i<sizeof logbook;++i) sum=(sum^raw[i])*16777619u;
    logbook.hash=sum;
    stop(0);
}
__attribute__((naked,noreturn)) void Reset_Handler(void) {
    __asm volatile("cpsid i\nldr r0, =0x20008000\nmsr msp,r0\n"
                   "movs r0,#0\nmsr control,r0\nmsr basepri,r0\nisb\nb stream_start");
}
typedef void (*Vector)(void);
__attribute__((section(".vectors"),used)) const Vector vectors[75]={
    [0]=(Vector)0x20008000u, [1]=Reset_Handler,
    [2]=unexpected, [3]=unexpected, [4]=unexpected, [5]=unexpected, [6]=unexpected,
    [16+37]=USART1_IRQHandler, [16+58]=DMA2_Stream2_IRQHandler
};
