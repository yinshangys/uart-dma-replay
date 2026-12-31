/* Single-threaded, 8-bit, no FIFO, no DMA. Interrupt flags are symbolic.
 * The verified driver supplies receive setup, dispatch, byte handling, and
 * the end-of-frame callback. Do not emulate USART electrical timing here. */
#include "rx.h"
#include <stddef.h>
#include <string.h>
#include "config.inc"
typedef uint32_t hal_status_t;
typedef uint32_t hal_uart_parity_t;
typedef uint32_t hal_uart_rx_event_types_t;
typedef uint32_t hal_uart_rx_modes_t;
#define HAL_OK 0xEAEAEAEAU
#define HAL_ERROR 0xF5F5F5F5U
#define HAL_BUSY 0x55555555U
#define HAL_INVALID_PARAM 0xAAAAAAAAU
enum { HAL_UART_RX_STATE_IDLE = 0x40000000, HAL_UART_RX_STATE_ACTIVE = 0x20000000 };
enum { HAL_UART_RX_STANDARD, HAL_UART_RX_TO_IDLE, HAL_UART_RX_TO_RTO, HAL_UART_RX_TO_CHAR_MATCH };
enum { HAL_UART_RX_EVENT_TC, HAL_UART_RX_EVENT_IDLE, HAL_UART_RX_EVENT_RTO, HAL_UART_RX_EVENT_CHAR_MATCH };
enum { LL_USART_ISR_RXNE_RXFNE = 1, LL_USART_ISR_IDLE = 2, LL_USART_ISR_RTOF = 4, LL_USART_ISR_CMF = 8,
       LL_USART_ISR_PE = 16, LL_USART_ISR_FE = 32, LL_USART_ISR_ORE = 64, LL_USART_ISR_NE = 128 };
enum { LL_USART_CR1_RXNEIE_RXFNEIE = 1, LL_USART_CR1_IDLEIE = 2, LL_USART_CR1_RTOIE = 4,
       LL_USART_CR1_CMIE = 8, LL_USART_CR1_PEIE = 16, USART_CR1_PCE = 32, USART_CR1_M = 64,
       LL_USART_CR3_RXFTIE = 1, USART_CR3_EIE = 2, HAL_UART_FIFO_MODE_ENABLED = 1,
       HAL_UART_OPT_RX_IT_NONE = 0, HAL_UART_OPT_RX_IT_FIFO_FULL = 1,
       HAL_UART_OPT_RX_IT_LIN_BREAK = 2, LL_USART_DATAWIDTH_9_BIT = 64,
       LL_USART_PARITY_NONE = 0, HAL_UART_PARITY_NONE = 0 };
#define USART_CR1_RXNEIE_RXFNEIE LL_USART_CR1_RXNEIE_RXFNEIE
#define USART_CR1_PEIE LL_USART_CR1_PEIE
#define USART_CR3_RXFTIE LL_USART_CR3_RXFTIE
typedef struct { uint32_t ISR, CR1, CR2, CR3, byte, flushed, timeout, marker; } USART_TypeDef;
typedef struct uart hal_uart_handle_t;
struct uart {
    USART_TypeDef *regs;
    uint32_t rx_state, reception_type, rx_xfer_size, rx_xfer_count;
    uint16_t rdr_mask;
    uint8_t *p_rx_buff;
    unsigned fifo_mode, nb_rx_data_to_process;
    void (*p_rx_isr)(hal_uart_handle_t *);
    void (*p_rx_cplt_callback)(hal_uart_handle_t *, uint32_t, uint32_t);
    void (*p_lin_break_callback)(hal_uart_handle_t *);
    struct test *test;
};

