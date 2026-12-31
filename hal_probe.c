/* Narrow host shim for two pinned STM32L4 revisions. Only the circular,
 * receive-to-idle path is exercised. No MCU timing or IRQ priority model. */
#include "rx.h"
#include <stdlib.h>

typedef struct { uint32_t CCR, CR1, CR3; } Regs;
typedef struct {
    Regs *Instance;
    void *Parent;
    uint16_t remaining;
} DMA_HandleTypeDef;
typedef struct {
    Regs *Instance;
    DMA_HandleTypeDef *hdmarx;
    uint16_t RxXferSize, RxXferCount, RxState, ReceptionType, RxEventType;
} UART_HandleTypeDef;
enum {
    HAL_UART_RXEVENT_HT = RX_HT, HAL_UART_RXEVENT_TC = RX_TC,
    HAL_UART_RXEVENT_IDLE = RX_IDLE, HAL_UART_RECEPTION_TOIDLE = 1,
    HAL_UART_RECEPTION_STANDARD = 0, HAL_UART_STATE_READY = 0,
    DMA_CCR_CIRC = 1, USART_CR3_DMAR = 2, USART_CR3_EIE = 4,
    USART_CR1_PEIE = 8, USART_CR1_IDLEIE = 16
};
#define USE_HAL_UART_REGISTER_CALLBACKS 0
#define HAL_IS_BIT_SET(r,m) (((r) & (m)) != 0U)
#define HAL_IS_BIT_CLR(r,m) (((r) & (m)) == 0U)
#define ATOMIC_CLEAR_BIT(r,m) ((r) &= ~(uint32_t)(m))
#define __HAL_DMA_GET_COUNTER(p) ((p)->remaining)
#define HAL_DMA_Abort(p) abort()
#define HAL_UART_RxHalfCpltCallback(p) abort()
#define HAL_UART_RxCpltCallback(p) abort()

static UART_HandleTypeDef uart;
static DMA_HandleTypeDef dma;
static Regs uart_regs, dma_regs;
static int position;
static uint8_t expected_cause;

static void HAL_UARTEx_RxEventCallback(UART_HandleTypeDef *h, uint16_t size)
{
    if (h != &uart || position != -1 || h->RxEventType != expected_cause) abort();
    position = size;
}

/* Generated from verified ST sources by run.py. */
#include "branches.inc"

API void hal_reset(uint16_t n)
{
    dma_regs = (Regs){ .CCR = DMA_CCR_CIRC };
    uart_regs = (Regs){ .CR3 = USART_CR3_DMAR };
    dma = (DMA_HandleTypeDef){ &dma_regs, &uart, n };
    uart = (UART_HandleTypeDef){ .Instance = &uart_regs, .hdmarx = &dma,
        .RxXferSize = n, .RxXferCount = n, .ReceptionType = HAL_UART_RECEPTION_TOIDLE };
}

API int hal_event(uint8_t cause, uint16_t remaining)
{
    position = -1;
    dma.remaining = remaining;
    expected_cause = cause;
    switch (cause) {
    case RX_HT: UART_DMARxHalfCplt(&dma); break;
    case RX_TC: UART_DMAReceiveCplt(&dma); break;
    case RX_IDLE: idle_dma(&uart); break;
    default: abort();
    }
    return position;
}
