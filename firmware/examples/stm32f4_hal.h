#ifndef UDR_EXAMPLE_STM32F4_HAL_H
#define UDR_EXAMPLE_STM32F4_HAL_H
#include "stm32f4xx_hal_dma.h"
#include "stm32f4xx_hal_uart.h"
#include "udr_port.h"

typedef struct {
    UART_HandleTypeDef *uart;
    udr_port *port;
    uint8_t *ring;
} udr_f4;

/* One initialized port per handle. Caller owns hardware & serialization.
 * Call bind before initial arm, rearm only when blocked and quiescent. */
int udr_f4_bind(udr_f4 *link, UART_HandleTypeDef *uart, udr_port *port, uint8_t *ring);
int udr_f4_start(udr_f4 *link);
udr_input udr_f4_event(udr_f4 *link, UART_HandleTypeDef *uart);
void udr_f4_error(udr_f4 *link, UART_HandleTypeDef *uart);
unsigned udr_f4_rearm(udr_f4 *link);
#endif
