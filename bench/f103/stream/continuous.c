/* F103C8 continuous RX. No UART transmitter. In local mode a circular TIM2
 * DMA channel changes the PA10 input bias. In external mode PA10 floats and
 * the timer and wave DMA remain disabled. USART1 RX always drives DMA1 CH5. */
#include <stdint.h>
#include "udr_port.h"

#define R(a) (*(volatile uint32_t *)(uintptr_t)(a))
#define BIT(n) (1u<<(n))
#define RCC(o) R(0x40021000u+(o))
#define TIM(o) R(0x40000000u+(o))
#define UART(o) R(0x40013800u+(o))
#define DMA(o) R(0x40020000u+(o))
#define TCCR DMA(0x1c)
#define TLEFT DMA(0x20)
#define RCR DMA(0x58)
#define LEFT DMA(0x5c)
#define A_CRH R(0x40010804)
#define A_IDR R(0x40010808)
#define BSRR R(0x40010810)
#define ACR R(0x40022000)
#define CYCCNT R(0xe0001004)
#define HIGH BIT(10)
#define LOW BIT(26)
#define CONFIG ((const volatile uint32_t *)0x20003fe0u)
enum { LOCAL=1, EXTERNAL=2, HZ=64000000, N=128, SLOTS=512, HT=1<<18, TC=1<<17, TE=1<<19 };

typedef struct {
    uint32_t state,error,cpu,chip,kb,hz,cfgr,latency,config[8];
    uint32_t pin,levels,brr,cr1,cr3,ccr,par,ring,arr,dier,txccr,txpar,period,uart_err,dma_err,left;
    uint32_t irqs,ht,tc,both,accepted,bytes,frames,window_gaps,gaps,refusals,crc,header,format,oversize,bad,blocked;
    uint32_t peak,match,first,last,seq_err,data_err,lo,hi,min,max,latency0,txleft,idle,last_tick,first_tick,start;
    uint8_t tail[N];
} Report;
_Static_assert(sizeof(Report)==384,"report format");
__attribute__((section(".report"))) static volatile Report q;
/* Reserve 5120 bytes outside the firmware load area. No heap. */
#define wave ((volatile uint32_t *)0x20002000u)
static volatile uint8_t ring[N];
static uint16_t fifo[SLOTS],scratch[64];
static udr_port port;
static volatile unsigned done, running;
#ifdef EXTERNAL_RX
/* Compile the stimulus out of the receiver that faces an external driver. */
static const uint32_t mode=EXTERNAL;
static uint32_t size, ticks, baud, divi;
#else
static uint32_t mode, size, ticks, baud, divi;
#endif

static inline void lock(void){__asm volatile("cpsid i" ::: "memory");}
static inline void unlock(void){__asm volatile("cpsie i\nisb" ::: "memory");}
static inline void barrier(void){__asm volatile("dsb" ::: "memory");}
static void freeze(void) {
    if (mode==LOCAL) { TIM(0)=0; TCCR=0; BSRR=HIGH; }
    q.txleft=TLEFT;
    q.left=LEFT;
    q.uart_err|=UART(0)&15;
    q.dma_err|=DMA(0)&(TE|BIT(7));
    UART(20)=0;
    UART(12)=0;
    RCR=0;
    A_CRH=(A_CRH&~0xf00u)|0x400u;
    running=0;
    barrier();
}
static void finish(unsigned error) __attribute__((noreturn));
static void finish(unsigned error) {
    lock();
    if(running) freeze();
    q.error=error;
    q.accepted=port.input.accepted;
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
    if(!error && (q.accepted!=size || q.bytes!=size || q.match!=size/32 ||
        q.frames!=size/32 || q.ht!=size/N || q.tc!=size/N || q.both ||
        q.window_gaps || q.gaps || q.refusals || q.bad || q.blocked ||
        q.seq_err || q.data_err || q.crc || q.header || q.format || q.oversize ||
        q.uart_err || q.dma_err || q.left!=N)) q.error=10;
    barrier();
    q.state=q.error ? 0xbad00001u : 0x50415353u;
    for(;;) __asm volatile("nop");
}
#define WAIT(x) do { unsigned timeout=2000000; while(!(x)) if(!--timeout)finish(2); } while(0)
static void clocks(void) {
    if((RCC(4)&0x3fff)!=0 || (RCC(0)&3)!=3 || (RCC(0)&BIT(24))) finish(2);
    /* Only flash fetch latency is adjusted. No unlocking or programming. */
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
    R(0xe000edfc)|=BIT(24);
    CYCCNT=0;
    R(0xe0001000)|=1;
    WAIT(CYCCNT!=0);
}

