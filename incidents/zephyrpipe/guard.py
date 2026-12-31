"""Local HWFC experiment. Only used with the source pinned by zephyrpipe."""
from hashlib import sha256

from engine import require

PREFIX = "modem_backend_uart_async_hwfc_"
DIGEST = "a1c79be4b9f3ac278fe4fc56b19bf2f603760c21c518402f39e5904fb976fb4e"


def guarded(src):
    """Move reclamation to the close worker and admit one reader at a time."""
    def replace(before, after):
        nonlocal src
        require(src.count(before) == 1, "unexpected HWFC site " + before[:55])
        src = src.replace(before, after)

    def region(begin, end, text):
        i = src.index(begin)
        j = src.index(end, i)
        replace(src[i:j], text)

    replace("\tMODEM_BACKEND_UART_ASYNC_STATE_RECOVERY_BIT,\n", """
	MODEM_BACKEND_UART_ASYNC_STATE_RECOVERY_BIT,
	MODEM_BACKEND_UART_ASYNC_STATE_READING_BIT,
	MODEM_BACKEND_UART_ASYNC_STATE_RX_RUNNING_BIT,
	MODEM_BACKEND_UART_ASYNC_STATE_CLOSE_PENDING_BIT,
""".lstrip("\n"))
    # Set before enabling because the UART may call back synchronously.
    enable = "\tret = uart_rx_enable(backend->uart, buf->buf,"
    require(src.count(enable) == 2, "expected initial and recovery starts")
    src = src.replace(enable, """	atomic_set_bit(&backend->async.common.state,
		       MODEM_BACKEND_UART_ASYNC_STATE_RX_RUNNING_BIT);
""" + enable)
    replace("\tif (ret) {\n\t\trx_buf_unref(&backend->async, buf->buf);", """	if (ret) {
		atomic_clear_bit(&backend->async.common.state,
				 MODEM_BACKEND_UART_ASYNC_STATE_RX_RUNNING_BIT);
		rx_buf_unref(&backend->async, buf->buf);""")
    region("static bool " + PREFIX + "is_uart_stopped(", "static bool " + PREFIX + "is_open(",
           """static void hwfc_try_closed(struct modem_backend_uart *backend)
{
	/* The only remaining bit must be the completed close request. */
	if (atomic_cas(&backend->async.common.state,
		       BIT(MODEM_BACKEND_UART_ASYNC_STATE_CLOSE_PENDING_BIT), 0)) {
		modem_work_submit(&backend->async.common.rx_disabled_work);
	}
}

""")
    region("\tcase UART_RX_DISABLED:", "\tcase UART_RX_STOPPED:", """	case UART_RX_DISABLED: {
		atomic_t *state = &backend->async.common.state;
		atomic_val_t old, next;

		do {
			old = atomic_get(state);
			next = old & ~BIT(MODEM_BACKEND_UART_ASYNC_STATE_RX_RUNNING_BIT);
			if (old & BIT(MODEM_BACKEND_UART_ASYNC_STATE_OPEN_BIT)) {
				next |= BIT(MODEM_BACKEND_UART_ASYNC_STATE_RECOVERY_BIT);
			}
		} while (!atomic_cas(state, old, next));

		if ((next & ~old) & BIT(MODEM_BACKEND_UART_ASYNC_STATE_RECOVERY_BIT)) {
			modem_work_schedule(&backend->receive_ready_work, K_NO_WAIT);
		}
		break;
	}

""")
    replace("""	if (modem_backend_uart_async_hwfc_is_uart_stopped(backend)) {
		modem_work_submit(&backend->async.common.rx_disabled_work);
	}""", "\thwfc_try_closed(backend);")
    replace("\tsize_t copy_size = 0;\n", """	size_t copy_size = 0;
	atomic_t *state = &backend->async.common.state;
	atomic_val_t old;

	do {
		old = atomic_get(state);
		if (!(old & BIT(MODEM_BACKEND_UART_ASYNC_STATE_OPEN_BIT)) ||
		    (old & BIT(MODEM_BACKEND_UART_ASYNC_STATE_READING_BIT))) {
			return 0;
		}
	} while (!atomic_cas(state, old, old | BIT(MODEM_BACKEND_UART_ASYNC_STATE_READING_BIT)));
""")
    replace("\treturn (int)received;", """	atomic_clear_bit(state, MODEM_BACKEND_UART_ASYNC_STATE_READING_BIT);
	return (int)received;""")
    replace("""	if (!atomic_test_and_clear_bit(&backend->async.common.state,
				       MODEM_BACKEND_UART_ASYNC_STATE_OPEN_BIT)) {
		return 0;
	}""", """	atomic_t *state = &backend->async.common.state;
	atomic_val_t old;

	do {
		old = atomic_get(state);
		if (!(old & BIT(MODEM_BACKEND_UART_ASYNC_STATE_OPEN_BIT))) {
			return 0;
		}
		if (old & BIT(MODEM_BACKEND_UART_ASYNC_STATE_READING_BIT)) {
			return -EBUSY;
		}
	} while (!atomic_cas(state, old, old & ~BIT(MODEM_BACKEND_UART_ASYNC_STATE_OPEN_BIT)));""")
    replace("\t\tLOG_ERR_PM_DEVICE_RUNTIME_PUT(backend->uart, ret);\n\t\treturn ret;\n\t}\n\n\treturn 0;",
            """		LOG_ERR_PM_DEVICE_RUNTIME_PUT(backend->uart, ret);
	}

	atomic_set_bit(state, MODEM_BACKEND_UART_ASYNC_STATE_CLOSE_PENDING_BIT);
	hwfc_try_closed(backend);
	return ret < 0 ? ret : 0;""")
    replace("\tmodem_pipe_notify_closed(&backend->pipe);", """	struct rx_queue_event entry;

	if (async->rx_event.len != 0) {
		rx_buf_unref(async, async->rx_event.buf);
		async->rx_event = (struct rx_queue_event){0};
	}
	while (k_msgq_get(&async->rx_queue, &entry, K_NO_WAIT) == 0) {
		rx_buf_unref(async, entry.buf);
	}
	modem_pipe_notify_closed(&backend->pipe);""")
    require(sha256(src.encode()).hexdigest() == DIGEST, "unexpected lifecycle patch")
    return src
