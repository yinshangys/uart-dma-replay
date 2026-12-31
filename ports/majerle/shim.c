#include "rx.h"
#include <stddef.h>
#include <string.h>

/* Only the LL data counter and USART peripheral operations are substituted. */
static uint8_t *destination;
static unsigned delivered;
static uint16_t remaining;
static int configured;

static void transmit(uint8_t byte);
#define LL_DMA_GetDataLength(dev, stream) (remaining)
#define LL_USART_TransmitData8(dev, value) transmit((uint8_t)(value))
#define LL_USART_IsActiveFlag_TXE(dev) (1)
#define LL_USART_IsActiveFlag_TC(dev) (1)

#include "upstream.inc"

_Static_assert(sizeof usart_rx_dma_buffer == 64u, "wrong upstream ring size");

static void transmit(uint8_t byte)
{
    if (destination && delivered < sizeof usart_rx_dma_buffer) {
        destination[delivered] = byte;
    }
    ++delivered;
}

API void rx_set_remaining(uint16_t ndtr)
{
    remaining = ndtr;
}

void rx_reset(uint16_t capacity)
{
    configured = capacity == sizeof usart_rx_dma_buffer;
    destination = NULL;
    delivered = 0;
    memset(usart_rx_dma_buffer, 0, sizeof usart_rx_dma_buffer);
    /* An empty-ring snapshot moves the upstream function-local old_pos to
     * zero from any previous position. Discard its synthetic TX during reset. */
    remaining = sizeof usart_rx_dma_buffer;
    usart_rx_check();
    delivered = 0;
    remaining = UINT16_MAX;
}

uint16_t rx_event(uint8_t cause, uint16_t size, const uint8_t *ring, uint8_t *out)
{
    (void)size; /* LL reads NDTR. HAL's Size is not an input to this example. */
    if (!configured || remaining > sizeof usart_rx_dma_buffer ||
        (cause != RX_HT && cause != RX_TC && cause != RX_IDLE)) {
        return UINT16_MAX;
    }
    memcpy(usart_rx_dma_buffer, ring, sizeof usart_rx_dma_buffer);
    delivered = 0;
    destination = out;
    usart_rx_check();
    destination = NULL;
    remaining = UINT16_MAX;
    return delivered <= sizeof usart_rx_dma_buffer ? (uint16_t)delivered : UINT16_MAX;
}
