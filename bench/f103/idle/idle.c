/* STM32F103C8, SRAM only. PA10 remains a floating input in all four modes.
 * Vector 31 (DMA1 channel 5) and vector 53 (USART1) have equal priority.
 * Both use the same producer. IRQ order is not a byte count. */
#include <stdint.h>
#include "udr_port.h"

#ifndef UDR_IDLE_HOST_MODEL
#define REG(a) (*(volatile uint32_t *)(uintptr_t)(a))
#define TICK REG(0xe0001004u)
#endif
#define BIT(n) (1u << (n))
#define RCC(o) REG(0x40021000u + (o))
#define DMA(o) REG(0x40020000u + (o))
#define UART(o) REG(0x40013800u + (o))
#define CCR DMA(0x58)
#define LEFT DMA(0x5c)
#define CRH REG(0x40010804u)
#define IDR REG(0x40010808u)
#define ACR REG(0x40022000u)
#define CONFIG ((const volatile uint32_t *)0x20003fe0u)
#define HASH0 2166136261u
enum {
    NORMAL=1, DELAY=2, CORRUPT=3, NO_IDLE=4,
    HZ=64000000, N=128, SLOTS=512, RECORDS=256,
    HT=BIT(18), TC=BIT(17), TE=BIT(19), FLAGS=HT|TC|TE,
    IDLE=BIT(4), RXNE=BIT(5)
};
enum { IRQ=1, TAKE, FRAME, REJECT, GAP, FIRST, RELEASE, FREEZE, END, HELD };

typedef struct {
    uint32_t state,error,cpu,chip,kb,hz,cfgr,latency,config[8];
    uint32_t pin,level,brr,cr1,cr3,ccr,par,ring;
    uint32_t records,overflow,raw_hash,frame_hash,noops,uart_err,dma_err,left;
    uint32_t irqs,ht,tc,both,accepted,bytes,frames,window_gaps;
    uint32_t gaps,refusals,crc,header,format,oversize,bad,blocked;
    uint32_t peak,match,first,last,seq_err,data_err,freeze_tick,max_irq;
    uint32_t masked_first,release_tick,release_left,reason,idles,last_tick,first_tick,start;
    uint8_t image[N];
} Report;
typedef struct { uint32_t tick,tag,a,b,c; } Record;
_Static_assert(sizeof(Report)==384 && sizeof(Record)*RECORDS==5120, "report ABI");
__attribute__((section(".report"))) static volatile Report q;
#ifdef UDR_IDLE_HOST_MODEL
static volatile Record TRACE[RECORDS];
#else
#define TRACE ((volatile Record *)0x20002000u)
#endif
static volatile uint8_t ring[N];
static uint16_t fifo[SLOTS], scratch[64];
static udr_port port;
static volatile unsigned running;
static unsigned mode, size, target;

#ifndef UDR_IDLE_HOST_MODEL
static inline void lock(void) { __asm volatile("cpsid i" ::: "memory"); }
static inline void unlock(void) { __asm volatile("cpsie i\nisb" ::: "memory"); }
static inline void barrier(void) { __asm volatile("dsb" ::: "memory"); }
#endif
static inline uint32_t hash(uint32_t h, uint8_t byte) { return (h^byte)*16777619u; }

/* Called under PRIMASK or in the serialized IRQ producer. Never overwrite
 * earlier events. Running out of space invalidates the entire experiment. */
