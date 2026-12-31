/* Zephyr #121235 section 7. Real modem pipe and HWFC RX functions, simulated
 * four-block allocator, message queue, UART, events and serialized work. */
#include "rx.h"
#include <errno.h>
#include <stdbool.h>
#include <stddef.h>
#include <stdlib.h>
#include <string.h>

#define CONFIG_MODEM_BACKEND_UART_ASYNC_HWFC 1
#define CONFIG_MODEM_BACKEND_UART_ASYNC_HWFC_BUFFER_COUNT 4
#define CONFIG_MODEM_BACKEND_UART_ASYNC_RECEIVE_IDLE_TIMEOUT_MS 10
#define CONFIG_MODEM_STATS 0
#define K_NO_WAIT 0
#define CONTAINER_OF(p, T, field) ((T *)((char *)(p) - offsetof(T, field)))
#define BIT(n) (1u << (n))
#define MIN(x, y) ((x) < (y) ? (x) : (y))
#define K_SPINLOCK(p) if ((void)(p), true)
#define LOG_DBG(...) ((void)0)
#define LOG_WRN(...) ((void)0)
#define LOG_ERR(...) ((void)0)
#define LOG_ERR_PM_DEVICE_RUNTIME_GET(...) ((void)0)
#define LOG_ERR_PM_DEVICE_RUNTIME_PUT(...) ((void)0)
#define gpio_pin_set_dt(...) ((void)0)
#define uart_tx_abort(...) ((void)0)
#define pm_device_runtime_get(...) 0
#define pm_device_runtime_put_async(...) 0
static _Thread_local int fault;
#define __ASSERT_NO_MSG(x) do { if (!(x)) fault = 1; } while (0)
#define __ASSERT(x, ...) __ASSERT_NO_MSG(x)

typedef int32_t atomic_t;
#define atomic_set(p, n) (*(p) = (n))
#define atomic_inc(p) ((*(p))++)
#define atomic_dec(p) ((*(p))--)
#define atomic_clear(p) (*(p) = 0)
#define atomic_set_bit(p, b) (*(p) |= BIT(b))
#define atomic_clear_bit(p, b) (*(p) &= ~BIT(b))
#define atomic_test_bit(p, b) ((*(p) & BIT(b)) != 0)
static bool change_bit(atomic_t *p, unsigned b, bool set)
{
    bool old = atomic_test_bit(p, b);
    if (set) atomic_set_bit(p, b);
    else atomic_clear_bit(p, b);
    return old;
}
#define atomic_test_and_set_bit(p, b) change_bit(p, b, true)
#define atomic_test_and_clear_bit(p, b) change_bit(p, b, false)

#include "hooks.h"

typedef int k_timeout_t;
struct k_spinlock { int unused; };
struct ring_buf { int unused; };
struct k_work { void (*run)(struct k_work *); };
struct k_work_delayable { bool pending; };
struct k_event { uint32_t bits; };
static _Thread_local struct k_work *deferred;
#define k_work_init(p, cb) ((p)->run = (cb))
#define modem_work_submit(p) (deferred = (p))
#define modem_work_schedule(p, t) ((p)->pending = true)
#define k_event_init(p) ((p)->bits = 0)
#define k_event_set(p, mask) ((p)->bits = (mask))
#define k_event_clear(p, mask) ((p)->bits &= ~(mask))
#define k_event_post(p, mask) ((p)->bits |= (mask))
#define k_event_test(p, mask) ((p)->bits & (mask))
static uint32_t k_event_wait(struct k_event *event, uint32_t mask, bool reset, int timeout)
{
    /* Coalesce submissions and run closed notification after all UART releases. */
    (void)reset;
    (void)timeout;
    if (deferred) {
        struct k_work *work = deferred;
        deferred = NULL;
        work->run(work);
    }
    return k_event_test(event, mask);
}

struct k_mem_slab { uint8_t *buffer; bool active[4]; };
static int k_mem_slab_init(struct k_mem_slab *s, uint8_t *base, size_t width, size_t count)
{
    s->buffer = base;
    return (width == 16 && count == 4) ? 0 : -EINVAL;
}
static int slab_alloc(struct k_mem_slab *s, void *out)
{
    for (unsigned i = 0; i < 4; ++i) {
        if (!s->active[i]) {
            s->active[i] = true;
            void *block = s->buffer + 16 * i;
            memcpy(out, &block, sizeof(block));
            return 0;
        }
    }
    return -ENOMEM;
}
#define k_mem_slab_alloc(s, out, t) slab_alloc(s, out)
static void k_mem_slab_free(struct k_mem_slab *s, void *block)
{
    for (unsigned i = 0; i < 4; ++i) {
        if (s->buffer + 16 * i == block && s->active[i]) {
            s->active[i] = false;
            return;
        }
    }
    fault = 1;
}

