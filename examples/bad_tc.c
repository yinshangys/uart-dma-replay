#include "rx.h"

/* Negative control: a late TC silently discards the start of the next lap. */
static uint16_t n, last;

void rx_reset(uint16_t capacity)
{
    n = capacity;
    last = 0;
}

uint16_t rx_event(uint8_t cause, uint16_t size,
                  const uint8_t *ring, uint8_t *out)
{
    if (!n || size > n) return 0;
    const uint16_t cursor = size == n ? 0 : size;
    /* BUG: copy only to the boundary on TC, then mark all bytes up to
     * the sampled cursor as consumed. DMA may have already wrapped. */
    const uint16_t stop = cause == RX_TC ? 0 : cursor;
    uint16_t count = 0;
    while (last != stop) {
        out[count++] = ring[last++];
        if (last == n) last = 0;
    }
    last = cursor;
    return count;
}
