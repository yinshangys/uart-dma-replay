/* A complete single-consumer policy for a sender that can be paused. */
#include "receiver.h"
#if !configSUPPORT_STATIC_ALLOCATION || !INCLUDE_vTaskSuspend
#error "Enable static allocation and vTaskSuspend, or supply a task using cube_rx.h"
#endif

static int restart(udr_receiver *rx) {
    if (!rx->io.pause(rx->io.ctx)) return 0;
    for (;;) {
        int status = udr_cube_recover(&rx->link);
        if (status == UDR_RX_RUNNING) {
            rx->io.resume(rx->io.ctx);
            return 1;
        }
        if (status != UDR_RX_BLOCKED) return 0;
        /* Service collected pending LOSS bits before reporting ERROR.
         * Admission stays blocked. An asynchronous abort completion can
         * wake the task early, otherwise retry after two ticks. */
        uint32_t ignored;
        (void)xTaskNotifyWait(0, UINT32_MAX, &ignored, 2);
    }
}

static void consume(void *arg) {
    udr_receiver *rx = arg;
    udr_receiver_io *io = &rx->io;
    if (io->pause(io->ctx) && udr_cube_start(&rx->link, rx->uart, io->deliver, io->ctx)) {
        io->resume(io->ctx);
        for (;;) {
            unsigned flags = udr_cube_service(&rx->link, portMAX_DELAY);
            if (flags) io->event(io->ctx, flags);
            if ((flags & UDR_RX_WRONG_TASK) || ((flags & UDR_RX_ERROR) && !restart(rx))) break;
        }
    }
    /* A terminal error needs application-owned shutdown. Do not reset the
     * SPSC queue under an active producer or resume an unverified link. */
    io->event(io->ctx, UDR_RX_STOPPED);
    for (;;) vTaskSuspend(NULL);
}

int udr_receiver_create(udr_receiver *rx, UART_HandleTypeDef *uart,
                        const udr_receiver_io *io, UBaseType_t priority) {
    if (!rx || rx->uart || !uart || !io || !io->deliver || !io->pause ||
        !io->resume || !io->event || !priority || priority >= configMAX_PRIORITIES)
        return 0;
    rx->uart = uart;
    rx->io = *io;
    if (xTaskCreateStatic(consume, "uart-rx", sizeof rx->stack / sizeof rx->stack[0],
                          rx, priority, rx->stack, &rx->control)) return 1;
    rx->uart = NULL;
    return 0;
}
