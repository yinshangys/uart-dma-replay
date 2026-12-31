#include "model.h"
DMA_Bank bank;
DMA_Unit unit;
USART_TypeDef usart;
DMA_HandleTypeDef dma;
UART_HandleTypeDef uart;
unsigned starts, aborts, stale, omit_ht, wrong_address, early, abort_busy, abort_failure;
#ifndef UDR_QEMU
unsigned priority[64], enabled[64], pending[64], grouping;
#endif

void model_init(void) {
    usart = (USART_TypeDef){.CR1=USART_CR1_UE | USART_CR1_RE};
    dma = (DMA_HandleTypeDef){
        .Instance = &unit, .Parent = &uart, .State = HAL_DMA_STATE_READY,
        .Init = {.Mode = DMA_CIRCULAR, .MemInc = DMA_MINC_ENABLE}
    };
    uart = (UART_HandleTypeDef){
        .Instance = &usart, .hdmarx = &dma, .RxState = HAL_UART_STATE_READY,
        .Init = {.Mode = UART_MODE_RX, .WordLength = UART_WORDLENGTH_8B, .StopBits = UART_STOPBITS_1}
    };
#if defined(STM32F407xx)
    dma.Init.Channel = DMA_CHANNEL_4;
#endif
    CONTROL = 0;
    FLAGS = 0;
    starts = aborts = stale = omit_ht = wrong_address = early = abort_busy = abort_failure = 0;
#ifdef UDR_QEMU
    PRIO(IRQ_DMA) = PRIO(USART1_IRQn) = 0x60;
#else
    priority[IRQ_DMA] = priority[USART1_IRQn] = 6;
    enabled[IRQ_DMA] = enabled[USART1_IRQn] = 1;
    grouping = 3;
#endif
}

HAL_StatusTypeDef HAL_UARTEx_ReceiveToIdle_DMA(UART_HandleTypeDef *u, uint8_t *dst, uint16_t length) {
    ++starts;
    u->RxState = HAL_UART_STATE_BUSY_RX;
    u->Instance->CR1 |= USART_CR1_IDLEIE;
    u->Instance->CR3 |= USART_CR3_DMAR | USART_CR3_EIE;
    NDTR_VALUE = length - early;
    if (stale) return HAL_OK;
    u->hdmarx->State = HAL_DMA_STATE_BUSY;
    u->hdmarx->Lock = HAL_LOCKED;
    u->hdmarx->ErrorCode = 0;
    FLAGS = 0;
    MEM = (uintptr_t)dst + wrong_address;
#if defined(STM32F103xB)
    unit.CPAR = (uintptr_t)&usart.DR;
    CONTROL = DMA_CCR_CIRC | DMA_CCR_MINC | DMA_CCR_EN | DMA_CCR_HTIE | DMA_CCR_TCIE | DMA_CCR_TEIE;
#else
    unit.PAR = (uintptr_t)&usart.DR;
    CONTROL = DMA_CHANNEL_4 | DMA_SxCR_CIRC | DMA_SxCR_MINC | DMA_SxCR_EN | DMA_SxCR_HTIE |
              DMA_SxCR_TCIE | DMA_SxCR_TEIE | DMA_SxCR_DMEIE;
#endif
    if (omit_ht) CONTROL &= ~HT_BIT;
    return HAL_OK;
}
HAL_StatusTypeDef HAL_UART_AbortReceive(UART_HandleTypeDef *u) {
    ++aborts;
    if (abort_busy) return HAL_BUSY;
    if (abort_failure) return HAL_ERROR;
    u->RxState = HAL_UART_STATE_READY;
    u->Instance->CR1 &= ~USART_CR1_IDLEIE;
    u->Instance->CR3 = 0;
    u->hdmarx->State = HAL_DMA_STATE_READY;
    u->hdmarx->Lock = HAL_UNLOCKED;
    CONTROL = 0;
    return HAL_OK;
}
