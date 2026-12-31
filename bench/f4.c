/* STM32F407/F446 SRAM-only loopback. Default PB6 -> PB7 jumper.
 * Define UDR_BAUD to test USART1 single-wire self-reception on PB6 only.
 * No HAL, OS, flash driver or host traffic during the experiment. */
#include <stdint.h>
#include "cursor.h"

#define REG(a) (*(volatile uint32_t *)(uintptr_t)(a))
#define BIT(n) (1u << (n))
#define RCC(x) REG(0x40023800u + (x))
#define GPIO(x) REG(0x40020400u + (x))
#define USART(x) REG(0x40011000u + (x))
#define DMA(x) REG(0x40026400u + (x))
#define SR USART(0)
#define DR USART(4)
#define CR1 USART(12)
#define LISR DMA(0)
#define LIFCR DMA(8)
#define S2CR DMA(0x40)
#define NDTR DMA(0x44)
#define ISPR1 REG(0xe000e204)
#define IPR(i) (*(volatile uint8_t *)(uintptr_t)(0xe000e400u + (i)))
#define CYC REG(0xe0001004)
#define TICKS 100000u
#define MASK (BIT(5) | BIT(26))
#define HTFLAG BIT(20)
#define TCFLAG BIT(21)
#define ERROR_FLAGS (BIT(16) | BIT(18) | BIT(19))
#define ALL_FLAGS (ERROR_FLAGS | HTFLAG | TCFLAG)
enum { N = 20, HT = 1, TC = 2, IDLE = 3, UART_IRQ = 37, DMA_IRQ = 58 };
enum { BAD_CHIP = 1, BAD_CLOCK, TX_TIMEOUT, RX_TIMEOUT, DMA_FAILURE, UART_FAILURE,
       PAIR_TIMEOUT, IRQ_TIMEOUT, UNEXPECTED, CAPACITY, UNSTABLE, RING_MISMATCH, FAULT, BLOCKED_LINE };

typedef struct {
    uint32_t tick, irq, at, pos, ndtr, size_len, live_len, size_cycles, live_cycles, live_ndtr;
} Event;

typedef struct {
    uint32_t length, idle_first, count, size_total, live_total, pending, dma_flags, uart_flags;
    uint32_t pair_ndtr, dma_prio, uart_prio, reserved[5];
    uint8_t tx[48], by_size[64], by_live[64];
    Event events[6];
    uint8_t ring[N], padding[12];
} Trial;

typedef struct {
    uint32_t magic, version, state, completed, error, hz, brr, chip, has_dwt, sum;
    uint32_t clocks_read, reserved[5];
    Trial rows[16];
} Report;

_Static_assert(sizeof(Trial) == 512 && sizeof(Report) == 8256, "report ABI");
__attribute__((section(".capture"))) static volatile Report report;
static volatile uint8_t rx[N] __attribute__((aligned(4)));
static volatile Trial *volatile current;
static volatile uint32_t sent;
static uint16_t old_size, old_live;
static const uint8_t lengths[] = {10, 11, 12, 20, 21, 22, 31, 41};

static inline void lock(void) { __asm volatile("cpsid i\nisb" ::: "memory"); }
static inline void unlock(void) { __asm volatile("dsb\ncpsie i\nisb" ::: "memory"); }
static inline void barrier(void) { __asm volatile("dsb" ::: "memory"); }

__attribute__((noreturn)) static void stop(uint32_t code) {
    lock();
#ifdef UDR_BAUD
    if (code == 0 || (code >= TX_TIMEOUT && code <= RING_MISMATCH)) {
        CR1 = 0;
        S2CR &= ~1u;
        GPIO(0) &= ~0x3000u;
        GPIO(0x0c) &= ~0x3000u;
    }
#endif
    report.error = code;
    barrier();
    report.state = code ? 3 : 2;
    barrier();
    for (;;) __asm volatile("wfi");
}
static void unexpected(void) { stop(FAULT); }

/* Each callback runs both consumers against the same frozen DMA contents.
 * Time only the calls. The live consumer includes a fresh MMIO read. */
static void dispatch(uint32_t irq, uint32_t pos) {
    volatile Trial *t = current;
    uint32_t i = t->count;
    if (i >= 6) stop(CAPACITY);
    volatile Event *e = &t->events[i];
    e->tick = CYC;
    e->irq = irq;
    e->at = sent;
    e->pos = pos;
    e->ndtr = NDTR;
    uint8_t a[N], b[N];
    uint32_t begin = CYC;
    uint16_t na = udr_deliver(&old_size, N, (uint16_t)pos, 0, rx, a);
    uint32_t end = CYC;
    e->size_cycles = end - begin;
    begin = CYC;
    uint16_t rem = (uint16_t)NDTR;
    uint16_t nb = udr_deliver(&old_live, N, rem, 1, rx, b);
    end = CYC;
    e->live_cycles = end - begin;
    e->live_ndtr = rem;
    if (e->ndtr != rem || NDTR != rem) stop(UNSTABLE);
    uint32_t sa = t->size_total, sb = t->live_total;
    if (na > N || nb > N || sa + na > 64 || sb + nb > 64) stop(CAPACITY);
    for (uint32_t j = 0; j < na; ++j) t->by_size[sa+j] = a[j];
    for (uint32_t j = 0; j < nb; ++j) t->by_live[sb+j] = b[j];
    e->size_len = na;
    e->live_len = nb;
    t->size_total = sa + na;
    t->live_total = sb + nb;
    barrier();
    t->count = i + 1;
}

