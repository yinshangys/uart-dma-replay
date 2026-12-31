#include "rx.h"

/* Single-stream reference adapter. This requires observation before a whole
 * unseen lap. Equal cursors alone cannot disambiguate an overwritten buffer. */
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
    if (size > n || !n) return 0;
    uint16_t stop = (size == n) ? 0 : size;
    uint16_t count = 0;
    while (last != stop) {
        out[count++] = ring[last++];
        if (last == n) last = 0;
    }
    return count;
}
