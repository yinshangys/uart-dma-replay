/* COBS(A5 | seq LE16 | length | payload | CRC LE16) followed by 00.
 * CRC-16/CCITT-FALSE covers the unstuffed header and payload. */
#ifndef UDR_RX_FRAME_H
#define UDR_RX_FRAME_H
#include <stdint.h>

enum {
    UDR_FRAME_MAX_PAYLOAD = 48,
    UDR_FRAME_MAX_WIRE = UDR_FRAME_MAX_PAYLOAD + 8
};

typedef struct {
    uint16_t seq;
    uint8_t length, payload[UDR_FRAME_MAX_PAYLOAD];
    uint8_t used, next_code;
    uint16_t crc, received;
} udr_frame_decoder;

/* Fold one byte with polynomial 0x1021, MSB first, no table. */
static inline uint16_t udr_frame_crc_byte(uint16_t crc, uint8_t b) {
    unsigned x = (crc >> 8) ^ b;
    x ^= x >> 4;
    return (uint16_t)(((unsigned)crc << 8) ^ (x << 12) ^ (x << 5) ^ x);
}

static inline void udr_frame_init(udr_frame_decoder *d) {
    d->used = 0;
    d->next_code = 0;
}

/* Call at a known byte loss. Discard through the next delimiter, even
 * when the bytes after the gap happen to form a complete valid packet. */
static inline void udr_frame_gap(udr_frame_decoder *d) {
    d->used = UINT8_MAX;
}

/* 1: consume seq, length and payload before feeding another byte.
 * 0: waiting or discarding. -1: one error per rejected packet.
 * The first COBS code produces no byte. Each subsequent code restores
 * a zero. A 254-byte run cannot occur within this protocol's bound. */
static inline int udr_frame_feed(udr_frame_decoder *d, uint8_t b) {
    unsigned pos = d->used;
    if (!b) {
        unsigned next = d->next_code;
        udr_frame_init(d);
        if (!pos || pos == UINT8_MAX) return 0;
        return (pos == next && pos >= 7u && pos == 7u + d->length &&
                d->crc == d->received) ? 1 : -1;
    }
    if (pos == UINT8_MAX) return 0;
    if (pos >= UDR_FRAME_MAX_WIRE - 1u) goto reject;
    if (pos == d->next_code) {
        if (pos + b > UDR_FRAME_MAX_WIRE - 1u) goto reject;
        d->next_code = (uint8_t)(pos + b);
        b = 0;
    }
    d->used = (uint8_t)(pos + 1u);
    if (!pos) return 0;
    if (pos == 1u) {
        if (b != 0xa5u) goto reject;
        d->crc = 0xffffu;
    } else if (pos == 2u) {
        d->seq = b;
    } else if (pos == 3u) {
        d->seq |= (uint16_t)((unsigned)b << 8);
    } else if (pos == 4u) {
        if (b > UDR_FRAME_MAX_PAYLOAD) goto reject;
        d->length = b;
    } else if (pos < 5u + d->length) {
        d->payload[pos - 5u] = b;
    } else if (pos == 5u + d->length) {
        d->received = b;
        return 0;
    } else if (pos == 6u + d->length) {
        d->received |= (uint16_t)((unsigned)b << 8);
        return 0;
    } else {
        goto reject;
    }
    d->crc = udr_frame_crc_byte(d->crc, b);
    return 0;

reject:
    udr_frame_gap(d);
    return -1;
}

/* Length includes the delimiter. A failed call leaves dst untouched. */
static inline unsigned udr_frame_encode(uint8_t *dst, unsigned capacity,
                                        uint16_t seq, const uint8_t *payload,
                                        unsigned length) {
    uint8_t raw[UDR_FRAME_MAX_PAYLOAD + 6];
    uint16_t crc = 0xffffu;
    unsigned code = 0;
    if (!dst || length > UDR_FRAME_MAX_PAYLOAD || capacity < length + 8u ||
        (length && !payload)) return 0;
    raw[0] = 0xa5u;
    raw[1] = (uint8_t)seq;
    raw[2] = (uint8_t)(seq >> 8);
    raw[3] = (uint8_t)length;
    for (unsigned i = 0; i < length; ++i) raw[i + 4u] = payload[i];
    for (unsigned i = 0; i < length + 4u; ++i)
        crc = udr_frame_crc_byte(crc, raw[i]);
    raw[length + 4u] = (uint8_t)crc;
    raw[length + 5u] = (uint8_t)(crc >> 8);
    for (unsigned i = 0; i < length + 6u; ++i) {
        if (raw[i]) {
            dst[i + 1u] = raw[i];
        } else {
            dst[code] = (uint8_t)(i + 1u - code);
            code = i + 1u;
        }
    }
    dst[code] = (uint8_t)(length + 7u - code);
    dst[length + 7u] = 0;
    return length + 8u;
}
#endif
