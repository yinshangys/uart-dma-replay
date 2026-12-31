/* The application controls UART rearm outside this delivery task.
 * Use an interrupt priority allowed to call FreeRTOS ...FromISR APIs. */
#include "FreeRTOS.h"
#include "task.h"
#include "freertos_rx.h"

static udr_port *channel;
static StaticTask_t control;
static StackType_t stack[384];
static uint16_t scratch[64];
static TaskHandle_t receiver;

static void receive(void *argument) {
    udr_port *rx = argument;
    for (;;) {
        (void)ulTaskNotifyTake(pdTRUE, portMAX_DELAY);
        while (udr_port_drain(rx, scratch, 64)) { }
    }
}

int udr_os_start(udr_port *port) {
    if (!port || receiver) return 0;
    channel = port;
    receiver = xTaskCreateStatic(receive, "UDR", 384, port, 1, stack, &control);
    return receiver != NULL;
}

/* Enable IRQs only after udr_os_start() succeeds and the scheduler starts.
 * A separate supervisor handles UDR_HALTED, after stopping RX requests. */
void udr_os_notify(udr_input result) {
    if (result == UDR_ADMITTED) {
        BaseType_t wake = pdFALSE;
        vTaskNotifyGiveFromISR(receiver, &wake);
        portYIELD_FROM_ISR(wake);
    }
}

udr_input udr_os_irq(unsigned flags, unsigned ndtr) {
    udr_input result = udr_port_irq(channel, flags, ndtr);
    udr_os_notify(result);
    return result;
}
