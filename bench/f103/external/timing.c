/* Read-only PA10 timing experiment on the same wire as USART1 RX.
 * TIM1 captures each falling edge in hardware, including every start bit.
 * No pin drives, no UART, no interrupts or DMA. Run entirely from SRAM. */
#include <stdint.h>
#define REG(a) (*(volatile uint32_t *)(uintptr_t)(a))
#define BIT(n) (1u << (n))
#define TIM(off) REG(0x40012c00u + (off))
#define RCC(off) REG(0x40021000u + (off))
#define CRH REG(0x40010804u)
#define IDR REG(0x40010808u)
#define CYCCNT REG(0xe0001004u)
#define ACR REG(0x40022000u)
#define CFG ((volatile const uint32_t *)0x20003fe0u)
enum { HZ=64000000, N=144, CC3IF=8, CC3OF=1<<11 };
typedef struct {
    uint32_t state,error,cpu,chip,config[8];
    uint32_t cfgr,pin,idle,ccmr2,ccer,psc,arr,count,over,first,last,latency;
    uint16_t times[N];
} Report;
_Static_assert(sizeof(Report)==384,"edge ABI");
__attribute__((section(".report"))) static volatile Report q;

static void done(uint32_t error) __attribute__((noreturn));
static void done(uint32_t error) {
    q.error=error;
    __asm volatile("dsb" ::: "memory");
    q.state=error ? 0xbad00001u : 0x50415353u;
    for(;;) __asm volatile("nop");
}
static void trap(void) { done(99); }
#define WAIT(test) do { unsigned left=2000000; while(!(test)) if(!--left)done(2); } while(0)
void reset(void) {
    __asm volatile("cpsid i" ::: "memory");
    for(unsigned i=0;i<sizeof(q);++i) ((volatile uint8_t *)&q)[i]=0;
    q.state=1;
    q.cpu=REG(0xe000ed00u);
    q.chip=REG(0xe0042000u);
    uint32_t sum=0;
    for(unsigned i=0;i<8;++i){q.config[i]=CFG[i];sum^=q.config[i];}
    uint32_t baud=q.config[2];
    if(sum || q.cpu!=0x411fc231 || q.chip!=0x20036410 ||
       q.config[0]!=0x1831f103 || q.config[1]!=3 || q.config[3]!=4096 ||
       (baud!=115200 && baud!=250000 && baud!=500000 && baud!=1000000) ||
       q.config[4]!=(HZ+baud/2)/baud || q.config[5] ||
       !q.config[6] || q.config[6]>9) done(1);
    /* HSI/2 x 16 as in continuous.c. Only adjust flash read latency. */
    if((RCC(4)&0x3fff) || (RCC(0)&3)!=3 || (RCC(0)&BIT(24))) done(2);
    ACR=(ACR&~15u)|2;
    WAIT((ACR&7)==2);
    RCC(4)=(14u<<18)|(2u<<14)|(4u<<8);
    RCC(0)|=BIT(24);
    WAIT((RCC(0)&BIT(25))!=0);
    RCC(4)|=2;
    WAIT((RCC(4)&12)==8);
    q.cfgr=RCC(4);
    REG(0xe000edfc)|=BIT(24);
    CYCCNT=0;
    REG(0xe0001000)|=1;
    WAIT(CYCCNT!=0);
    RCC(0x18)|=BIT(2)|BIT(11);
    (void)RCC(0x18);
    CRH=(CRH & ~0xf00u)|0x400u; /* PA10 floating input */
    q.pin=(CRH>>8)&15;
    q.idle=(IDR>>10)&1;
    if(q.pin!=4 || q.idle!=1) done(3);
    TIM(0)=0;
    TIM(0x20)=0;
    TIM(0x28)=0;            /* PSC = 0, 64 MHz ticks */
    TIM(0x2c)=0xffff;
    TIM(0x1c)=1;            /* CC3S=01, TI3 direct, no filter */
    TIM(0x14)=1;
    TIM(0x10)=0;
    TIM(0x20)=BIT(8)|BIT(9); /* CC3E, CC3P: falling */
    q.ccmr2=TIM(0x1c);
    q.ccer=TIM(0x20);
    q.psc=TIM(0x28);
    q.arr=TIM(0x2c);
    TIM(0)=1;
    uint32_t start=CYCCNT;
    q.state=2;
    for(unsigned i=0;i<N;++i) {
        /* Reading CCR3 acknowledges the capture. CC3OF stays sticky. */
        while(!(TIM(0x10)&CC3IF)) if(CYCCNT-start>25u*HZ) done(4);
        uint16_t stamp=TIM(0x3c);
        uint32_t now=CYCCNT;
        q.times[i]=stamp;
        if(!i) q.first=now;
        if(i==N-1) q.last=now;
    }
    TIM(0x20)=0;
    TIM(0)=0;
    q.over=TIM(0x10)&CC3OF;
    q.count=N;
    q.latency=ACR&7;
    done(q.over ? 5 : 0);
}
__attribute__((section(".vectors"),used)) const uintptr_t vectors[54]={
    0x20003fe0u,(uintptr_t)reset,[2 ... 53]=(uintptr_t)trap
};
