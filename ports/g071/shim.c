/* Host context for the Nucleo-G071RB UART2 DMA-to-software-ring boundary. */
#include "rx.h"
#include <string.h>

enum {
    UART_DMA_BUFFER_SIZE = 16,
    UART_DMA_CIRCULAR_SIZE = 256,
    RING_BUFF_OVERFLOW_SIZE = 100
};
typedef struct { unsigned instance; } UART_HandleTypeDef;
typedef struct {
    uint32_t index_IN, index_OUT, cnt_Handle, cnt_OverFlow;
    uint8_t SkipOverFlow;
} RING_BUFF_STRUCT;

typedef struct {
    UART_HandleTypeDef *huart;
    struct {
        RING_BUFF_STRUCT dmaPtr, circularPtr;
        uint32_t dma_ptrLast;
    } ringBuffer;
    struct {
        uint8_t dma_data[UART_DMA_BUFFER_SIZE];
        uint8_t circularBuffer[UART_DMA_CIRCULAR_SIZE];
    } rx;
} UART_DMA_Struct_t;

static UART_HandleTypeDef uart2 = {2};
static UART_DMA_Struct_t uart2_msg;

/* Original callback compares its signed loop index to a uint32_t length.
 * Keep the exact upstream code and scope the warning exception to it. */
#if defined(__GNUC__) || defined(__clang__)
#pragma GCC diagnostic push
#pragma GCC diagnostic ignored "-Wsign-compare"
#endif
#include "upstream.inc"
#if defined(__GNUC__) || defined(__clang__)
#pragma GCC diagnostic pop
#endif

API void rx_reset(uint16_t capacity)
{
    memset(&uart2_msg, 0, sizeof uart2_msg);
    if (capacity == UART_DMA_BUFFER_SIZE) uart2_msg.huart = &uart2;
    uart2_msg.ringBuffer.dmaPtr.SkipOverFlow = 1;
}

API uint16_t rx_event(uint8_t cause, uint16_t size,
                      const uint8_t *ring, uint8_t *out)
{
    (void)cause;
    if (!uart2_msg.huart || size > UART_DMA_BUFFER_SIZE) return UINT16_MAX;
    memcpy(uart2_msg.rx.dma_data, ring, sizeof uart2_msg.rx.dma_data);
    HAL_UARTEx_RxEventCallback(&uart2, size);

    /* Tap the software FIFO before the application parses LF-terminated lines. */
    RING_BUFF_STRUCT *q = &uart2_msg.ringBuffer.circularPtr;
    if (q->cnt_Handle > UART_DMA_BUFFER_SIZE || q->cnt_OverFlow) return UINT16_MAX;
    uint16_t count = 0;
    while (q->cnt_Handle) {
        out[count++] = uart2_msg.rx.circularBuffer[q->index_OUT];
        RingBuff_Ptr_Output(q, UART_DMA_CIRCULAR_SIZE);
    }
    return count;
}