#define ASSERT_DBG_PARAM(...) ((void)0)
#define ASSERT_DBG_STATE(...) ((void)0)
#define __DMB() ((void)0)
#define __LDREXW(p) (*(p))
#define __STREXW(value, p) ((*(p) = (value)), 0U)
#define STM32_CLREX_TO_DEPRECATE() ((void)0)
#define UART_GET_INSTANCE(h) ((h)->regs)
#define LL_USART_READ_REG(p, reg) ((p)->reg)
#define LL_USART_DisableIT_CR1(p, m) ((p)->CR1 &= ~(uint32_t)(m))
#define LL_USART_DisableIT_CR3(p, m) ((p)->CR3 &= ~(uint32_t)(m))
#define LL_USART_DisableIT_ERROR(p) LL_USART_DisableIT_CR3(p, USART_CR3_EIE)
#define LL_USART_DisableRxTimeout(p) ((p)->timeout = 0)
#define LL_USART_EnableIT_ERROR(p) ((p)->CR3 |= USART_CR3_EIE)
#define LL_USART_EnableIT_RXNE_RXFNE(p) ((p)->CR1 |= LL_USART_CR1_RXNEIE_RXFNEIE)
#define LL_USART_EnableIT_IDLE(p) ((p)->CR1 |= LL_USART_CR1_IDLEIE)
#define LL_USART_EnableIT_RTO(p) ((p)->CR1 |= LL_USART_CR1_RTOIE)
#define LL_USART_EnableIT_CM(p) ((p)->CR1 |= LL_USART_CR1_CMIE)
#define LL_USART_SetNodeAddress(p, m) ((p)->marker = (m))
#define LL_USART_ClearFlag_IDLE(p) ((p)->ISR &= ~LL_USART_ISR_IDLE)
#define LL_USART_ClearFlag_RTO(p) ((p)->ISR &= ~LL_USART_ISR_RTOF)
#define LL_USART_ClearFlag_CM(p) ((p)->ISR &= ~LL_USART_ISR_CMF)
#define LL_USART_ClearFlag(p, flags) ((p)->ISR = 0)
#define LL_USART_RequestRxDataFlush(p) ((p)->flushed++)
#define LL_USART_ReceiveData8(p) ((p)->byte)
#define LL_USART_IsEnabledRxTimeout(p) ((p)->timeout)
#define LL_USART_EnableRxTimeout(p) ((p)->timeout = 1)
#define LL_USART_SetRxTimeout(p, t) ((void)(t))
#define UART_CheckEnabledState(h) HAL_OK
#define UART_RDRMaskComputation(h) (((h)->rdr_mask = 255), HAL_OK)
#define LL_USART_GetParity(p) HAL_UART_PARITY_NONE
#define IS_LPUART_INSTANCE(p) 0
#define LL_USART_IsEnabledIT_LBD(p) 0
#define LL_USART_IsActiveFlag_LBD(p) 0
#define LL_USART_IsEnabledHalfDuplex(p) 0
#define UART_ENSURE_INSTANCE_DISABLED(p) ((void)0)
#define UART_ENSURE_INSTANCE_ENABLED(p) ((void)0)
static void unsupported(hal_uart_handle_t *h) { h->regs->flushed += 10000; }
#define UART_RxISR_16BIT unsupported
#define UART_RxISR_8BIT_FIFOEN unsupported
#define UART_RxISR_16BIT_FIFOEN unsupported
#define UART_Parity_Computation(h, p) unsupported(h)
#define LL_USART_EnableDirectionRx(p) unsupported(huart)
#define LL_USART_EnableIT_PE(p) unsupported(huart)
#define LL_USART_EnableIT_RXFT(p) unsupported(huart)
#define LL_USART_EnableIT_RXFF(p) unsupported(huart)
#define LL_USART_EnableIT_LBD(p) unsupported(huart)
#define LL_USART_DisableIT_LBD(p) unsupported(huart)
#define LL_USART_ClearFlag_LBD(p) unsupported(huart)
#define HAL_UART_LINBreakCallback(h) unsupported(h)
static void HAL_UART_RxCpltCallback(hal_uart_handle_t *, uint32_t, uint32_t);
#include "receive.inc"

