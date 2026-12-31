/* Optional one-way USART1 demo. Wait for ready == 1 in the debugger before
 * starting the host sender. A plain TXD/GND cable cannot pause that sender.
 * Stop after a hardware fault rather than falsely acknowledging a restart.
 * For an acknowledged flow-control link replace hold/release below. */
#include "demo.h"

static udr_receiver receiver;
volatile udr_demo_status udr_monitor;

static int hold(void *ctx) {
    (void)ctx;
    udr_monitor.ready = 0;
    return udr_monitor.started == 0;
}
static void release(void *ctx) {
    (void)ctx;
    udr_monitor.started = 1;
    udr_monitor.ready = 1;
}
static void deliver(void *ctx, const udr_packet *packet) {
    (void)ctx;
    udr_monitor.last_seq = packet->seq;
    udr_monitor.payload_bytes += packet->length;
    ++udr_monitor.frames;
}
static void observe(void *ctx, unsigned flags) {
    (void)ctx;
    if (flags & UDR_RX_LOSS) ++udr_monitor.loss_wakeups;
    if (flags & UDR_RX_ERROR) udr_monitor.ready = 0;
    if (flags & UDR_RX_STOPPED) {
        udr_monitor.ready = 0;
        udr_monitor.stopped = 1;
        /* Add board-specific shutdown or notify the application supervisor. */
    }
}

int udr_demo_create(UART_HandleTypeDef *uart) {
    const udr_receiver_io io = { NULL, deliver, hold, release, observe };
    return udr_receiver_create(&receiver, uart, &io, 2);
}

/* Merge these calls into existing callback dispatchers if already defined. */
void HAL_UARTEx_RxEventCallback(UART_HandleTypeDef *uart, uint16_t size) {
    (void)size;
    udr_cube_event_isr(&receiver.link, uart);
}
void HAL_UART_ErrorCallback(UART_HandleTypeDef *uart) {
    udr_cube_error_isr(&receiver.link, uart);
}
