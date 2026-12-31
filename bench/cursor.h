#ifndef UDR_CURSOR_H
#define UDR_CURSOR_H

#include <stdint.h>

/*
 * Use one zero-initialized cursor per receiver, one serialized writer.
 * n = 1..65534. Supply non-overlapping ring and out arrays of n bytes.
 * Keep unread DMA slots valid until their bytes have been copied.
 *
 * use_ndtr = 0: Size in [1,n], cursor in [0,n]. The first Size=n delivers
 * a whole ring. An older boundary arriving late can look like a wrap.
 * use_ndtr = 1: sample NDTR once at service, in [0,n]. Cursor is in [0,n).
 * Both 0 and n mean slot zero. This requires fewer than n new bytes between
 * successive samples, including the interval from startup to the first one.
 *
 * Returns bytes copied, or UINT16_MAX without writes on invalid arguments.
 */
uint16_t udr_deliver(uint16_t *cursor, uint16_t n, uint16_t sample,
                     uint8_t use_ndtr, const volatile uint8_t *ring, uint8_t *out);

#endif
