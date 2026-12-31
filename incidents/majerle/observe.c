/* Observe process calls at the application boundary, including empty ones.
 * The normal MaJerle test port still handles DMA snapshots and USART TX. */
#include <stddef.h>
static void observe(const void *data, size_t len);
#include "ports/majerle/shim.c"

static uint16_t pairs[4];
static unsigned count;

static void observe(const void *data, size_t len)
{
    if (destination) { /* Exclude the synthetic empty snapshot used by rx_reset. */
        if (count < 2) {
            pairs[2 * count] = (uint16_t)((const uint8_t *)data - usart_rx_dma_buffer);
            pairs[2 * count + 1] = (uint16_t)len;
        }
        ++count;
    }
    usart_process_data(data, len);
}

API uint16_t take_calls(uint16_t *out)
{
    unsigned n = count;
    count = 0;
    if (n > 2) {
        return UINT16_MAX;
    }
    memcpy(out, pairs, n * 2 * sizeof(*pairs));
    return (uint16_t)n;
}