static uint8_t pattern(unsigned seq,unsigned i) {
    return (uint8_t)((seq*19u+i*73u)%11u);
}
static void deliver(void *ctx,const udr_packet *p) {
    (void)ctx;
    unsigned n=q.match;
    #ifdef ENDURANCE
    unsigned want=n & 0xffffu;
#else
    unsigned want=mode==LOCAL ? n%4 : n;
#endif
    if(n==0)q.first=p->seq;
    q.last=p->seq;
    if(p->seq!=want){++q.seq_err;finish(7);}
    if(p->length!=24){++q.data_err;finish(8);}
    for(unsigned j=0;j<24;++j)
        if(p->data[j]!=pattern(want,j)){++q.data_err;finish(8);}
    q.match=n+1;
}
static void serial_error(void) {
    q.uart_err|=UART(0)&15;
    finish(4);
}

static void receive(void) {
    uint32_t t=CYCCNT;
    unsigned flags=DMA(0)&(HT|TC|TE);
    unsigned left=LEFT;
    unsigned sr=UART(0);
    q.uart_err|=sr&15;
    if(sr&BIT(4))++q.idle;
    q.dma_err|=DMA(0)&(TE|BIT(7));
    DMA(4)=flags;
    if(q.dma_err)finish(5);
    if(q.uart_err)finish(4);
    if(!q.irqs) {
        q.first_tick=t;
        q.latency0=t-q.start;
    } else {
        uint32_t dt=t-q.last_tick;
        if(dt<q.min)q.min=dt;
        if(dt>q.max)q.max=dt;
        uint32_t sum=q.lo+dt;
        if(sum<dt)++q.hi;
        q.lo=sum;
    }
    q.last_tick=t;
    unsigned count=++q.irqs;
    if(flags==HT)++q.ht;
    else if(flags==TC)++q.tc;
    else {++q.both;finish(6);}
    if(count==size/64) freeze();
    unsigned pos=flags==HT ? 0 : 64;
    if(udr_port_irq(&port,flags==HT ? UDR_WINDOW_HT:UDR_WINDOW_TC,left)!=UDR_ADMITTED)finish(6);
    /* Persist the two final hardware halves, including the CRC and delimiter. */
    if(count>=size/64-1)
        for(unsigned j=0;j<64;++j)q.tail[pos+j]=ring[pos+j];
    if(count==size/64)done=1;
    barrier();
}

static void init_wave(void) {
    BSRR=HIGH;
    A_CRH=(A_CRH&~0xf00u)|0x800u;
    for(unsigned i=0;i<3;++i) {
        BSRR=i==1 ? LOW : HIGH;
        for(volatile unsigned j=0;j<500;++j){}
        q.levels=q.levels*2+((A_IDR>>10)&1u);
    }
    if(q.levels!=5)finish(3);
    unsigned at=0;
    for(unsigned seq=0;seq<4;++seq){
        uint8_t payload[24],wire[32];
        for(unsigned i=0;i<24;++i)payload[i]=pattern(seq,i);
        if(udr_frame_encode(wire,32,seq,payload,24)!=32)finish(3);
        for(unsigned i=0;i<32;++i){
            wave[at++]=LOW;
            for(unsigned b=0;b<8;++b)wave[at++]=(wire[i]&BIT(b))?HIGH:LOW;
            wave[at++]=HIGH;
        }
    }
    TIM(0)=0;
    TIM(0x0c)=0;
    TIM(0x28)=0;
    TIM(0x2c)=ticks-1;
    TIM(0x14)=1;
    TIM(0x10)=0;
    TIM(0x0c)=BIT(8);
    TCCR=0;
    TLEFT=at;
    DMA(0x24)=0x40010810;
    DMA(0x28)=(uintptr_t)wave;
    barrier();
    TCCR=0xab1;
    q.arr=TIM(0x2c);
    q.dier=TIM(0x0c);
    q.txccr=TCCR;
    q.txpar=DMA(0x24);
    q.period=TLEFT;
}

