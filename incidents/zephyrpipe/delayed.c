/* Close asynchronously. Release both buffers, then signal DISABLED.
 * mask controls whether queued work runs after either release. */
struct async_report {
    uint32_t at_return, after_first, after_second, total, held, refs, length, final_refs;
    uint8_t bytes[8];
};

static void observe_closed(struct modem_pipe *pipe, enum modem_pipe_event event, void *context)
{
    (void)pipe;
    if (event == MODEM_PIPE_EVENT_CLOSED) ++*(uint32_t *)context;
}

static void dispatch_closed(struct modem_pipe *pipe)
{
    if (deferred) (void)k_event_wait(&pipe->event, PIPE_EVENT_CLOSED_BIT, false, 1);
}

API int z_delayed(unsigned take, unsigned split, unsigned mask, struct async_report *out)
{
    if (!out || take > 3 || split > 1 || mask > 3) return -1;
    memset(out, 0, sizeof(*out));
    struct port port = {0};
    const struct device dev = {&port};
    struct modem_backend_uart b = {.uart = &dev};
    uint8_t scratch[4], tx[4];
    uint8_t *pool = calloc(64, 1);
    if (!pool) return -2;
    uint32_t seen = 0, held = 0;
    int ret = -3;
    deferred = NULL;
    fault = 0;
    struct modem_backend_uart_config cfg = {.uart = &dev, .receive_buf = pool,
        .receive_buf_size = 64, .transmit_buf = tx, .transmit_buf_size = sizeof(tx)};
    if (!modem_backend_uart_async_is_supported(&b) ||
        modem_backend_uart_async_init(&b, &cfg) || modem_pipe_open(&b.pipe, 1)) goto end;
    b.pipe.callback = observe_closed;
    b.pipe.user_data = &seen;
    feed(&b, (const uint8_t *)"OLD", 3, split);
    if (take && (modem_pipe_receive(&b.pipe, scratch, take) != (int)take ||
                 memcmp(scratch, "OLD", take))) goto end;
    ready(&b);
    delay_stop = true;
    if (modem_pipe_close_async(&b.pipe) || !stop_requested || !port.active || !port.next) goto end;
    delay_stop = stop_requested = false;
    dispatch_closed(&b.pipe);
    out->at_return = seen;
    signal_event(&dev, UART_RX_BUF_RELEASED, port.active);
    port.active = NULL;
    if (mask & 1) dispatch_closed(&b.pipe);
    out->after_first = seen;
    signal_event(&dev, UART_RX_BUF_RELEASED, port.next);
    port.next = NULL;
    if (mask & 2) dispatch_closed(&b.pipe);
    out->after_second = seen;
    signal_event(&dev, UART_RX_DISABLED, NULL);
    dispatch_closed(&b.pipe);
    out->total = seen;
    counts(&b, &out->held, &out->refs);
    if (!(b.pipe.event.bits & PIPE_EVENT_CLOSED_BIT) || modem_pipe_open(&b.pipe, 1)) goto end;
    feed(&b, (const uint8_t *)"NEW", 3, false);
    int got = modem_pipe_receive(&b.pipe, out->bytes, sizeof(out->bytes));
    if (got < 0 || got > (int)sizeof(out->bytes)) goto end;
    out->length = (uint32_t)got;
    if (modem_pipe_close(&b.pipe, 1)) goto end;
    counts(&b, &held, &out->final_refs);
    if (!fault && !deferred && !port.active && !port.next && !b.receive_dropped &&
        seen == out->total + 1 && held == 0) ret = 0;
end:
    delay_stop = stop_requested = false;
    free(pool);
    return ret;
}