struct k_msgq { char *base; size_t width; unsigned head, used; };
static void k_msgq_init(struct k_msgq *q, char *base, size_t width, size_t count)
{
    __ASSERT_NO_MSG(count == 4);
    q->base = base;
    q->width = width;
}
static int k_msgq_put(struct k_msgq *q, const void *item, int wait)
{
    (void)wait;
    if (q->used >= 4) return -ENOMSG;
    memcpy(q->base + ((q->head + q->used) % 4) * q->width, item, q->width);
    ++q->used;
    return 0;
}
static int k_msgq_get(struct k_msgq *q, void *item, int wait)
{
    (void)wait;
    if (!q->used) return -ENOMSG;
    memcpy(item, q->base + q->head * q->width, q->width);
    q->head = (q->head + 1) % 4;
    --q->used;
    checkpoint(IN_READ);
    return 0;
}
#define k_msgq_purge(q) ((q)->used = 0)
#define k_msgq_num_used_get(q) ((q)->used)

enum { UART_RX_BUF_REQUEST, UART_RX_BUF_RELEASED, UART_RX_RDY, UART_RX_DISABLED,
       UART_RX_STOPPED, UART_TX_DONE, UART_TX_ABORTED };
struct uart_event {
    unsigned type;
    union {
        struct { uint8_t *buf; size_t offset, len; } rx;
        struct { uint8_t *buf; } rx_buf;
    } data;
};
struct device;
typedef void (*uart_handler)(const struct device *, struct uart_event *, void *);
struct port {
    uint8_t *active, *next;
    uart_handler callback;
    void *arg;
};
struct device { struct port *port; };
static int uart_callback_set(const struct device *dev, uart_handler handler, void *ctx)
{
    dev->port->callback = handler;
    dev->port->arg = ctx;
    return 0;
}
static void signal_event(const struct device *dev, unsigned type, uint8_t *data)
{
    struct uart_event evt = {.type = type, .data.rx_buf.buf = data};
    dev->port->callback(dev, &evt, dev->port->arg);
}
static int uart_rx_buf_rsp(const struct device *dev, uint8_t *buf, size_t n)
{
    __ASSERT_NO_MSG(!dev->port->next && n == 12);
    dev->port->next = buf;
    return 0;
}
static int uart_rx_enable(const struct device *dev, uint8_t *buf, size_t n, int timeout)
{
    (void)timeout;
    __ASSERT_NO_MSG(!dev->port->active && n == 12);
    checkpoint(IN_RECOVERY);
    dev->port->active = buf;
    signal_event(dev, UART_RX_BUF_REQUEST, NULL);
    return 0;
}
static _Thread_local bool submitted_before_disabled, delay_stop, stop_requested;
static int uart_rx_disable(const struct device *dev)
{
    struct port *p = dev->port;
    __ASSERT_NO_MSG(p->active != NULL);
    if (delay_stop) {
        stop_requested = true;
        return 0;
    }
    signal_event(dev, UART_RX_BUF_RELEASED, p->active);
    if (deferred) submitted_before_disabled = true;
    if (p->next) signal_event(dev, UART_RX_BUF_RELEASED, p->next);
    p->active = p->next = NULL;
    signal_event(dev, UART_RX_DISABLED, NULL);
    return 0;
}

#include "pipe.inc"
#if defined(__GNUC__)
#pragma GCC diagnostic push
#pragma GCC diagnostic ignored "-Wunused-parameter"
#endif
#include "backend.inc"
#if defined(__GNUC__)
#pragma GCC diagnostic pop
#endif
_Static_assert(sizeof(struct rx_buf_t) == 4, "expected 12-byte payload per block");

static void ready(struct modem_backend_uart *b)
{
    if (b->receive_ready_work.pending) {
        b->receive_ready_work.pending = false;
        modem_pipe_notify_receive_ready(&b->pipe);
    }
}

