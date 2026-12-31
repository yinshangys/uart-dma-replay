/* Zephyr #68313. Single-threaded scheduling, DMA and RTOS calls are host stubs.
 * The driver, async RX buffer helper and shell functions come from verified inputs. */
#include "rx.h"
#include <stdbool.h>
#include <stddef.h>
#include <stdlib.h>
#include <string.h>
#include <errno.h>

typedef int atomic_t;
#define atomic_inc(p) (++*(p))
#define atomic_dec(p) (--*(p))
#define atomic_add(p, n) (*(p) += (int)(n))
#define atomic_sub(p, n) (*(p) -= (int)(n))
#define MIN(x, y) ((x) < (size_t)(y) ? (x) : (size_t)(y))
static _Thread_local int bad;
#define __ASSERT_NO_MSG(test) do { if (!(test)) bad = 1; } while (0)
#define CONTAINER_OF(p, T, member) ((T *)((char *)(p) - offsetof(T, member)))
#define LOG_DBG(...) ((void)0)
#define LOG_WRN(...) ((void)0)
#define LOG_ERR(...) ((void)0)
#define K_TICKS(t) (t)
struct k_work { int due; };
struct k_work_delayable { struct k_work work; };
#define k_work_delayable_from_work(p) CONTAINER_OF(p, struct k_work_delayable, work)
#define k_work_reschedule(p, t) ((p)->work.due = (t))
#define k_work_cancel_delayable(p) ((p)->work.due = 0)
/* There is no concurrency within an individual API call. */
#define irq_lock() 0u
#define irq_unlock(key) ((void)(key))
#define LL_USART_DisableIT_IDLE(x) ((void)(x))
#define LL_USART_DisableIT_RXNE(x) ((void)(x))
#define LL_USART_ClearFlag_IDLE(x) ((void)(x))
#define LL_USART_EnableIT_ERROR(x) ((void)(x))
#define LL_USART_EnableIT_IDLE(x) ((void)(x))
#define LL_USART_EnableIT_RXNE(x) ((void)(x))
#define LL_USART_EnableDMAReq_RX(x) ((void)(x))
#define LL_USART_RequestRxDataFlush(x) ((void)(x))
#define dma_config(...) 0
#define dma_reload(...) ((void)0)
static int dma_start_stub(void) { return 0; }
#define dma_start(...) dma_start_stub()
#define dma_stop(...) ((void)0)
#define k_sem_give(...) ((void)0)

struct uart_stm32_config { int usart; };
struct device { void *data; const struct uart_stm32_config *config; };
struct dma_status { size_t pending_length; };
struct uart_dma_stream {
    struct k_work_delayable timeout_work;
    struct { size_t block_size; uintptr_t dest_address; } blk_cfg;
    struct dma_status *dma_dev;
    uint8_t *buffer;
    size_t buffer_length, offset, counter;
    int32_t timeout;
    bool enabled;
};
static int dma_get_status_stub(struct dma_status *dev, struct dma_status *out)
{
    *out = *dev;
    return 0;
}
#define dma_get_status(dev, ch, stat) dma_get_status_stub(dev, stat)
enum { UART_RX_RDY, UART_RX_BUF_REQUEST, UART_RX_BUF_RELEASED, UART_RX_DISABLED,
       UART_RX_STOPPED, UART_TX_DONE, SHELL_TRANSPORT_EVT_RX_RDY };
struct rx_data { uint8_t *buf; size_t len, offset; };
struct uart_event {
    unsigned type;
    union {
        struct rx_data rx;
        struct { uint8_t *buf; } rx_buf;
        struct { int reason; struct rx_data data; } rx_stop;
    } data;
};
struct uart_stm32_data {
    struct uart_dma_stream dma_rx;
    const struct device *uart_dev;
    uint8_t *rx_next_buffer;
    size_t rx_next_buffer_len;
    void (*async_cb)(const struct device *, struct uart_event *, void *);
    void *async_user_data;
    int responses, first_result, restarts, disabled;
};

/* Only the board IRQ signature has unused arguments, just as in upstream. */
#if defined(__GNUC__)
#pragma GCC diagnostic push
#pragma GCC diagnostic ignored "-Wunused-parameter"
#endif
#include "driver.inc"
#if defined(__GNUC__)
#pragma GCC diagnostic pop
#endif
#include "helper.inc"
struct shell_uart_async {
    struct uart_async_rx async_rx;
    struct {
        const struct device *dev;
        void (*handler)(int, void *);
        void *context;
    } common;
    atomic_t pending_rx_req;
};
static int uart_rx_buf_rsp(const struct device *dev, uint8_t *buf, size_t len)
{
    struct uart_stm32_data *d = dev->data;
    int rc = uart_stm32_async_rx_buf_rsp(dev, buf, len);
    if (!d->responses++) d->first_result = rc;
    if (rc != 0 && rc != -EACCES && rc != -EBUSY) bad = 1;
    return rc;
}
static int uart_rx_enable(const struct device *dev, uint8_t *buf, size_t len, int32_t t)
{
    struct uart_stm32_data *d = dev->data;
    d->restarts++;
    return uart_stm32_async_rx_enable(dev, buf, len, t);
}
#include "shell.inc"

