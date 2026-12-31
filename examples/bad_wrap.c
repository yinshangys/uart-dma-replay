#include "rx.h"

/* Negative control: one byte disappears at each wrap. */
static uint16_t n, last;

void rx_reset(uint16_t capacity)
{
    n = capacity;
    last = 0;
}

uint16_t rx_event(uint8_t cause, uint16_t size,
                  const uint8_t *ring, uint8_t *out)
{
    (void)cause;
    if (!n || size > n) return 0;
    const uint16_t stop = size == n ? 0 : size;
    uint16_t count = 0;
    if (stop < last) {
        /* BUG: n - 1 is the last valid index, not the exclusive end. */
        while (last < n - 1) out[count++] = ring[last++];
        last = 0;
    }
    while (last < stop) out[count++] = ring[last++];
    return count;
}
