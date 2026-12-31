#include "cursor.h"

uint16_t udr_deliver(uint16_t *cursor, uint16_t n, uint16_t sample,
                     uint8_t use_ndtr, const volatile uint8_t *ring, uint8_t *out)
{
    if (!cursor || !ring || !out || !n || n == UINT16_MAX ||
        use_ndtr > 1 || sample > n || (!use_ndtr && !sample)) {
        return UINT16_MAX;
    }

    uint16_t start = *cursor;
    if (start > n || (use_ndtr && start == n)) return UINT16_MAX;

    /* Avoid a division in the ISR. NDTR may be sampled at either side of reload. */
    uint16_t end = sample;
    if (use_ndtr) end = sample ? (uint16_t)(n - sample) : 0;

    uint16_t copied = 0;
    if (end < start) {
        while (start < n) out[copied++] = ring[start++];
        start = 0;
    }
    while (start < end) out[copied++] = ring[start++];
    *cursor = end;
    return copied;
}
