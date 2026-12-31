/* Native-only schedule tests. Nothing here opens a UART or probe. Inputs
 * and results live on pipes, never in the hardware archive. This exercises
 * the actual admission, drain, decoder and reporting code from idle.c. */
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <setjmp.h>
#include <string.h>
#ifdef _WIN32
#include <fcntl.h>
#include <io.h>
#endif

#define CHECK(expr) do { if(!(expr)) { \
    fprintf(stderr,"model check failed at line %d: %s\n",__LINE__,#expr); exit(2); \
} } while(0)
static jmp_buf done;
static void model_exit(void) __attribute__((noreturn));
static void model_exit(void) { longjmp(done,1); }

/* MMIO addresses are indices into host memory. The two NVIC enable banks
 * are dummy words. Reject accesses to any other address range. */
static uint32_t peripheral[0x23000/4], nvic[2];
static volatile uint32_t *reg_word(uint32_t a) {
    if(a==0xe000e100 || a==0xe000e104) return &nvic[(a-0xe000e100)/4];
    CHECK(a>=0x40000000 && a<0x40023000 && !(a&3));
    return &peripheral[(a-0x40000000)/4];
}
static unsigned masked;
static void lock(void) { masked=1; }
static void unlock(void) { masked=0; }
static void barrier(void) {}
static uint32_t model_tick(void);
#define UDR_IDLE_HOST_MODEL
#define REG(a) (*reg_word(a))
#define TICK model_tick()
#include "../idle.c"

enum { SEPARATE, MERGE, LATE_TASK, FORCE_ORE, FORCE_TE, OMIT_LAST_IDLE };
static struct {
    uint32_t sched, count, pause, cfg[8], chunks[28];
    uint8_t wire[4096];
} v;
static uint32_t ticks;
static unsigned sent, inject_lap;

static void advance(void) {
    CHECK(sent<size);
    ring[sent%N]=v.wire[sent];
    ++sent;
    LEFT=N-sent%N;
    if(sent%N==N/2) DMA(0)|=HT;
    if(sent%N==0) DMA(0)|=TC;
    ticks+=10*q.brr;
}
static uint32_t model_tick(void) {
    /* delay_ring samples the clock while it waits for TC. Simulate the
     * peripheral continuing to transfer even though all IRQs are masked. */
    if(inject_lap && q.masked_first) {
        CHECK(masked && sent==1);
        inject_lap=0;
        while(sent<N) advance();
    }
    ticks+=32; /* artificial clock. No timing claims may use this model. */
    return ticks;
}

static void arrive(unsigned idle) {
    CHECK(!masked && running);
    unsigned flags=DMA(0)&FLAGS;
    UART(0)=idle ? IDLE : 0;
    DMA(4)=0;
    if(idle) uart_irq(); else dma_irq();
    CHECK(DMA(4)==flags);
    DMA(0)&=~flags;
    UART(0)=0;
    /* A stale sibling vector, after the first handler cleared the event,
     * must not publish any extra bytes or duplicate an IRQ record. */
    unsigned prior=q.records;
    if(idle) dma_irq(); else uart_irq();
    CHECK(prior==q.records);
    unsigned taken=atomic_load_explicit(&port.queue.consumed,memory_order_relaxed);
    if(v.sched!=LATE_TASK || port.input.accepted-taken>=96) while(drain()) {}
}

static void simulate(void) {
    memset(peripheral,0,sizeof peripheral);
    q=(Report){0};
    for(unsigned i=0;i<RECORDS;++i) TRACE[i]=(Record){0};
    for(unsigned i=0;i<N;++i) ring[i]=0;
    for(unsigned i=0;i<8;++i) q.config[i]=v.cfg[i];
    mode=v.cfg[1];
    size=v.cfg[3];
    target=mode==NO_IDLE ? 0 : size-(mode==DELAY ? N : 0u);
    q.cpu=0x411fc231;
    q.chip=0x20036410;
    q.kb=64;
    q.hz=HZ;
    q.cfgr=0x0038840a;
    q.latency=2;
    q.raw_hash=q.frame_hash=HASH0;
    const udr_port_config c={.ring=ring,.ring_bytes=N,.slots=fifo,.slot_count=SLOTS,
        .max_payload=UDR_FRAME_MAX_PAYLOAD,.retry_limit=2,.deliver=deliver};
    CHECK(udr_port_init(&port,&c));
    IDR=BIT(10);
    sent=inject_lap=0;
    /* Force a wrap in one schedule to test modulo-2^32 trace ordering. */
    ticks=v.sched==MERGE ? UINT32_MAX-40000 : 0;
    lock();
    arm(v.cfg[4]);
    if(mode==DELAY) {
        CHECK(v.chunks[0]==N);
        advance();
        inject_lap=1;
        delay_ring();
        CHECK(sent==N && !inject_lap);
    }
    unlock();
    if(v.sched==FORCE_ORE) { UART(0)=BIT(3); uart_irq(); CHECK(0); }
    if(v.sched==FORCE_TE) { DMA(0)=TE; dma_irq(); CHECK(0); }
    if(mode==NO_IDLE) {
        CHECK(size<N/2);
        while(sent<size) advance();
        no_idle_control();
    } else {
        unsigned end=0;
        for(unsigned i=0;i<v.count;++i) {
            CHECK(v.chunks[i] && v.chunks[i]<=size-end);
            end+=v.chunks[i];
            if(mode==DELAY && !i && v.sched!=MERGE) arrive(0);
            while(sent<end) {
                advance();
                /* The last boundary may be serviced with IDLE, up to
                 * one byte past the boundary. Also test separate handlers. */
                if(sent%(N/2)==0 && !(v.sched==MERGE && end-sent<=1)) arrive(0);
            }
            if(v.sched==OMIT_LAST_IDLE && sent==size) {
                CHECK(running && q.reason==0);
                /* Fast-forward to the deadline. The firmware, not the
                 * model, must notice the missing terminal IDLE. */
                ticks=q.irqs ? q.last_tick+3u*HZ : q.start+25u*HZ;
                break;
            }
            ticks+=10*q.brr;
            arrive(1);
            ticks+=v.pause*(HZ/1000);
        }
        CHECK(sent==size && (!running || v.sched==OMIT_LAST_IDLE));
    }
    wait_and_drain();
}

int main(void) {
#ifdef _WIN32
    CHECK(_setmode(_fileno(stdin),_O_BINARY)!=-1);
    CHECK(_setmode(_fileno(stdout),_O_BINARY)!=-1);
#endif
    uint32_t one=1;
    CHECK(*(uint8_t *)&one==1);
    while(fread(&v.sched,4,1,stdin)==1) {
        CHECK(fread(&v.count,4,1,stdin)==1 && v.count && v.count<=28);
        CHECK(fread(&v.pause,4,1,stdin)==1);
        CHECK(fread(v.cfg,4,8,stdin)==8 && v.cfg[3] && v.cfg[3]<=sizeof v.wire);
        CHECK(fread(v.chunks,4,v.count,stdin)==v.count);
        CHECK(fread(v.wire,1,v.cfg[3],stdin)==v.cfg[3]);
        if(!setjmp(done)) simulate();
        CHECK(fwrite("MODEL",1,5,stdout)==5);
        CHECK(fwrite((const void *)&q,sizeof q,1,stdout)==1);
        CHECK(fwrite((const void *)TRACE,sizeof TRACE,1,stdout)==1);
    }
    CHECK(feof(stdin));
    return 0;
}