static void record(uint32_t t, unsigned tag, unsigned a, unsigned b, unsigned c) {
    unsigned i=q.records;
    if(i>=RECORDS) { ++q.overflow; return; }
    TRACE[i].tick=t;
    TRACE[i].tag=tag;
    TRACE[i].a=a;
    TRACE[i].b=b;
    TRACE[i].c=c;
    q.records=i+1;
}
static void consumer_event(unsigned tag,unsigned a,unsigned c) {
    lock();
    record(TICK,tag,a,port.output.bytes,c);
    unlock();
}
static void freeze(unsigned reason) {
    q.freeze_tick=TICK;
    q.reason=reason;
    q.uart_err|=UART(0)&15;
    UART(20)=0;
    UART(12)=0;
    CCR=0;
    q.left=LEFT;
    q.dma_err|=DMA(0)&TE;
    running=0;
    record(q.freeze_tick,FREEZE,q.left,port.input.accepted,reason);
    barrier();
}
static void finish(unsigned error) __attribute__((noreturn));
static void finish(unsigned error) {
    lock();
    if(running) freeze(0);
    q.accepted=port.input.accepted;
    q.noops=port.input.idle_noops;
    q.bytes=port.output.bytes;
    q.frames=port.output.frames;
    q.window_gaps=port.input.window_gaps;
    q.gaps=port.output.gaps;
    q.refusals=port.input.fifo_refusals;
    q.crc=port.output.crc_errors;
    q.header=port.output.header_errors;
    q.format=port.output.format_errors;
    q.oversize=port.output.oversize;
    q.bad=port.input.bad_samples;
    q.blocked=port.input.blocked_samples;
    q.peak=port.input.peak_slots;
    for(unsigned j=0;j<N;++j) q.image[j]=ring[j];
    unsigned delayed=(mode==DELAY);
    if(!error && (q.accepted!=target || q.bytes!=target || q.frames!=q.config[5] ||
       q.match!=q.frames || q.seq_err || q.data_err || q.refusals || q.oversize ||
       q.bad || q.blocked || q.uart_err || q.dma_err || q.records>=RECORDS || q.overflow ||
       q.left!=N-size%N || q.ht!=(size+N/2)/N || q.tc!=size/N ||
       q.both!=delayed || q.window_gaps!=delayed || q.gaps!=delayed ||
       ((q.crc+q.header+q.format)!=0)!=(mode==CORRUPT) ||
       (mode==NO_IDLE ? (q.idles || q.irqs || q.reason!=2) : (!q.idles || q.reason!=1)))) error=10;
    q.error=error;
    record(TICK,END,q.frames,q.bytes,error);
    barrier();
    q.state=error ? 0xbad00001u : 0x50415353u;
#ifdef UDR_IDLE_HOST_MODEL
    model_exit();
#else
    for(;;) __asm volatile("nop");
#endif
}

#ifndef UDR_IDLE_HOST_MODEL
#define WAIT(x) do { unsigned count=2000000; while(!(x)) if(!--count) finish(2); } while(0)
static void clocks(void) {
    if((RCC(4)&0x3fff) || (RCC(0)&3)!=3 || (RCC(0)&BIT(24))) finish(2);
    /* Change read latency before switching HSI/2 x16, never unlock flash. */
    ACR=(ACR&~15u)|2;
    WAIT((ACR&7)==2);
    RCC(4)=(14u<<18)|(2u<<14)|(4u<<8);
    RCC(0)|=BIT(24);
    WAIT(RCC(0)&BIT(25));
    RCC(4)|=2;
    WAIT((RCC(4)&12)==8);
    q.cfgr=RCC(4);
    q.latency=ACR&7;
    q.hz=HZ;
    REG(0xe000edfc)|=BIT(24);
    TICK=0;
    REG(0xe0001000)|=1;
    WAIT(TICK!=0);
}
#endif

static void deliver(void *ctx,const udr_packet *p) {
    (void)ctx;
    unsigned seq=p->seq, n=q.match;
    if(mode==CORRUPT ? (n && seq<=q.last) : (seq!=n+(mode==DELAY ? 5u : 0u))) ++q.seq_err;
    if(!n) q.first=seq;
    q.last=seq;
    for(unsigned j=0;j<p->length;++j)
        if(p->data[j]!=(seq*19u+j*73u)%11u) { ++q.data_err; break; }
    q.frame_hash=hash(hash(hash(q.frame_hash,(uint8_t)seq),(uint8_t)(seq>>8)),(uint8_t)p->length);
    q.match=n+1;
    consumer_event(FRAME,seq|(p->length<<16),n+1);
}

/* Expose the exact byte that caused delivery/rejection. Same decoder and
 * recovery queue as udr_port_drain, with a trace at each parser decision. */
