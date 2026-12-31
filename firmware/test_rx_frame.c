/* Host checks for the bounded COBS / CRC-16 codec. */
#include "rx_frame.h"
#include <limits.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#define CHECK(expr) do { \
    if (!(expr)) { \
        fprintf(stderr, "Frame check failed at line %d: %s\n", __LINE__, #expr); \
        exit(EXIT_FAILURE); \
    } \
} while (0)

/* A5 34 12 05 00 FF 00 11 00 -> CRC 5139 (wire order 39 51). */
static const uint8_t good[] = {
    5, 0xa5, 0x34, 0x12, 5, 2, 0xff, 2, 0x11, 3, 0x39, 0x51, 0
};
static const uint8_t data[] = {0, 0xff, 0, 0x11, 0};

static void accept(udr_frame_decoder *d, const uint8_t *wire, unsigned n,
                   uint16_t seq, const uint8_t *payload, unsigned length)
{
    for (unsigned i = 0; i < n; ++i)
        CHECK(udr_frame_feed(d, wire[i]) == (i+1 == n ? 1 : 0));
    CHECK(d->seq == seq && d->length == length);
    if (length) CHECK(memcmp(d->payload, payload, length) == 0);
}

static void reject_then_recover(udr_frame_decoder *d, const uint8_t *bad, unsigned n)
{
    unsigned errors = 0;
    for (unsigned i = 0; i < n; ++i) {
        int result = udr_frame_feed(d, bad[i]);
        CHECK(result == -1 || result == 0);
        if (result == -1) ++errors;
    }
    CHECK(errors == 1);
    accept(d, good, sizeof good, 0x1234, data, sizeof data);
}

static void check_errors(void)
{
    udr_frame_decoder d = {0};
    uint8_t bad[1024];
    udr_frame_init(&d);
    CHECK(!udr_frame_feed(&d, 0));
    CHECK(!udr_frame_feed(&d, 0));
    /* Flip each bit without introducing a new delimiter. */
    for (unsigned j = 0; j < sizeof good - 1; ++j) {
        for (unsigned bit = 1; bit < 256; bit <<= 1) {
            memcpy(bad, good, sizeof good);
            bad[j] ^= (uint8_t)bit;
            if (bad[j]) reject_then_recover(&d, bad, sizeof good);
        }
    }
    /* Wrong magic with a correct CRC, then a correct frame with a COBS
     * run extending one byte past its delimiter. */
    memcpy(bad, good, sizeof good);
    bad[1] = 0xa4;
    bad[10] = 0x1a;
    bad[11] = 0xba;
    reject_then_recover(&d, bad, sizeof good);
    memcpy(bad, good, sizeof good);
    bad[9] = 4;
    reject_then_recover(&d, bad, sizeof good);
    for (unsigned cut = 1; cut < sizeof good - 1; ++cut) {
        memcpy(bad, good, cut);
        bad[cut] = 0;
        reject_then_recover(&d, bad, cut+1);
    }
    /* No delimiter between two otherwise valid packets. */
    memcpy(bad, good, sizeof good - 1);
    memcpy(bad + sizeof good - 1, good, sizeof good);
    reject_then_recover(&d, bad, 2 * sizeof good - 1);
    uint8_t full[48] = {0};
    CHECK(udr_frame_encode(bad, sizeof bad, 7, full, sizeof full) == 56);
    memset(bad + 55, 1, sizeof bad - 56);
    bad[sizeof bad - 1] = 0;
    reject_then_recover(&d, bad, sizeof bad);
    bad[0] = 255;
    reject_then_recover(&d, bad, sizeof bad);
    /* Every possible gap position, including just before the delimiter.
     * Even a valid suffix must be ignored until the next zero. */
    for (unsigned cut = 0; cut < sizeof good; ++cut) {
        for (unsigned i = 0; i < cut; ++i) CHECK(!udr_frame_feed(&d, good[i]));
        udr_frame_gap(&d);
        for (unsigned i = cut; i < sizeof good; ++i) CHECK(!udr_frame_feed(&d, good[i]));
        accept(&d, good, sizeof good, 0x1234, data, sizeof data);
    }
}

static void check_encode(void)
{
    uint8_t out[58] = {0};
    uint8_t payload[49] = {0};
    CHECK(!udr_frame_encode(NULL, 56, 0, NULL, 0));
    CHECK(!udr_frame_encode(out, 56, 0, NULL, 1));
    CHECK(!udr_frame_encode(out, 58, 0, payload, 49));
    CHECK(!udr_frame_encode(out, UINT_MAX, 0, payload, UINT_MAX));
    for (unsigned n = 0; n <= 48; ++n)
        CHECK(!udr_frame_encode(out, n+7, 0, payload, n));
    for (unsigned i = 0; i < sizeof out; ++i) CHECK(out[i] == 0);
    CHECK(udr_frame_encode(out, sizeof out, 0x1234, data, sizeof data) == sizeof good);
    CHECK(memcmp(out, good, sizeof good) == 0);
    /* Both CRC bytes are zero, so the last COBS block is empty. */
    const uint8_t empty[] = {4, 0xa5, 4, 0xbf, 1, 1, 1, 0};
    CHECK(udr_frame_encode(out, 8, 0xbf04, NULL, 0) == 8);
    CHECK(memcmp(out, empty, 8) == 0);
    udr_frame_decoder d = {0};
    udr_frame_init(&d);
    accept(&d, empty, 8, 0xbf04, NULL, 0);
}

int main(int argc, char **argv)
{
    int vectors = argc == 2 && strcmp(argv[1], "--vectors") == 0;
    CHECK(argc == 1 || vectors);
    check_encode();
    check_errors();
    udr_frame_decoder d = {0};
    udr_frame_init(&d);
    for (unsigned seq = 0; seq < 65536u; ++seq) {
        unsigned n = seq % 49;
        uint8_t payload[48], out[58];
        for (unsigned i = 0; i < n; ++i)
            payload[i] = (uint8_t)(seq + i*73u);
        memset(out, 0x77, sizeof out);
        unsigned size = udr_frame_encode(out+1, n+8, (uint16_t)seq, payload, n);
        CHECK(size == n+8 && out[0] == 0x77 && out[size+1] == 0x77);
        CHECK(!out[size] && !memchr(out+1, 0, size-1));
        accept(&d, out+1, size, (uint16_t)seq, payload, n);
        if (vectors && (seq < 256 || seq >= 65280)) {
            for (unsigned i = 1; i <= size; ++i) printf("%02x", (unsigned)out[i]);
            putchar('\n');
        }
    }
    if (!vectors) puts("Frame checks passed: 65536 sequences, lengths 0..48");
    return 0;
}