extern volatile unsigned _sbss[],_ebss[];
static void trap(void){finish(0xffffffffu);}
void reset(void) {
    lock();
    for(volatile unsigned *s=_sbss;s<_ebss;++s)*s=0;
    for(unsigned i=0;i<sizeof q;++i)((volatile uint8_t *)&q)[i]=0;
    q.state=1;
    q.cpu=R(0xe000ed00);
    q.chip=R(0xe0042000);
    q.kb=*(volatile uint16_t *)0x1ffff7e0;
    unsigned crc=0;
    for(unsigned i=0;i<8;++i){q.config[i]=CONFIG[i];crc^=CONFIG[i];}
#ifdef EXTERNAL_RX
    if(q.config[1]!=mode)finish(1);
#else
    mode=CONFIG[1];
#endif
    baud=CONFIG[2];size=CONFIG[3];divi=CONFIG[4];ticks=CONFIG[5];
#ifdef ENDURANCE
    if(mode!=EXTERNAL || (size!=4194304u && size!=167772160u) || baud!=1000000u || ticks)finish(1);
    if(crc||CONFIG[0]!=0x1731f103||q.cpu!=0x411fc231||q.kb!=64||(q.chip&0xfff)!=0x410||
#elif defined(SOAK)
    if (mode!=LOCAL || size!=10747904u || baud!=1000000u || ticks!=64u) finish(1);
    if(crc||CONFIG[0]!=0x1731f103||q.cpu!=0x411fc231||q.kb!=64||(q.chip&0xfff)!=0x410||
#else
    if(crc||CONFIG[0]!=0x1731f103||q.cpu!=0x411fc231||q.kb!=64||(q.chip&0xfff)!=0x410||
       (mode!=LOCAL&&mode!=EXTERNAL)||size<4096||size>1048576||size%128||
#endif
       (baud!=115200&&baud!=250000&&baud!=500000&&baud!=1000000)||
       divi!=(HZ+baud/2)/baud||!CONFIG[6]||CONFIG[6]>9||
       (mode==LOCAL ? (ticks<divi-divi/10||ticks>divi+divi/10):ticks!=0))finish(1);
    clocks();
    const udr_port_config c={.ring=ring,.ring_bytes=N,.slots=fifo,.slot_count=SLOTS,
        .max_payload=24,.retry_limit=2,.deliver=deliver};
    if(!udr_port_init(&port,&c))finish(1);
    q.ring=N;
    q.min=0xffffffffu;
    RCC(0x14)|=BIT(0);
    RCC(0x18)|=BIT(2)|BIT(14);
    if(mode==LOCAL)RCC(0x1c)|=BIT(0);
    barrier();
    running=1;
    DMA(4)=0xf00f0;
    if(mode==LOCAL)init_wave();
    else A_CRH=(A_CRH&~0xf00u)|0x400u;
    q.pin=(A_CRH>>8)&15;
    UART(12)=0;
    UART(20)=0;
    UART(8)=divi;
    (void)UART(0); (void)UART(4);
    RCR=0;
    LEFT=N;
    DMA(0x60)=0x40013804;
    DMA(0x64)=(uintptr_t)ring;
    RCR=0xaf;
    UART(20)=0x41;
    UART(12)=BIT(13)|BIT(2);
    q.brr=UART(8);
    q.cr1=UART(12);
    q.cr3=UART(20);
    q.ccr=RCR;
    q.par=DMA(0x60);
    R(0xe000e100)=BIT(15);
    R(0xe000e104)=BIT(5);
    barrier();
    q.start=CYCCNT;
    q.state=2;
    if(mode==LOCAL)TIM(0)=1;
    unlock();
    while(!done) {
        if(!udr_port_drain(&port,scratch,64)){
#ifdef EXTERNAL_RX
            /* A slow USB host may take >3 s to start. Never combine the
             * initial timestamp with the shorter inter-IRQ timeout. */
            uint32_t seen=q.irqs;
            uint32_t ref=seen ? q.last_tick : q.start;
            if(CYCCNT-ref>HZ*(seen ? 3u:25u) && q.irqs==seen)finish(9);
#else
            /* Keep the measured local images byte-for-byte reproducible.
             * Their timer starts here, without a host readiness delay. */
            uint32_t ref=q.irqs ? q.last_tick : q.start;
            if(CYCCNT-ref>HZ*(q.irqs ? 3u:25u))finish(9);
#endif
        }
    }
    while(udr_port_drain(&port,scratch,64)){}
    finish(0);
}
__attribute__((section(".vectors"),used)) const uintptr_t vectors[54]={
    0x20003fe0u,(uintptr_t)reset,[2 ... 30]=(uintptr_t)trap,[31]=(uintptr_t)receive,
    [32 ... 52]=(uintptr_t)trap,[53]=(uintptr_t)serial_error
};
void __aeabi_memclr4(void *p,unsigned n){volatile uint8_t *d=p;while(n--)*d++=0;}
void __aeabi_memcpy4(void *p,const void *s,unsigned n){
    volatile uint8_t *d=p;const uint8_t *b=s;while(n--)*d++=*b++;
}
