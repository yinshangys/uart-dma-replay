/* Board-local USART RX stimulus. Leave PA10 in input-pull mode. PA9 stays
 * untouched. Use only with PA10 disconnected. Not a production transmitter.
 * TIM2_UP -> DMA1 CH2 -> GPIOA_BSRR changes the bias once per bit.
 * USART1_RX -> DMA1 CH5 -> SRAM is the receive path under test. */
#define UART(o) R(0x40013800u+(o))
#ifdef RX_BIAS
#define A_CRH R(0x40010804)
#define A_IDR R(0x40010808)
#define A_BSRR R(0x40010810)
#define TCCR DMA(0x1c)
#define TLEFT DMA(0x20)
#define TADDR DMA(0x24)
#define TBUF DMA(0x28)
#define HIGH BIT(10)
#define LOW BIT(26)
#define EXTRA(i) R(0x20003180u + 4u*(i))
enum { BIT_TICKS=69, BITS=12 };
static volatile uint32_t wave[BITS];

static void bias_release(void) {
    if ((RCC(0x18)&(BIT(2)|BIT(14)))==(BIT(2)|BIT(14))) {
        TIM(0)=0;
        TIM(0x0c)=0;
        TCCR=0;
        UART(20)=0;
        UART(12)=0;
        A_CRH=(A_CRH&~0xf00u)|0x400u;
    }
}
static unsigned bias_setup(void) {
    for (unsigned i=0; i<16; ++i) EXTRA(i)=0;
    RCC(0x1c)|=BIT(0);
    RCC(0x18)|=BIT(2)|BIT(14);
    (void)RCC(0x18);
    A_BSRR=HIGH;
    A_CRH=(A_CRH&~0xf00u)|0x800u;
    /* Record and check three input states (high/low/high) before enabling RX. */
    for (unsigned i=0; i<3; ++i) {
        A_BSRR=i==1 ? LOW : HIGH;
        for (volatile unsigned d=0; d<200; ++d) {}
        EXTRA(0)=(EXTRA(0)<<1)|((A_IDR>>10)&1u);
    }
    EXTRA(1)=(A_CRH>>8)&15u;
    TIM(0)=0;
    TIM(0x0c)=0;
    TIM(0x28)=0;
    TIM(0x2c)=BIT_TICKS-1;
    TIM(0x14)=1; /* apply PSC while update requests are disabled */
    TIM(0x10)=0;
    TIM(0x0c)=BIT(8);
    TCCR=0;
    TADDR=0x40010810;
    TBUF=(uintptr_t)wave;
    EXTRA(2)=TIM(0x2c);
    EXTRA(3)=TIM(0x0c);
    EXTRA(4)=TADDR;
    EXTRA(5)=BITS;
    return EXTRA(0)==5 && EXTRA(1)==8;
}

static unsigned bias_emit(uint8_t b) {
    wave[0]=LOW;
    for (unsigned i=0; i<8; ++i) wave[i+1]=(b&BIT(i)) ? HIGH : LOW;
    for (unsigned i=9; i<BITS; ++i) wave[i]=HIGH;
    TCCR=0;
    IFCR=0xf0u;
    TLEFT=BITS;
    TIM(0x24)=0; /* CNT */
    TIM(0x10)=0;
    __asm volatile("dsb" ::: "memory");
    TCCR=0xa91; /* 32-bit words, MINC, memory to peripheral, normal mode */
    EXTRA(6)=TCCR;
    TIM(0)=1;
    unsigned budget=100000;
    while (!(ISR&0xa0) && --budget) {}
    TIM(0)=0;
    EXTRA(7)=ISR&0xa0;
    EXTRA(8)=TLEFT;
    TCCR=0;
    EXTRA(9)|=UART(0)&15u;
    EXTRA(10)=UART(12);
    EXTRA(11)=UART(20);
    EXTRA(12)=TIM(0x28);
    EXTRA(13)=RCC(4);
    if (!budget || EXTRA(7)!=0x20 || EXTRA(8) || EXTRA(9)) return 0;
    ++EXTRA(14);
    EXTRA(15)+=BITS;
    return 1;
}
#else
static inline void bias_release(void) {}
#endif
