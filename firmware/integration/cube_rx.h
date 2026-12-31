/* USART1 RX only. One statically allocated, zero-initialized object. */
#ifndef UDR_CUBE_RX_H
#define UDR_CUBE_RX_H
#include "FreeRTOS.h"
#include "task.h"
#if defined(STM32F103xB)
#if defined(USE_HAL_DRIVER)
#include "stm32f1xx_hal.h" /* Cube's configured module include order */
#else
#include "stm32f1xx_hal_dma.h"
#include "stm32f1xx_hal_uart.h"
#endif
#elif defined(STM32F407xx)
#if defined(USE_HAL_DRIVER)
#include "stm32f4xx_hal.h"
#else
#include "stm32f4xx_hal_dma.h"
#include "stm32f4xx_hal_uart.h"
#endif
#else
#error "Select STM32F103xB or STM32F407xx and check the DMA route"
#endif
#include "udr_port.h"

enum {
    UDR_RX_DATA = 1u,       /* bytes drained, not necessarily a full frame */
    UDR_RX_LOSS = 2u,       /* window or FIFO rejection observed */
    UDR_RX_ERROR = 4u,      /* hardware fault, recovery required */
    UDR_RX_WRONG_TASK = 8u
};

typedef struct {
    udr_port port;
    uint8_t ring[128];
    uint16_t slots[512], scratch[64];
    UART_HandleTypeDef *uart;
    TaskHandle_t owner;
    atomic_uint blocked;
} udr_cube;

/* Call once from the receiving task with an idle sender and initialized
 * UART1/DMA. This task reserves its notification slot 0 for this driver. */
int udr_cube_start(udr_cube *rx, UART_HandleTypeDef *uart, udr_delivery deliver, void *ctx);
/* ISR only. Forward from HAL_UARTEx_RxEventCallback / HAL_UART_ErrorCallback.
 * Both IRQs require the same FreeRTOS-safe preemption priority. */
void udr_cube_event_isr(udr_cube *rx, UART_HandleTypeDef *uart);
void udr_cube_error_isr(udr_cube *rx, UART_HandleTypeDef *uart);
/* Owner task only. Wait at most 'wait' ticks if empty, drain up to 64 bytes.
 * Returns OR of UDR_RX_* event bits. Call again immediately for a backlog. */
unsigned udr_cube_service(udr_cube *rx, TickType_t wait);
/* Owner task only, after error, once sender is silent and HAL IRQ callbacks
 * have finished. Returns UDR_RX_RUNNING / BLOCKED / LATCHED, or -1 on misuse. */
int udr_cube_recover(udr_cube *rx);
#endif