struct result {
    uint32_t first, event, active_entry, busy, active_return, active_exit,
             second, callbacks, flushed, unserved, data_error, second_event;
};
struct test {
    struct result *out;
    uint32_t mode, capacity, deferred, frame, armed;
    uint8_t buf[32];
};
static uint32_t arm(hal_uart_handle_t *h) {
    struct test *t = h->test;
    if (t->mode == HAL_UART_RX_TO_IDLE) return HAL_UART_ReceiveToIdle_IT(h, t->buf, t->capacity);
    if (t->mode == HAL_UART_RX_TO_RTO) return HAL_UART_ReceiveUntilTMO_IT(h, t->buf, t->capacity, 32);
    return HAL_UART_ReceiveUntilCM_IT(h, t->buf, t->capacity, '|');
}
static void rearm(hal_uart_handle_t *h) {
    struct result *o = h->test->out;
    uint32_t status = arm(h);
    h->test->armed++;
    o->busy = status == HAL_BUSY;
    o->data_error += status != HAL_BUSY && status != HAL_OK;
    o->active_return = h->rx_state == HAL_UART_RX_STATE_ACTIVE;
}
static uint8_t pattern(uint32_t mode, uint32_t frame, uint32_t pos, uint32_t size) {
    if (mode == HAL_UART_RX_TO_CHAR_MATCH && pos + 1 == size) return '|';
    return (uint8_t)('A' + frame);
}
static void HAL_UART_RxCpltCallback(hal_uart_handle_t *h, uint32_t n, uint32_t event) {
    struct test *t = h->test;
    struct result *o = t->out;
    o->callbacks++;
    if (!n || n > t->capacity) { o->data_error++; return; }
    for (uint32_t j = 0; j < n; ++j) {
        o->data_error += t->buf[j] != pattern(t->mode, t->frame, j, n);
    }
    if (t->frame == 0) {
        o->first = n;
        o->event = event;
        o->active_entry = h->rx_state == HAL_UART_RX_STATE_ACTIVE;
        if (!t->deferred) rearm(h);
    } else {
        o->second = n;
        o->second_event = event;
    }
}
static void deliver(hal_uart_handle_t *h, uint32_t size) {
    USART_TypeDef *p = h->regs;
    struct test *t = h->test;
    for (uint32_t j = 0; j < size; ++j) {
        if (!(p->CR1 & LL_USART_CR1_RXNEIE_RXFNEIE)) { t->out->unserved++; continue; }
        p->byte = pattern(t->mode, t->frame, j, size);
        p->ISR = LL_USART_ISR_RXNE_RXFNE;
        HAL_UART_IRQHandler(h);
    }
    if (size < t->capacity) {
        p->ISR = t->mode == HAL_UART_RX_TO_IDLE ? LL_USART_ISR_IDLE :
                 t->mode == HAL_UART_RX_TO_RTO ? LL_USART_ISR_RTOF : LL_USART_ISR_CMF;
        HAL_UART_IRQHandler(h);
    }
}
API int c5_pair(uint32_t mode, uint32_t capacity, uint32_t first, uint32_t second,
                uint32_t deferred, struct result *out) {
    if (!out || mode < 1 || mode > 3 || !first || !second || first > capacity ||
        second > capacity || capacity > 32 || deferred > 1) return -1;
    *out = (struct result){0};
    struct test state = {.out = out, .mode = mode, .capacity = capacity, .deferred = deferred};
    USART_TypeDef regs = {0};
    hal_uart_handle_t h = {.regs = &regs, .test = &state, .rx_state = HAL_UART_RX_STATE_IDLE,
                           .p_rx_cplt_callback = HAL_UART_RxCpltCallback,
                           .p_lin_break_callback = unsupported};
    if (arm(&h) != HAL_OK) return -2;
    deliver(&h, first);
    out->active_exit = h.rx_state == HAL_UART_RX_STATE_ACTIVE;
    if (deferred) rearm(&h);
    state.frame = 1;
    deliver(&h, second);
    out->flushed = regs.flushed;
    return state.armed == 1 && out->data_error == 0 ? 0 : -3;
}