static unsigned drain(void) {
    udr_recovery *r=&port.queue;
    if(atomic_load_explicit(&r->produced,memory_order_acquire)==
       atomic_load_explicit(&r->consumed,memory_order_relaxed)) return 0;
    /* Log tail publication and its depth in a single critical section.
     * Parsing and callbacks run with interrupts enabled. */
    lock();
    unsigned count=udr_recovery_take(r,scratch,64);
    unsigned removed=atomic_load_explicit(&r->consumed,memory_order_relaxed);
    record(TICK,TAKE,count,removed,port.input.accepted-removed);
    unlock();
    for(unsigned i=0;i<count;++i) {
        unsigned word=scratch[i];
        ++port.output.bytes;
        q.raw_hash=hash(q.raw_hash,(uint8_t)word);
        if(word>>8) consumer_event(GAP,word>>8,++port.output.gaps);
        udr_packet packet;
        udr_parse status=udr_port_default(&port.decoder,word>>8,(uint8_t)word,&packet);
        if(status==UDR_MORE) continue;
        udr_port_result(&port,status,&packet);
        if(status!=UDR_PACKET) consumer_event(REJECT,status,port.output.crc_errors+
                                             port.output.header_errors+port.output.format_errors);
    }
    return count;
}

static void service(unsigned vector) {
    if(!running) return;
    uint32_t t=TICK;
    unsigned sr=UART(0);
    unsigned idle=(mode!=NO_IDLE && (sr&IDLE));
    /* F1: SR followed by DR clears IDLE. If RXNE is already pending,
     * the enabled DMA channel owns that DR read. Never steal a byte. */
    if(idle && !(sr&RXNE)) (void)UART(4);
    q.uart_err|=sr&15;
    if(q.uart_err) finish(4);
    unsigned flags,left;
    do {
        flags=DMA(0)&FLAGS;
        left=LEFT;
    } while(flags!=(DMA(0)&FLAGS));
    if(flags&TE) { q.dma_err|=TE; finish(5); }
    if(!idle && !flags) return; /* sibling vector already served */
    DMA(4)=flags;  /* clear only the sampled channel flags */
    unsigned event=(flags&HT ? 1u : 0u)|(flags&TC ? 2u : 0u)|(idle ? 4u : 0u);
    if(!q.irqs) q.first_tick=t;
    ++q.irqs;
    q.last_tick=t;
    if(flags&HT) ++q.ht;
    if(flags&TC) ++q.tc;
    if((event&3u)==3u) ++q.both;
    if(idle) ++q.idles;
    udr_input result=udr_port_irq(&port,event,left);
    unsigned depth=port.input.accepted-atomic_load_explicit(&port.queue.consumed,memory_order_relaxed);
    record(t,IRQ,event|(left<<8)|((sr&0x3ffu)<<16),port.input.accepted,
           depth|((unsigned)result<<16)|(vector<<24));
    if(result==UDR_HALTED || (result==UDR_DROPPED && !(mode==DELAY && q.irqs==1 && q.both==1)))
        finish(6);
    if(port.input.accepted>target) finish(7);
    /* A boundary alone does not finish a session. An IDLE at an already
     * drained HT/TC position is counted, even if it admits zero bytes. */
    if(idle && port.input.accepted==target) freeze(1);
    unsigned dt=TICK-t;
    if(dt>q.max_irq) q.max_irq=dt;
    barrier();
}
static void dma_irq(void) { service(31); }
static void uart_irq(void) { service(53); }

static void arm(unsigned brr) {
    RCC(0x14)|=BIT(0);
    RCC(0x18)|=BIT(2)|BIT(14);
    barrier();
    CRH=(CRH&~0xf00u)|0x400u;
    q.pin=(CRH>>8)&15;
    q.level=(IDR>>10)&1;
    if(q.pin!=4 || q.level!=1) finish(3);
    UART(12)=0;
    UART(20)=0;
    UART(8)=brr;
    (void)UART(0); (void)UART(4);
    CCR=0;
    DMA(4)=0xf0000;
    LEFT=N;
    DMA(0x60)=0x40013804;
    DMA(0x64)=(uintptr_t)ring;
    CCR=0xaf;
    UART(20)=0x41;
    UART(12)=BIT(13)|BIT(2)|(mode==NO_IDLE ? 0u : IDLE);
    q.brr=UART(8);
    q.cr1=UART(12);
    q.cr3=UART(20);
    q.ccr=CCR;
    q.par=DMA(0x60);
    q.ring=N;
    /* Both priorities remain at the same reset value. */
    REG(0xe000e100)=BIT(15);
    REG(0xe000e104)=BIT(5);
    running=1;
    barrier();
    q.start=TICK;
    q.state=2;
}

/* Hold PRIMASK over the first complete ring while DMA keeps running.
 * The host pauses after exactly 128 bytes, so the cursor is again zero. */
