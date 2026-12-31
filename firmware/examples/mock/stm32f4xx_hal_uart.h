/* Host-test double only. HAL event numbers intentionally differ from UDR. */
#ifndef UDR_TEST_UART_H
#define UDR_TEST_UART_H
#include "stm32f4xx_hal_dma.h"
enum { HAL_UART_RXEVENT_TC = 0, HAL_UART_RXEVENT_HT = 1, HAL_UART_RXEVENT_IDLE = 2 };
enum { HAL_UART_ERROR_PE = 1, HAL_UART_ERROR_NE = 2, HAL_UART_ERROR_FE = 4,
       HAL_UART_ERROR_ORE = 8, HAL_UART_ERROR_DMA = 16 };
enum { UART_WORDLENGTH_8B = 1, UART_PARITY_NONE };
typedef enum { HAL_OK, HAL_ERROR, HAL_BUSY } HAL_StatusTypeDef;
typedef struct {
    volatile unsigned CR1, CR3, DR;
} USART_TypeDef;
enum { USART_CR1_UE = 1, USART_CR1_RE = 2, USART_CR1_IDLEIE = 4, USART_CR3_DMAR = 8 };
typedef struct {
    USART_TypeDef *Instance;
    DMA_HandleTypeDef *hdmarx;
    struct { unsigned WordLength, Parity; } Init;
    unsigned event, error, early, busy, abort_fail, abort_busy;
    unsigned starts, aborts, stale_dma, wrong_address, omit_cr;
} UART_HandleTypeDef;
static inline uint32_t HAL_UART_GetError(const UART_HandleTypeDef *u) { return u->error; }
static inline unsigned HAL_UARTEx_GetRxEventType(UART_HandleTypeDef *u) { return u->event; }
static inline HAL_StatusTypeDef HAL_UARTEx_ReceiveToIdle_DMA(UART_HandleTypeDef *u, uint8_t *dst, uint16_t n) {
    ++u->starts;
    if (u->busy) return HAL_BUSY;
    DMA_HandleTypeDef *d = u->hdmarx;
    u->error = 0;
    u->Instance->CR1 |= USART_CR1_IDLEIE;
    u->Instance->CR3 |= USART_CR3_DMAR;
    /* Model the old HAL returning success without enabling the stream. */
    if (u->stale_dma) return HAL_OK;
    d->ndtr = n - u->early;
    d->pending = 0;
    d->State = HAL_DMA_STATE_BUSY;
    d->Lock = HAL_LOCKED;
    d->ErrorCode = HAL_DMA_ERROR_NONE;
    d->Instance->PAR = (uintptr_t)&u->Instance->DR;
    d->Instance->M0AR = (uintptr_t)dst + u->wrong_address;
    d->Instance->CR = (DMA_SxCR_EN | DMA_SxCR_CIRC | DMA_IT_TE | DMA_IT_DME |
                       DMA_IT_HT | DMA_IT_TC) & ~u->omit_cr;
    return HAL_OK;
}
static inline HAL_StatusTypeDef HAL_UART_AbortReceive(UART_HandleTypeDef *u) {
    ++u->aborts;
    if (u->abort_busy) return HAL_BUSY;
    if (u->abort_fail) return HAL_ERROR;
    u->Instance->CR1 &= ~USART_CR1_IDLEIE;
    u->Instance->CR3 &= ~USART_CR3_DMAR;
    u->hdmarx->Instance->CR &= ~DMA_SxCR_EN;
    u->hdmarx->State = HAL_DMA_STATE_READY;
    u->hdmarx->Lock = HAL_UNLOCKED;
    return HAL_OK;
}
#endif
