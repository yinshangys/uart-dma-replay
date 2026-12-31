/* STM32F103C8, HSI 8 MHz, SRAM only. Two sources for DMA1 Channel 5.
 * Default: no GPIO. CC1G creates real timer DMA requests, one per source
 * byte in TIM2_CCR2. RX_BIAS uses timer-driven PA10 input bias for USART1 RX.
 * Each beat is paced and checked. This measures correctness, not throughput. */
#include <stdint.h>
#include "udr_port.h"

#define R(a) (*(volatile uint32_t *)(uintptr_t)(a))
#define BIT(n) (1u << (n))
#define RCC(o) R(0x40021000u+(o))
#define DMA(o) R(0x40020000u+(o))
#define TIM(o) R(0x40000000u+(o))
#define ISR DMA(0)
#define IFCR DMA(4)
#include "bias.h"
#define CCR DMA(0x58)
#define NDTR DMA(0x5c)
#define PAR DMA(0x60)
#define MAR DMA(0x64)
#define PENDING R(0xe000e200u)
enum { HT=1<<18, TC=1<<17, TE=1<<19, CHANNEL=15, N=64, FRAMES=512, DELAY=256 };
typedef struct {
    unsigned mode, sent, irqs, ht, tc, both, te, accepted, bytes, frames;
    unsigned window_gaps, gaps, refusals, bad, first_recovered, last, left, matched;
    unsigned flags, remaining, pending, peak, bad_samples, blocked;
    uint8_t tail[N];
} Row;
typedef struct {
    unsigned state, error, source, cpu, chip, kb, clock, brr;
    unsigned config, addr, irq, ring, frames, delay, size, trials;
    Row rows[2];
} Report;
_Static_assert(sizeof(Report) == 384, "unexpected report size");
__attribute__((section(".report"))) static volatile Report report;
static volatile Row *volatile active;
static udr_port port;
static uint16_t slots[128], scratch[32];
static volatile uint8_t ring[N];
static unsigned expected;

static void lock(void) { __asm volatile("cpsid i" ::: "memory"); }
static void unlock(void) { __asm volatile("cpsie i\nisb" ::: "memory"); }
static void barrier(void) { __asm volatile("dsb" ::: "memory"); }
static void stop(unsigned line) __attribute__((noreturn));
static void stop(unsigned line) {
    lock(); bias_release();
    report.error = line;
    barrier();
    report.state = line ? 0xbad00001u : 0x50415353u;
    for (;;) { __asm volatile("nop"); }
}
#define CHECK(x) do { if (!(x)) stop(__LINE__); } while(0)
#define AWAIT(x) do { unsigned budget = 100000; while (!(x)) { CHECK(--budget); } } while(0)

static uint8_t pattern(unsigned seq, unsigned i) {
    return (uint8_t)((seq * 19u + i * 73u) % 11u);
}
static void delivered(void *ctx, const udr_packet *pkt) {
    (void)ctx;
    volatile Row *r = active;
    if (r->mode && expected == DELAY) {
        expected += 3; /* two rejected halves, then one discard-to-delimiter */
        r->first_recovered = pkt->seq;
    }
    CHECK(pkt->seq == expected && pkt->length == 24);
    for (unsigned i=0; i<24; ++i) CHECK(pkt->data[i] == pattern(expected,i));
    r->last = expected++;
}

static void channel5(void) {
    volatile Row *r = active;
    unsigned bits = ISR & (HT|TC|TE);
    unsigned left = NDTR;
    IFCR = bits;
    if (bits & TE) { ++r->te; stop(__LINE__); }
    CHECK(bits);
    unsigned flags = 0;
    if (bits & HT) flags |= UDR_WINDOW_HT;
    if (bits & TC) flags |= UDR_WINDOW_TC;
    if (bits == HT) ++r->ht;
    else if (bits == TC) ++r->tc;
    else ++r->both;
    udr_input status = udr_port_irq(&port,flags,left);
    CHECK(status == (bits == (HT|TC) ? UDR_DROPPED : UDR_ADMITTED));
    ++r->irqs;
    barrier();
}

static void setup(volatile Row *r) {
    lock();
    CCR = 0;
    AWAIT(!(CCR & 1));
    IFCR = 15u<<16;
    R(0xe000e280u) = BIT(CHANNEL);
    active = r;
    expected = 0;
    const udr_port_config config = {
        .ring=ring, .ring_bytes=N, .slots=slots, .slot_count=128,
        .retry_limit=2, .max_payload=24, .deliver=delivered
    };
    CHECK(udr_port_init(&port,&config));
    for (unsigned i=0;i<N;++i) ring[i]=0;
    NDTR=N;
    MAR=(uintptr_t)ring;
#ifdef RX_BIAS
    UART(12)=0;
    UART(20)=0;
    UART(8)=69;
    (void)UART(0); (void)UART(4);
    PAR=0x40013804;
    CCR=0xaf; /* byte/byte */
    UART(20)=BIT(6);
    UART(12)=BIT(13)|BIT(2);
    report.source=2;
    report.brr=UART(8);
#else
    TIM(0)=0;
    TIM(0x0c)=BIT(9); /* CC1DE */
    TIM(0x10)=0;
    PAR=0x40000038; /* CCR2, independent of CC1 event generation */
    CCR=0x1af; /* halfword/byte */
    report.source=1;
#endif
    report.config=CCR;
    report.addr=PAR;
    R(0xe000e100u) = BIT(CHANNEL);
    barrier();
    unlock();
}