static void delay_ring(void) {
    while(LEFT==N && !(DMA(0)&FLAGS)) if(TICK-q.start>25u*HZ) finish(9);
    q.masked_first=TICK;
    record(q.masked_first,FIRST,LEFT,DMA(0)&FLAGS,0);
    while(!(DMA(0)&TC)) if(TICK-q.masked_first>3u*HZ) finish(9);
    q.release_tick=TICK;
    q.release_left=LEFT;
    record(q.release_tick,RELEASE,q.release_left,DMA(0)&FLAGS,0);
    if(q.release_left && q.release_left!=N) finish(8);
}

static void no_idle_control(void) {
    while(LEFT!=N-size) if(TICK-q.start>25u*HZ) finish(9);
    uint32_t t=TICK;
    lock();
    record(t,HELD,LEFT,0,0);
    unlock();
    while(TICK-t<HZ/50u) if(LEFT!=N-size) finish(8);
    lock();
    freeze(2);
    unlock();
}

#ifndef UDR_IDLE_HOST_MODEL
static void trap(void) { finish(0xffffffffu); }
extern volatile unsigned _sbss[],_ebss[];
void reset(void) {
    lock();
    for(volatile unsigned *s=_sbss;s<_ebss;++s) *s=0;
    for(unsigned i=0;i<sizeof q;++i) ((volatile uint8_t *)&q)[i]=0;
    for(unsigned i=0;i<RECORDS*sizeof(Record)/4;++i) ((volatile uint32_t *)TRACE)[i]=0;
    q.state=1;
    q.cpu=REG(0xe000ed00);
    q.chip=REG(0xe0042000);
    q.kb=*(volatile uint16_t *)0x1ffff7e0;
    uint32_t sum=0;
    for(unsigned i=0;i<8;++i) { q.config[i]=CONFIG[i]; sum^=q.config[i]; }
    mode=q.config[1];
    unsigned baud=q.config[2], brr=q.config[4];
    size=q.config[3];
    if(sum || q.config[0]!=0x1931f103 || q.cpu!=0x411fc231 || q.chip!=0x20036410 || q.kb!=64 ||
       mode<NORMAL || mode>NO_IDLE || !size || size>4096 ||
       (baud!=115200 && baud!=250000 && baud!=500000 && baud!=1000000) ||
       brr!=(HZ+baud/2)/baud || !q.config[6] || q.config[6]>9 ||
       q.config[5]>size/8 || (mode==DELAY && size<192) ||
       (mode==NO_IDLE && (size>=N/2 || q.config[5]))) finish(1);
    target=mode==NO_IDLE ? 0 : size-(mode==DELAY ? N : 0u);
    q.raw_hash=q.frame_hash=HASH0;
    clocks();
    const udr_port_config c={.ring=ring,.ring_bytes=N,.slots=fifo,.slot_count=SLOTS,
        .max_payload=UDR_FRAME_MAX_PAYLOAD,.retry_limit=2,.deliver=deliver};
    if(!udr_port_init(&port,&c)) finish(1);
    arm(brr);
    if(mode==DELAY) delay_ring();
    unlock();
    if(mode==NO_IDLE) no_idle_control();
#else
/* The native schedule harness enters the same loop with a virtual clock
 * after it has supplied its last DMA byte. */
static void wait_and_drain(void) {
#endif
    while(running) {
        if(!drain()) {
            unsigned seen=q.irqs;
            uint32_t ref=seen ? q.last_tick : q.start;
            if(TICK-ref>HZ*(seen ? 3u : 25u) && q.irqs==seen) finish(9);
        }
    }
    while(drain()) {}
    finish(0);
}
#ifndef UDR_IDLE_HOST_MODEL
__attribute__((section(".vectors"),used)) const uintptr_t vectors[54]={
    0x20003fe0u,(uintptr_t)reset,[2 ... 30]=(uintptr_t)trap,[31]=(uintptr_t)dma_irq,
    [32 ... 52]=(uintptr_t)trap,[53]=(uintptr_t)uart_irq
};
void __aeabi_memclr4(void *p,unsigned n) { volatile uint8_t *d=p; while(n--) *d++=0; }
void __aeabi_memcpy4(void *p,const void *s,unsigned n) {
    volatile uint8_t *d=p; const uint8_t *b=s; while(n--) *d++=*b++;
}
#endif
