#include "stm32f4_hal.h"
#include <stdio.h>

#define CHECK(x) do { if (!(x)) { fprintf(stderr, "HAL check %d: %s\n", __LINE__, #x); return 1; } } while (0)
static void consume(void *ctx, const udr_packet *packet) { (void)ctx; (void)packet; }

int main(void) {
    uint8_t ring[32] = {0};
    uint16_t slots[64];
    udr_port port;
    const udr_port_config config = {
        .ring=ring, .ring_bytes=32, .slots=slots, .slot_count=64,
        .retry_limit=3, .max_payload=8, .deliver=consume
    };
    udr_f4 link;
    DMA_Stream_TypeDef stream = {0};
    USART_TypeDef regs = {.CR1=USART_CR1_UE | USART_CR1_RE};
    DMA_HandleTypeDef dma = {
        .Instance=&stream, .State=HAL_DMA_STATE_READY,
        .Init={DMA_PERIPH_TO_MEMORY, DMA_CIRCULAR, DMA_PINC_DISABLE, DMA_MINC_ENABLE,
                              DMA_PDATAALIGN_BYTE, DMA_MDATAALIGN_BYTE, DMA_FIFOMODE_DISABLE}
    };
    UART_HandleTypeDef uart = {.Instance=&regs, .hdmarx=&dma,
                               .Init={UART_WORDLENGTH_8B, UART_PARITY_NONE}};
    UART_HandleTypeDef other = {0};
    CHECK(udr_port_init(&port, &config));
    CHECK(!udr_f4_bind(&link, &uart, &port, ring));
    dma.Parent = &uart;
    dma.Init.Mode = 0;
    CHECK(!udr_f4_bind(&link, &uart, &port, ring));
    dma.Init.Mode = DMA_CIRCULAR;
    CHECK(udr_f4_bind(&link, &uart, &port, ring));
    dma.ndtr = sizeof ring;
    dma.Lock = HAL_LOCKED;
    CHECK(!udr_f4_start(&link) && !uart.starts && !uart.aborts);
    dma.Lock = HAL_UNLOCKED;
    stream.CR = DMA_SxCR_EN;
    CHECK(!udr_f4_start(&link) && !uart.starts && !uart.aborts);
    stream.CR = 0;
    uart.busy = 1;
    CHECK(!udr_f4_start(&link) && uart.starts == 1 && !uart.aborts);
    uart.busy = 0;
    uart.stale_dma = 1;
    CHECK(!udr_f4_start(&link) && dma.ndtr == sizeof ring && uart.aborts == 1);
    CHECK(!(regs.CR3 & USART_CR3_DMAR) && !(regs.CR1 & USART_CR1_IDLEIE));
    uart.stale_dma = 0;
    uart.wrong_address = 1;
    CHECK(!udr_f4_start(&link) && uart.aborts == 2);
    uart.wrong_address = 0;
    uart.omit_cr = DMA_IT_HT;
    CHECK(!udr_f4_start(&link) && uart.aborts == 3);
    uart.omit_cr = 0;
    CHECK(udr_port_init(&port, &config));
    CHECK(udr_f4_start(&link));
    CHECK(udr_f4_event(&link, &other) == UDR_NO_DATA);
    udr_f4_error(&link, &other);
    uart.event = HAL_UART_RXEVENT_IDLE;
    dma.ndtr = 13;
    dma.pending = __HAL_DMA_GET_HT_FLAG_INDEX(&dma);
    CHECK(udr_f4_event(&link, &uart) == UDR_NO_DATA);
    CHECK(port.input.accepted == 0);
    uart.event = HAL_UART_RXEVENT_HT;
    dma.pending = 0;
    CHECK(udr_f4_event(&link, &uart) == UDR_ADMITTED);
    CHECK(port.input.accepted == 19);
    uart.event = HAL_UART_RXEVENT_IDLE;
    CHECK(udr_f4_event(&link, &uart) == UDR_NO_DATA);
    uart.event = HAL_UART_RXEVENT_TC;
    dma.ndtr = 31;
    CHECK(udr_f4_event(&link, &uart) == UDR_ADMITTED);
    CHECK(port.input.accepted == 33);
    dma.pending = __HAL_DMA_GET_HT_FLAG_INDEX(&dma);
    CHECK(udr_f4_event(&link, &uart) == UDR_DROPPED);
    dma.pending = 0;
    uart.error = HAL_UART_ERROR_FE | HAL_UART_ERROR_DMA;
    CHECK(udr_f4_event(&link, &uart) == UDR_HALTED);
    CHECK(port.fault.causes == (UDR_FAULT_FE | UDR_FAULT_DMA));
    uart.error = HAL_UART_ERROR_NE;
    udr_f4_error(&link, &uart);
    CHECK(port.fault.causes == (UDR_FAULT_FE | UDR_FAULT_DMA | UDR_FAULT_NE));
    uart.early = 1;
    CHECK(udr_f4_rearm(&link) == UDR_RX_BLOCKED);
    uart.early = 0; uart.busy = 1;
    CHECK(udr_f4_rearm(&link) == UDR_RX_BLOCKED);
    uart.busy = 0;
    CHECK(udr_f4_rearm(&link) == UDR_RX_RUNNING);
    CHECK(port.fault.retries == 2 && port.fault.restarts == 1);
    CHECK(port.queue.pending == (UDR_GAP_HW | UDR_GAP_DMA));
    /* DMA error may already be recorded when HT fires, before UART's
     * error callback runs. No data may be admitted in this interval. */
    unsigned accepted = port.input.accepted;
    uart.event = HAL_UART_RXEVENT_HT;
    dma.ndtr = sizeof ring/2;
    dma.ErrorCode = HAL_DMA_ERROR_TE;
    CHECK(!uart.error && udr_f4_event(&link, &uart) == UDR_HALTED);
    CHECK(port.fault.causes == UDR_FAULT_DMA && port.input.accepted == accepted);
    dma.ndtr = sizeof ring;
    uart.stale_dma = 1;
    CHECK(udr_f4_rearm(&link) == UDR_RX_BLOCKED && port.fault.restarts == 1);
    CHECK(!(regs.CR3 & USART_CR3_DMAR) && !(stream.CR & DMA_SxCR_EN));
    uart.stale_dma = 0;
    uart.abort_busy = 1;
    CHECK(udr_f4_rearm(&link) == UDR_RX_BLOCKED);
    uart.abort_busy = 0;
    CHECK(udr_f4_rearm(&link) == UDR_RX_RUNNING && port.fault.restarts == 2);
    uart.event = HAL_UART_RXEVENT_IDLE;
    dma.pending = __HAL_DMA_GET_DME_FLAG_INDEX(&dma);
    dma.ndtr = sizeof ring - 4;
    CHECK(udr_f4_event(&link, &uart) == UDR_HALTED && port.input.accepted == accepted);
    CHECK(udr_f4_rearm(&link) == UDR_RX_RUNNING);
    uart.error = HAL_UART_ERROR_ORE;
    udr_f4_error(&link, &uart);
    uart.abort_fail = 1;
    CHECK(udr_f4_rearm(&link) == UDR_RX_LATCHED);
    puts("HAL adapter model passed");
    return 0;
}
