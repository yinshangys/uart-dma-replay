/* Zephyr HWFC close checkpoints. Compiled in the same TU as probe.c. */
enum { CLOSE_OK, WAIT_EXPIRED, RETRY };
struct close_report {
    uint32_t close_result, during_read, before_disabled, closed, held, refs;
    uint32_t open_success, running, length, final_held, final_refs;
    uint8_t bytes[64];
};
struct session {
    struct modem_backend_uart *backend;
    struct close_report *out;
    unsigned point;
    bool called;
};
static _Thread_local struct session *current_session;

static void request_close(unsigned point)
{
    struct session *s = current_session;
    if (point != s->point || s->called) return;
    s->called = true;
    interrupt_at = NULL;
    int rc = modem_pipe_close(&s->backend->pipe, 1);
    if (rc != 0 && rc != -EAGAIN && rc != -EBUSY) fault = 1;
    s->out->close_result = rc == -EAGAIN ? WAIT_EXPIRED : rc == -EBUSY ? RETRY : CLOSE_OK;
    if (point != SERIAL) {
        s->out->during_read = !!(s->backend->pipe.event.bits & PIPE_EVENT_CLOSED_BIT);
    }
}

API int z_close(unsigned n, unsigned take, unsigned point, struct close_report *out)
{
    /* Exactly four full blocks exhaust the slab. For the small inputs we
     * only send one notification, keeping an unused second block in flight. */
    if (!out || !n || (n > 11 && n != 48) || take > n || point > IN_RECOVERY ||
        (point == IN_READ && (!take || n > 11)) ||
        (point == IN_RECOVERY && (n != 48 || take < 12))) return -1;
    memset(out, 0, sizeof(*out));
    struct port port = {0};
    const struct device dev = {&port};
    struct modem_backend_uart b = {.uart = &dev};
    struct session session = {&b, out, point, false};
    uint8_t sent[48], scratch[64], tx[4];
    for (unsigned i = 0; i < n; ++i) sent[i] = (uint8_t)"OLD"[i % 3];
    uint8_t *pool = calloc(64, 1);
    if (!pool) return -2;
    fault = 0;
    deferred = NULL;
    submitted_before_disabled = false;
    struct modem_backend_uart_config cfg = {.uart = &dev, .receive_buf = pool,
        .receive_buf_size = 64, .transmit_buf = tx, .transmit_buf_size = sizeof(tx)};
    int ret = -3;
    if (!modem_backend_uart_async_is_supported(&b) ||
        modem_backend_uart_async_init(&b, &cfg) || modem_pipe_open(&b.pipe, 1)) goto end;
    feed(&b, sent, n, false);
    if ((n == 48) != (port.active == NULL)) goto end;
    current_session = &session;
    interrupt_at = request_close;
    if (take && (modem_pipe_receive(&b.pipe, scratch, take) != (int)take ||
                 memcmp(sent, scratch, take))) goto end;
    ready(&b);
    request_close(SERIAL);
    if (!session.called) goto end;
    if (out->close_result == RETRY && modem_pipe_close(&b.pipe, 1)) goto end;
    /* A recovery interrupted by close may have just submitted a late worker. */
    if (deferred) (void)k_event_wait(&b.pipe.event, PIPE_EVENT_CLOSED_BIT, false, 1);
    out->before_disabled = submitted_before_disabled;
    out->closed = !!(b.pipe.event.bits & PIPE_EVENT_CLOSED_BIT);
    counts(&b, &out->held, &out->refs);
    /* Even if close timed out, inspect one immediate open as a diagnostic.
     * Never send into a stopped receiver or reopen inside the paused read. */
    int rc = modem_pipe_open(&b.pipe, 1);
    if (rc && rc != -ENOMEM) goto end;
    out->open_success = rc == 0;
    out->running = port.active != NULL;
    if (out->running) {
        feed(&b, (const uint8_t *)"NEW", 3, false);
        int got = modem_pipe_receive(&b.pipe, out->bytes, sizeof(out->bytes));
        if (got < 0 || got > (int)sizeof(out->bytes)) goto end;
        out->length = (uint32_t)got;
        ready(&b);
        if (modem_pipe_receive(&b.pipe, scratch, sizeof(scratch)) != 0 ||
            modem_pipe_close(&b.pipe, 1)) goto end;
    }
    counts(&b, &out->final_held, &out->final_refs);
    if (!fault && !b.receive_dropped && !deferred && !port.active && !port.next) ret = 0;
end:
    interrupt_at = NULL;
    current_session = NULL;
    free(pool);
    return ret;
}
