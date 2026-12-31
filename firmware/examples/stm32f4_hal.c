/* STM32F4xx HAL v1.8.3. Dedicated RX handle. No TX DMA on this handle.
 * Do not let the UART and DMA callbacks preempt one another. */
#include "stm32f4_hal.h"

int udr_f4_bind(udr_f4 *link, UART_HandleTypeDef *uart, udr_port *port, uint8_t *ring) {
    if (!link || !uart || !uart->Instance || !uart->hdmarx || !uart->hdmarx->Instance ||
        uart->hdmarx->Parent != uart || !port ||
        !ring || port->config.ring != ring ||
        uart->Init.WordLength != UART_WORDLENGTH_8B ||
        uart->Init.Parity != UART_PARITY_NONE) return 0;
    const DMA_InitTypeDef *d = &uart->hdmarx->Init;
    if (d->Direction != DMA_PERIPH_TO_MEMORY || d->Mode != DMA_CIRCULAR ||
        d->PeriphInc != DMA_PINC_DISABLE || d->MemInc != DMA_MINC_ENABLE ||
        d->PeriphDataAlignment != DMA_PDATAALIGN_BYTE ||
        d->MemDataAlignment != DMA_MDATAALIGN_BYTE ||
        d->FIFOMode != DMA_FIFOMODE_DISABLE) return 0;
    *link = (udr_f4){uart, port, ring};
    return 1;
}

/* HT/TC callbacks can precede the UART error callback in the F4 DMA
 * handler. IDLE can also run before that handler has sampled TE/DME. */
static int dma_error(DMA_HandleTypeDef *dma) {
    return dma->ErrorCode != HAL_DMA_ERROR_NONE ||
           __HAL_DMA_GET_FLAG(dma, __HAL_DMA_GET_TE_FLAG_INDEX(dma)) ||
           __HAL_DMA_GET_FLAG(dma, __HAL_DMA_GET_DME_FLAG_INDEX(dma));
}

/* In F4 HAL v1.8.3, UART_Start_Receive_DMA can report HAL_OK even if
 * HAL_DMA_Start_IT failed. An old NDTR may still equal the ring length.
 * Check both handles and the armed hardware with the peer paused. */
static int armed(udr_f4 *link) {
    UART_HandleTypeDef *u = link->uart;
    DMA_HandleTypeDef *d = u->hdmarx;
    const unsigned stream = DMA_SxCR_EN | DMA_SxCR_CIRC | DMA_IT_HT | DMA_IT_TC |
                            DMA_IT_TE | DMA_IT_DME;
    const unsigned uart = USART_CR1_UE | USART_CR1_RE | USART_CR1_IDLEIE;
    return d->State == HAL_DMA_STATE_BUSY &&
           (d->Instance->CR & stream) == stream &&
           d->Instance->M0AR == (uintptr_t)link->ring &&
           d->Instance->PAR == (uintptr_t)&u->Instance->DR &&
           (u->Instance->CR1 & uart) == uart &&
           (u->Instance->CR3 & USART_CR3_DMAR) &&
           !HAL_UART_GetError(u) && !dma_error(d) &&
           __HAL_DMA_GET_COUNTER(d) == link->port->config.ring_bytes;
}

/* Caller serializes UART, DMA and rearm. Never abort a busy start that
 * did not belong to this call. Roll back a failed postcondition. */
static int arm(udr_f4 *link) {
    UART_HandleTypeDef *u = link->uart;
    DMA_HandleTypeDef *d = u->hdmarx;
    if (d->State != HAL_DMA_STATE_READY || d->Lock != HAL_UNLOCKED ||
        (d->Instance->CR & DMA_SxCR_EN)) return 0;
    unsigned n = link->port->config.ring_bytes;
    HAL_StatusTypeDef rc = HAL_UARTEx_ReceiveToIdle_DMA(u, link->ring, (uint16_t)n);
    if (rc != HAL_OK) return 0;
    if (armed(link)) return 1;
    rc = HAL_UART_AbortReceive(u);
    return rc == HAL_OK || rc == HAL_BUSY ? 0 : -1;
}

int udr_f4_start(udr_f4 *link) {
    /* Initial start only. Reinitialize fully if this call fails. */
    return arm(link) == 1;
}

void udr_f4_error(udr_f4 *link, UART_HandleTypeDef *u) {
    if (u != link->uart) return;
    unsigned code = HAL_UART_GetError(u), causes = 0;
    if (code & HAL_UART_ERROR_PE) causes |= UDR_FAULT_PE;
    if (code & HAL_UART_ERROR_FE) causes |= UDR_FAULT_FE;
    if (code & HAL_UART_ERROR_NE) causes |= UDR_FAULT_NE;
    if (code & HAL_UART_ERROR_ORE) causes |= UDR_FAULT_ORE;
    if ((code & HAL_UART_ERROR_DMA) || dma_error(u->hdmarx)) causes |= UDR_FAULT_DMA;
    udr_port_fault(link->port, causes ? causes : UDR_FAULT_LINE);
}

udr_input udr_f4_event(udr_f4 *link, UART_HandleTypeDef *u) {
    if (u != link->uart) return UDR_NO_DATA;
    if (HAL_UART_GetError(u) || dma_error(u->hdmarx)) {
        udr_f4_error(link, u);
        return UDR_HALTED;
    }
    unsigned event;
    switch (HAL_UARTEx_GetRxEventType(u)) {
    case HAL_UART_RXEVENT_HT:   event = UDR_WINDOW_HT; break;
    case HAL_UART_RXEVENT_TC:   event = UDR_WINDOW_TC; break;
    case HAL_UART_RXEVENT_IDLE: event = UDR_PORT_IDLE; break;
    default: return udr_port_irq(link->port, 0, 0);
    }
    DMA_HandleTypeDef *dma = u->hdmarx;
    unsigned ndtr = __HAL_DMA_GET_COUNTER(dma);
    unsigned pending = 0;
    if (__HAL_DMA_GET_FLAG(dma, __HAL_DMA_GET_HT_FLAG_INDEX(dma))) pending |= UDR_WINDOW_HT;
    if (__HAL_DMA_GET_FLAG(dma, __HAL_DMA_GET_TC_FLAG_INDEX(dma))) pending |= UDR_WINDOW_TC;
    /* If IDLE ran first, the still-pending boundary callback will take a
     * fresh NDTR and include the tail. Never clear another handler's flags. */
    if (event == UDR_PORT_IDLE && pending) return UDR_NO_DATA;
    if (pending) event = UDR_WINDOW_HT | UDR_WINDOW_TC;
    return udr_port_irq(link->port, event, ndtr);
}

/* Task or main loop only. Caller quiesces peer, waits for HAL abort/error
 * completion and serializes UART + DMA IRQs, keeping the HAL tick alive. */
unsigned udr_f4_rearm(udr_f4 *link) {
    udr_port *p = link->port;
    if (p->fault.state != UDR_RX_BLOCKED) return p->fault.state;
    HAL_StatusTypeDef rc = HAL_UART_AbortReceive(link->uart);
    int ready = rc == HAL_OK ? arm(link) : rc == HAL_BUSY ? 0 : -1;
    return udr_port_rearm(p, ready, ready == 1 ? p->config.ring_bytes : 0);
}