void DMA2_Stream2_IRQHandler(void) {
    uint32_t flags = LISR & ALL_FLAGS;
    LIFCR = flags;
    if (flags == HTFLAG) dispatch(HT, N/2);
    else if (flags == TCFLAG) dispatch(TC, N);
    else stop(DMA_FAILURE);
    barrier();
}
void USART1_IRQHandler(void) {
    uint32_t status = SR;
    (void)DR; /* SR then DR acknowledges IDLE. */
    if ((status & 15u) || !(status & BIT(4))) stop(UART_FAILURE);
    uint32_t remaining = NDTR;
    dispatch(IDLE, remaining < N && remaining ? N - remaining : N);
    barrier();
}

static void release_irqs(volatile Trial *t, uint32_t expected) {
    unlock();
    for (uint32_t delay = TICKS; t->count < expected && delay; --delay) { }
    lock();
    if (t->count != expected) stop(IRQ_TIMEOUT);
}

static void setup(volatile Trial *t) {
    CR1 = 0;
    USART(20) = 0;
    S2CR = 0;
    for (uint32_t d = TICKS; (S2CR & 1) && d; --d) { }
    if (S2CR & 1) stop(DMA_FAILURE);
    LIFCR = ALL_FLAGS;
    (void)SR;
    (void)DR;
    REG(0xe000e284) = MASK; /* NVIC ICPR1 */
    IPR(DMA_IRQ) = t->idle_first ? 0x20 : 0x10;
    IPR(UART_IRQ) = t->idle_first ? 0x10 : 0x20;
    t->dma_prio = IPR(DMA_IRQ);
    t->uart_prio = IPR(UART_IRQ);
    current = t;
    old_size = old_live = 0;
    for (unsigned i = 0; i < N; ++i) rx[i] = 0;
    DMA(0x48) = (uint32_t)(uintptr_t)&DR;
    DMA(0x4c) = (uint32_t)(uintptr_t)rx;
    DMA(0x54) = 0; /* direct mode */
    NDTR = N;
    S2CR = (4u<<25) | BIT(10) | BIT(8) | BIT(4) | BIT(3) | BIT(2) | BIT(1) | BIT(0);
    USART(8) = report.brr;
    USART(16) = 0;
#ifdef UDR_BAUD
    USART(20) = BIT(6) | BIT(3); /* DMAR, HDSEL. Keep TE and RE set for readback. */
#else
    USART(20) = BIT(6);
#endif
    CR1 = BIT(13) | BIT(4) | BIT(3) | BIT(2);
    barrier();
}

static void trial(volatile Trial *t) {
    setup(t);
#ifdef UDR_BAUD
    t->reserved[0] = CR1;
    t->reserved[1] = USART(20);
    t->reserved[2] = S2CR;
    t->reserved[3] = USART(8);
#endif
    uint32_t n = t->length, last = n - n % (N/2);
    for (uint32_t k = 1; k <= n; ++k) {
        uint32_t d = TICKS;
        while (!(SR & BIT(7)) && --d) { }
        if (!d) stop(TX_TIMEOUT);
        sent = k;
        DR = t->tx[k-1];
        uint32_t expected = N - (k % N);
        for (d = TICKS; NDTR != expected && d; --d) {
            if (LISR & ERROR_FLAGS) stop(DMA_FAILURE);
            if (SR & 15u) stop(UART_FAILURE);
        }
        if (!d) stop(RX_TIMEOUT);
        if (rx[(k-1) % N] != t->tx[k-1]) stop(RING_MISMATCH);
#ifdef UDR_BAUD
        t->reserved[4] = k; /* checked the live count and byte before proceeding */
#endif
        if (k < last && !(k % (N/2))) release_irqs(t, k/(N/2));
    }
    /* PRIMASK is still set. Do not manufacture either interrupt in software. */
    uint32_t d = TICKS;
    while ((ISPR1 & MASK) != MASK && --d) { }
    if (!d) stop(PAIR_TIMEOUT);
    t->pending = ISPR1 & MASK;
    t->dma_flags = LISR & ALL_FLAGS;
    t->uart_flags = SR;
    t->pair_ndtr = NDTR;
    if (!(t->uart_flags & BIT(4)) || (t->uart_flags & 15u) ||
        t->dma_flags != ((last % N) ? HTFLAG : TCFLAG)) stop(UNEXPECTED);
    release_irqs(t, last/(N/2) + 1);
    if (t->events[t->count-2].irq != (t->idle_first ? IDLE : (last % N ? HT : TC)))
        stop(UNEXPECTED);
    CR1 = 0;
    S2CR &= ~1u;
    for (unsigned i = 0; i < N; ++i) t->ring[i] = rx[i];
}