static void deliver(const struct device *dev, struct uart_event *evt, void *ctx)
{
    struct uart_stm32_data *d = dev->data;
    if (evt->type == UART_RX_DISABLED) d->disabled++;
    async_callback(dev, evt, ctx);
}
static void notify(int event, void *ctx) { (void)event; (void)ctx; }
static uint8_t byte_at(size_t offset) { return (uint8_t)(offset * 17u + 3u); }
static int drain(struct shell_uart_async *sh, size_t *received)
{
    while (sh->async_rx.pending_bytes > 0) {
        size_t n = 0;
        uint8_t buf[255];
        if (async_read(sh, buf, sizeof(buf), &n) || !n || n > sizeof(buf)) return -1;
        for (size_t i = 0; i < n; ++i) {
            if (buf[i] != byte_at(*received + i)) return -2;
        }
        *received += n;
    }
    return 0;
}
struct observation {
    uint32_t first, stopped, responses, denied, restarts, enabled, following;
};

/* Fill the pool before shell reads, or drain it with one active buffer left.
 * A following partial burst probes whether the shell can actually read again. */
API int z_rx(unsigned n, unsigned count, unsigned early, unsigned tail, struct observation *out)
{
    if (n < 2 || n > 252 || (count != 4 && count != 8) || early > 1 ||
        !tail || tail >= n || !out) return -1;
    bad = 0;
    struct dma_status stat = {0};
    struct uart_stm32_data d = {.dma_rx.dma_dev = &stat, .async_cb = deliver};
    const struct uart_stm32_config cfg = {0};
    const struct device dev = {&d, &cfg};
    struct shell_uart_async sh = {.common = {.dev = &dev, .handler = notify}};
    d.async_user_data = &sh;
    d.uart_dev = &dev;
    size_t bytes = count * (n + UART_ASYNC_RX_BUF_OVERHEAD);
    uint8_t *pool = calloc(bytes, 1);
    if (!pool) return -2;
    const struct uart_async_rx_config opts = {.buffer = pool, .length = bytes,
                                              .buf_cnt = (uint8_t)count};
    int rc = -3;
    size_t received = 0;
    if (uart_async_rx_init(&sh.async_rx, &opts) || sh.async_rx.buf_len != n) goto done;
    uint8_t *first = uart_async_rx_buf_req(&sh.async_rx);
    if (!first || uart_stm32_async_rx_enable(&dev, first, n, 10000)) goto done;
    for (unsigned block = 0; block < count; ++block) {
        if (!d.dma_rx.enabled || d.dma_rx.buffer_length != n) goto done;
        for (unsigned i = 0; i < n; ++i) d.dma_rx.buffer[i] = byte_at(block * n + i);
        stat.pending_length = 0;
        uart_stm32_dma_rx_cb(NULL, (void *)&dev, 0, 0);
        if (block == count - 2) {
            if (sh.pending_rx_req != 1 || d.rx_next_buffer) goto done;
            d.responses = 0;
            if (early && drain(&sh, &received)) goto done;
        }
    }
    if (d.dma_rx.timeout_work.work.due == 1)
        uart_stm32_async_rx_timeout(&d.dma_rx.timeout_work.work);
    if (drain(&sh, &received)) goto done;
    out->first = (uint32_t)received;
    out->stopped = d.disabled;
    out->responses = d.responses;
    if (d.first_result != 0 && d.first_result != -EACCES) goto done;
    out->denied = d.first_result == -EACCES;
    out->restarts = d.restarts;
    out->enabled = d.dma_rx.enabled;
    if (d.dma_rx.enabled) {
        for (unsigned i = 0; i < tail; ++i) d.dma_rx.buffer[i] = byte_at(count * n + i);
        stat.pending_length = n - tail;
        uart_stm32_async_rx_timeout(&d.dma_rx.timeout_work.work);
        if (drain(&sh, &received)) goto done;
    }
    out->following = (uint32_t)received - out->first;
    rc = bad ? -4 : 0;
done:
    free(pool);
    return rc;
}

/* Two responses to the same request. Return normalized results, independent
 * of the errno numbers used by the host's C runtime. */
API int z_busy(unsigned n, uint32_t *busy, uint32_t *retained)
{
    if (!busy || !retained || n < 2 || n > 252) return -1;
    uint8_t one[252], two[252];
    struct uart_stm32_data d = {.dma_rx.enabled = true};
    const struct device dev = {&d, NULL};
    if (uart_rx_buf_rsp(&dev, one, n) || d.rx_next_buffer != one ||
        d.rx_next_buffer_len != n) return -2;
    int rc = uart_rx_buf_rsp(&dev, two, n - 1);
    *busy = rc == -EBUSY;
    *retained = d.rx_next_buffer == one && d.rx_next_buffer_len == n;
    if (rc != 0 && rc != -EBUSY) return -3;
    if (!*retained && (d.rx_next_buffer != two || d.rx_next_buffer_len != n - 1)) return -4;
    return 0;
}