static void feed(struct modem_backend_uart *b, const uint8_t *data, size_t len, bool split)
{
    struct port *p = b->uart->port;
    size_t offset = 0;
    while (len) {
        if (!p->active) { fault = 1; return; }
        size_t n = MIN(len, 12u - offset);
        if (split && len < 12 && !offset) n /= 2;
        memcpy(p->active + offset, data, n);
        struct uart_event evt = {.type = UART_RX_RDY, .data.rx = {p->active, offset, n}};
        p->callback(b->uart, &evt, p->arg);
        data += n;
        len -= n;
        offset += n;
        if (offset == 12) {
            signal_event(b->uart, UART_RX_BUF_RELEASED, p->active);
            p->active = p->next;
            p->next = NULL;
            /* The driver stops when there is no successor buffer. */
            signal_event(b->uart, p->active ? UART_RX_BUF_REQUEST : UART_RX_DISABLED, NULL);
            offset = 0;
        }
    }
    ready(b);
}

static void counts(struct modem_backend_uart *b, uint32_t *held, uint32_t *refs)
{
    struct k_mem_slab *s = &b->async.rx_slab;
    *held = *refs = 0;
    for (unsigned i = 0; i < 4; ++i) {
        struct rx_buf_t *item = (struct rx_buf_t *)(s->buffer + i * 16);
        if (s->active[i]) {
            __ASSERT_NO_MSG(item->ref_counter >= 1 && item->ref_counter <= 4);
            (*held)++;
            *refs += (uint32_t)item->ref_counter;
        } else {
            __ASSERT_NO_MSG(item->ref_counter == 0);
        }
    }
}

struct report {
    uint32_t queued, partial, held, refs, reopened, final_held, final_refs, length;
    uint8_t bytes[64];
};

API int z_pipe(unsigned old_n, unsigned read_n, unsigned split, unsigned width, struct report *out)
{
    if (!out || !old_n || old_n >= 48 || old_n % 12 == 0 || read_n > old_n ||
        !width || width > 64 || split > 1 ||
        (split && (old_n >= 24 || old_n % 12 < 2))) return -1;
    memset(out, 0, sizeof(*out));
    struct port port = {0};
    const struct device dev = {&port};
    struct modem_backend_uart b = {.uart = &dev};
    uint8_t old[48], scratch[64], tx[4];
    for (unsigned i = 0; i < old_n; ++i) old[i] = (uint8_t)"OLD"[i % 3];
    uint8_t *pool = calloc(64, 1);
    if (!pool) return -2;
    fault = 0;
    deferred = NULL;
    struct modem_backend_uart_config cfg = {.uart = &dev, .receive_buf = pool,
        .receive_buf_size = 64, .transmit_buf = tx, .transmit_buf_size = sizeof(tx)};
    int ret = -3;
    if (!modem_backend_uart_async_is_supported(&b) ||
        modem_backend_uart_async_init(&b, &cfg) || modem_pipe_open(&b.pipe, 1)) goto end;
    feed(&b, old, old_n, split);
    if (read_n && (modem_pipe_receive(&b.pipe, scratch, read_n) != (int)read_n ||
                   memcmp(old, scratch, read_n))) goto end;
    ready(&b);
    if (modem_pipe_close(&b.pipe, 1) || modem_pipe_receive(&b.pipe, scratch, 64) != 0) goto end;
    out->queued = b.async.rx_queue.used;
    out->partial = (uint32_t)b.async.rx_event.len;
    counts(&b, &out->held, &out->refs);
    int rc = modem_pipe_open(&b.pipe, 1);
    if (rc == 0) {
        out->reopened = 1;
        feed(&b, (const uint8_t *)"NEW", 3, false);
        while (out->length < sizeof(out->bytes)) {
            size_t n = MIN(width, sizeof(out->bytes) - out->length);
            int got = modem_pipe_receive(&b.pipe, out->bytes + out->length, n);
            if (got < 0 || got > (int)n) goto end;
            if (!got) break;
            out->length += (uint32_t)got;
            ready(&b);
        }
        if (modem_pipe_close(&b.pipe, 1)) goto end;
    } else if (rc != -ENOMEM) {
        goto end;
    }
    counts(&b, &out->final_held, &out->final_refs);
    if (!fault && !b.receive_dropped && !deferred && !port.active && !port.next) ret = 0;
end:
    free(pool);
    return ret;
}

#include "lifecycle.c"
#include "delayed.c"
#include "repeat.c"
