#include "rx.h"

/* Deliberate negative control. Treating each cursor as a new payload length
 * duplicates the first half at HT followed by IDLE at the same position. */
static uint16_t n;

void rx_reset(uint16_t capacity) { n = capacity; }

uint16_t rx_event(uint8_t cause, uint16_t size,
                  const uint8_t *ring, uint8_t *out)
{
    (void)cause;
    if (size > n) return 0;
    for (uint16_t i = 0; i < size; ++i) out[i] = ring[i];
    return size;
}