static void send_byte(volatile Row *r, uint8_t byte) {
    unsigned offset = r->sent % N;
    ring[offset] = (uint8_t)~byte;
    barrier();
#ifdef RX_BIAS
    CHECK(bias_emit(byte));
    /* CH5 observes only hardware USART1_RX requests in this mode. */
#else
    TIM(0x38)=byte;
    TIM(0x14)=BIT(1); /* software CC1 event, not a software IRQ */
#endif
    unsigned left = N-((offset+1)%N);
    AWAIT(NDTR==left);
    barrier();
    CHECK(ring[offset]==byte);
    CHECK(!(ISR & TE));
#ifdef RX_BIAS
    CHECK(!(UART(0)&15));
#endif
    ++r->matched;
    ++r->sent;
}

static void run(unsigned mode) {
    volatile Row *r=&report.rows[mode];
    r->mode=mode;
    setup(r);
    for (unsigned seq=0; seq<FRAMES; ++seq) {
        uint8_t payload[24], packet[32];
        for (unsigned i=0; i<24; ++i) payload[i]=pattern(seq,i);
        CHECK(udr_frame_encode(packet,32,seq,payload,24)==32);
        if (mode && seq==DELAY) lock();
        for (unsigned j=0; j<32; ++j) send_byte(r,packet[j]);
        if (mode && seq==DELAY) {
            CHECK((ISR & (HT|TC)) == HT && NDTR==N/2);
            continue;
        }
        if (mode && seq==DELAY+1) {
            barrier();
            r->flags = ISR & (HT|TC|TE);
            r->remaining = NDTR;
            r->pending = PENDING & BIT(CHANNEL);
            CHECK(r->flags==(HT|TC) && r->remaining==N && r->pending);
            unlock();
        }
        unsigned need = seq+1-(mode && seq>DELAY);
        AWAIT(r->irqs==need);
        while (udr_port_drain(&port,scratch,32)) {}
    }
    lock();
    r->left=NDTR;
    CCR=0;
    for (unsigned i=0; i<N; ++i) r->tail[i]=ring[i];
    r->peak=port.input.peak_slots;
    r->accepted=port.input.accepted;
    r->bytes=port.output.bytes;
    r->frames=port.output.frames;
    r->window_gaps=port.input.window_gaps;
    r->gaps=port.output.gaps;
    r->refusals=port.input.fifo_refusals;
    r->bad_samples=port.input.bad_samples;
    r->blocked=port.input.blocked_samples;
    r->bad=port.output.crc_errors+port.output.header_errors+port.output.format_errors+port.output.oversize;
    CHECK(expected==FRAMES && r->frames==FRAMES-3*mode);
    CHECK(r->ht==FRAMES/2-mode && r->tc==FRAMES/2-mode && r->both==mode);
    CHECK(r->gaps==mode && r->window_gaps==mode && r->bytes==32*FRAMES-mode*N);
    CHECK(!r->bad && !r->refusals && !r->bad_samples && !r->blocked);
    ++report.trials;
}

extern volatile unsigned _sbss[],_ebss[];
static void trap(void) { stop(0xffffffffu); }
void reset(void) {
    lock();
    for (volatile unsigned *s=_sbss;s<_ebss;++s) *s=0;
    volatile uint8_t *b=(volatile uint8_t *)&report;
    for (unsigned i=0;i<sizeof report;++i) b[i]=0;
    report.state=1;
    report.cpu=R(0xe000ed00);
    report.chip=R(0xe0042000);
    report.kb=*(volatile uint16_t *)0x1ffff7e0;
    CHECK((report.chip&0xfff)==0x410 && report.kb==64);
    CHECK((RCC(4)&0x3fff)==0 && (RCC(0)&3)==3);
    report.clock=8000000;
    report.irq=CHANNEL;
    report.ring=N;
    report.frames=FRAMES;
    report.delay=DELAY;
    report.size=32;
    RCC(0x14)|=BIT(0);
#ifdef RX_BIAS
    /* Generate local serial levels without connecting an output driver. */
    CHECK(bias_setup());
    CHECK(EXTRA(2)==68);
    CHECK(EXTRA(3)==BIT(8));
    CHECK(EXTRA(4)==0x40010810);
    CHECK(EXTRA(5)==12);
    CHECK(EXTRA(1)==8);
    CHECK(EXTRA(0)==5);
#else
    RCC(0x1c)|=BIT(0);
    (void)RCC(0x1c);
#endif
    run(0);
    run(1);
    stop(0);
}
__attribute__((used,section(".vectors"))) const uintptr_t vectors[32]={
    0x20003000u,(uintptr_t)reset,[2 ... 30]=(uintptr_t)trap,[31]=(uintptr_t)channel5
};
void __aeabi_memclr4(void *p,unsigned n) { volatile uint8_t *q=p; while(n--)*q++=0; }
void __aeabi_memcpy4(void *d,const void *s,unsigned n) {
    volatile uint8_t *p=d; const uint8_t *q=s; while(n--)*p++=*q++;
}
