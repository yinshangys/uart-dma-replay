/* Run one preemption, always between full C expressions. The head is fixed.
 * A completed DMA stream may start one contiguous segment without draining
 * another byte. No host thread races, interrupts or real registers are used. */
#include <stdbool.h>
#include <stdint.h>
#include "rx.h"

typedef struct {
    uint32_t txBufferSize;
    volatile uint32_t txBufferHead, txBufferTail;
} serialPort_t;
typedef struct {
    uint32_t count, from;
    bool running;
} resource_t;
typedef int USART_TypeDef;
typedef struct {
    serialPort_t port;
    resource_t *txDMAResource;
    USART_TypeDef *USARTx;
    bool txDMAEmpty;
} uartPort_t;

#define USE_DMA
#define ATOMIC_BLOCK(priority) if (1)
#define uartCanTx(s) (true)
#define IS_DMA_ENABLED(res) ((res)->running)
#define LL_USART_ClearFlag_TC(u) ((void)(u))
#define LL_USART_EnableDMAReq_TX(u) ((void)(u))
/* Skip the peripheral address cast. Only observe the chosen ring offset. */
#define xLL_EX_DMA_SetMemoryAddress(res, address) ((res)->from = fromwhere)
#define xLL_EX_DMA_SetDataLength(res, n) ((res)->count = (n))
#define xLL_EX_DMA_EnableResource(res) ((res)->running = true)

#include "start.inc"

enum { QUIET, BEFORE, SPLIT, COUNTER, LATE };
static uartPort_t *current;
static uint32_t cut, reads;

static void inject(uint32_t point) {
    if (point == cut) {
        cut = QUIET;
        uartTryStartTxDMA(current);
    }
}

static uint32_t dmaGetDataLength(const resource_t *res) {
    ++reads;
    inject(COUNTER);
    uint32_t count = res->count;
    inject(LATE);
    return count;
}

#include "free.inc"

API void sample_tx(uint32_t capacity, uint32_t head, uint32_t tail, uint32_t when, uint32_t *out) {
    resource_t dma = {.from = capacity};
    uartPort_t uart = {.port = {capacity, head, tail}, .txDMAResource = &dma};
    current = &uart;
    cut = when;
    reads = 0;
    inject(BEFORE);
    out[0] = uartTotalTxBytesFree(&uart.port);
    out[1] = uart.port.txBufferTail;
    out[2] = dma.count;
    out[3] = reads;
    out[4] = dma.from;
    out[5] = cut;  /* A nonzero value means an instrumentation point was missed. */
    current = 0;
}
