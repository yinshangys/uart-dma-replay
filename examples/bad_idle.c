#include "rx.h"

/* Negative control: treats IDLE as if DMA restarted at index zero. */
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
    const uint16_t stop = size == n ? 0 : size;
    uint16_t count = 0;
    while (last != stop) {
        out[count++] = ring[last++];
        if (last == n) last = 0;
    }
    /* BUG: the circular transfer continues across idle gaps. */
    if (cause == RX_IDLE) last = 0;
    return count;
}
