/* Minimal HAL module selection for this STM32F103C8 SRAM benchmark. */
#ifndef UDR_BENCH_F1_HAL_CONF_H
#define UDR_BENCH_F1_HAL_CONF_H
#define HAL_MODULE_ENABLED
#define HAL_DMA_MODULE_ENABLED
#define HAL_UART_MODULE_ENABLED
#define USE_HAL_UART_REGISTER_CALLBACKS 0U
#define USE_RTOS 0U
#define HSI_VALUE 8000000U
#define TICK_INT_PRIORITY 15U
#define assert_param(expr) ((void)0)
#include "stm32f1xx_hal_dma.h"
#include "stm32f1xx_hal_uart.h"
uint32_t HAL_RCC_GetPCLK1Freq(void);
uint32_t HAL_RCC_GetPCLK2Freq(void);
#endif
