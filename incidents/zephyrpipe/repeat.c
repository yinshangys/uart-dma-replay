/* One notification per open. Read to empty on the terminal round.
 * A reference can be live without being lost. Count the two separately. */
struct repeat_row {
    uint32_t opened, length, stale, queued, partial, held, refs, lost_refs;
    uint8_t bytes[48];
};

/* rows has space for rounds entries. Count a terminal -ENOMEM as an attempt. */
API int z_repeat(unsigned n, unsigned read_n, unsigned rounds, struct repeat_row *rows)
{
    if (!rows || !n || n >= 12 || read_n > n || !rounds || rounds > 100000) return -1;
    struct port port = {0};
    const struct device dev = {&port};
    struct modem_backend_uart b = {.uart = &dev};
    uint8_t sent[12], scratch[48], tx[4];
    uint8_t *pool = calloc(64, 1);
    if (!pool) return -2;
    fault = 0;
    deferred = NULL;
    struct modem_backend_uart_config cfg = {.uart = &dev, .receive_buf = pool,
        .receive_buf_size = 64, .transmit_buf = tx, .transmit_buf_size = sizeof(tx)};
    int result = -3;
    if (!modem_backend_uart_async_is_supported(&b) ||
        modem_backend_uart_async_init(&b, &cfg)) goto end;
    for (unsigned i = 0; i < rounds; ++i) {
        struct repeat_row *row = &rows[i];
        memset(row, 0, sizeof(*row));
        int rc = modem_pipe_open(&b.pipe, 1);
        if (rc == 0) {
            row->opened = 1;
            /* Four blocks hold at most 44 bytes. Marker wrap is well beyond
             * any readable backlog with this fixed read quota. */
            uint8_t marker = (uint8_t)(1 + i % 251);
            memset(sent, marker, n);
            feed(&b, sent, n, false);
            size_t want = i + 1 == rounds ? sizeof(row->bytes) : read_n;
            if (want) {
                int got = modem_pipe_receive(&b.pipe, row->bytes, want);
                if (got < 0 || (size_t)got > want) goto end;
                row->length = (uint32_t)got;
                for (int j = 0; j < got; ++j) row->stale += row->bytes[j] != marker;
                ready(&b);
            }
            if (i + 1 == rounds && modem_pipe_receive(&b.pipe, scratch, sizeof(scratch)) != 0)
                goto end;
            if (modem_pipe_close(&b.pipe, 1) != 0) goto end;
        } else if (rc != -ENOMEM) {
            goto end;
        }
        if (modem_pipe_receive(&b.pipe, scratch, sizeof(scratch)) != 0 ||
            fault || b.receive_dropped || deferred || port.active || port.next ||
            b.receive_ready_work.pending) goto end;
        row->queued = b.async.rx_queue.used;
        row->partial = (uint32_t)b.async.rx_event.len;
        counts(&b, &row->held, &row->refs);
        uint32_t visible = row->queued + (row->partial != 0);
        if (fault || row->held != row->refs || row->refs < visible) goto end;
        row->lost_refs = row->refs - visible;
        if (!row->opened || i + 1 == rounds) {
            result = (int)(i + 1);
            break;
        }
    }
end:
    free(pool);
    return result;
}