__attribute__((used,noreturn)) void bench_run(void) {
    volatile uint8_t *bytes = (volatile uint8_t *)&report;
    for (unsigned i = 0; i < sizeof report; ++i) bytes[i] = 0;
#ifdef UDR_BAUD
    report.magic = 0x39524455u; /* UDR9 */
#else
    report.magic = 0x38524455u; /* UDR8 */
#endif
    report.version = 1;
    report.state = 1;
    report.chip = REG(0xe0042000);
    uint32_t id = report.chip & 0xfffu;
    if (id != 0x413 && id != 0x421) stop(BAD_CHIP);
    if (RCC(8) & 0x0000fcffu) stop(BAD_CLOCK); /* reset HSI, no prescalers */
    report.hz = 16000000;
#ifdef UDR_BAUD
    report.reserved[0] = UDR_BAUD;
    report.brr = (16000000u + UDR_BAUD / 2u) / UDR_BAUD;
#else
    report.brr = 833; /* 19200, oversampling by 16 */
#endif
    REG(0xe000ed08) = 0x20000000u;
    REG(0xe000ed0c) = 0x05fa0700u; /* all four priority bits are subpriority */
    REG(0xe000edfc) |= BIT(24);
    CYC = 0;
    REG(0xe0001000) |= 1;
    barrier();
    uint32_t a = CYC;
    barrier();
    uint32_t b = CYC;
    report.has_dwt = b != a;
    report.clocks_read = b - a;
    RCC(0x30) |= BIT(22) | BIT(1); /* DMA2 and GPIOB */
    RCC(0x44) |= BIT(4);           /* USART1 */
    (void)RCC(0x44);
#ifdef UDR_BAUD
    /* PB6 must be free. Do not drive high. Check for a low line before AF7. */
    GPIO(4) |= BIT(6);
    GPIO(0x20) = (GPIO(0x20) & 0xf0ffffffu) | 0x07000000u;
    GPIO(0x0c) = (GPIO(0x0c) & ~0x3000u) | 0x1000u;
    for (volatile unsigned pause = 0; pause < 2000; ++pause) { }
    if (!(GPIO(16) & BIT(6))) stop(BLOCKED_LINE);
    GPIO(0) = (GPIO(0) & ~0x3000u) | 0x2000u;
    report.reserved[1] = (GPIO(0) >> 12) & 15u;
    report.reserved[2] = (GPIO(4) >> 6) & 1u;
    report.reserved[3] = (GPIO(0x0c) >> 12) & 3u;
    report.reserved[4] = (GPIO(0x20) >> 24) & 15u;
#else
    GPIO(0x20) = (GPIO(0x20) & 0x00ffffffu) | 0x77000000u;
    GPIO(0x0c) = (GPIO(0x0c) & ~0xf000u) | 0x5000u;
    GPIO(0) = (GPIO(0) & ~0xf000u) | 0xa000u;
#endif
    REG(0xe000e104) = MASK;
    for (uint32_t i = 0; i < 16; ++i) {
        volatile Trial *t = &report.rows[i];
        t->idle_first = i & 1;
        t->length = lengths[i/2];
        for (unsigned j = 0; j < t->length; ++j)
            t->tx[j] = (uint8_t)(19 + 73 * (j % N) + 2 * (j / N));
        trial(t);
        report.completed = i + 1;
    }
    uint32_t sum = 2166136261u;
    for (unsigned j = 64; j < sizeof report; ++j)
        sum = (sum ^ bytes[j]) * 16777619u;
    report.sum = sum;
    stop(0);
}

__attribute__((naked,noreturn)) void Reset_Handler(void) {
    __asm volatile("cpsid i\nldr r0, =0x20008000\nmsr msp,r0\n"
                   "movs r0,#0\nmsr control,r0\nmsr basepri,r0\nisb\nb bench_run");
}
typedef void (*Vector)(void);
__attribute__((section(".vectors"), used)) const Vector vectors[75] = {
    [0] = (Vector)0x20008000u, [1] = Reset_Handler,
    [2] = unexpected, [3] = unexpected, [4] = unexpected, [5] = unexpected, [6] = unexpected,
    [16 + UART_IRQ] = USART1_IRQHandler, [16 + DMA_IRQ] = DMA2_Stream2_IRQHandler
};
