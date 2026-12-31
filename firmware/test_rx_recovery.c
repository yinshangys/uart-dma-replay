/* Host tests of serialized DMA, FIFO and task steps. */
#include "rx_recovery.h"
#include <limits.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#define CHECK(expr) do { \
    if (!(expr)) { \
        fprintf(stderr, "Recovery check failed at line %d: %s\n", __LINE__, #expr); \
        exit(EXIT_FAILURE); \
    } \
} while (0)

enum { HT = UDR_WINDOW_HT, TC = UDR_WINDOW_TC };

static void admission(udr_admission a, unsigned event, unsigned n,
                      unsigned depth, unsigned marker)
{
    CHECK(a.event == event && a.accepted == n);
    CHECK(a.depth == depth && a.marker == marker);
}

static void check_order(void)
{
    udr_recovery p;
    udr_frame_decoder d = {0};
    uint16_t fifo[32], words[32];
    uint8_t ring[16];
    CHECK(udr_recovery_init(&p, fifo, 32, 16));
    udr_frame_init(&d);
    CHECK(udr_frame_encode(ring, 8, 1, NULL, 0) == 8);
    admission(udr_recovery_push(&p, ring, HT, 8), 0, 8, 8, 0);
    CHECK(udr_recovery_take(&p, words, 3) == 3);
    for (unsigned i = 0; i < 3; ++i) CHECK(!udr_recovery_feed(&d, words[i]));

    /* Frame 1's last five bytes and all of frame 2 are waiting when
     * a combined flag invalidates a lap. Neither may be flushed. */
    CHECK(udr_frame_encode(ring+8, 8, 2, NULL, 0) == 8);
    admission(udr_recovery_push(&p, ring, TC, 0), 0, 8, 13, 0);
    admission(udr_recovery_push(&p, ring, HT|TC, 16), UDR_GAP_DMA, 0, 13, 0);
    CHECK(udr_frame_encode(ring, 8, 3, NULL, 0) == 8);
    admission(udr_recovery_push(&p, ring, HT, 8), 0, 8, 21, UDR_GAP_DMA);
    CHECK(udr_frame_encode(ring+8, 8, 4, NULL, 0) == 8);
    admission(udr_recovery_push(&p, ring, TC, 16), 0, 8, 29, 0);
    CHECK(udr_recovery_take(&p, words, 32) == 29);
    for (unsigned i = 0; i < 29; ++i) {
        CHECK((words[i] >> 8) == (i == 13 ? UDR_GAP_DMA : 0));
        int result = udr_recovery_feed(&d, words[i]);
        if (i == 4 || i == 12 || i == 28) {
            CHECK(result == 1 && d.seq == (i + 4) / 8 && !d.length);
        } else {
            CHECK(!result);  /* Frame 3 was the first post-gap packet. */
        }
    }
}

/* Dropping a block could join two fragments into a CRC-valid frame.
 * Only the in-band marker distinguishes this from a real packet. */
static void check_splice(void)
{
    udr_recovery p;
    udr_frame_decoder d = {0};
    uint16_t fifo[8], words[8];
    uint8_t ring[16] = {0}, wire[24];
    const uint8_t payload[8] = {1, 2, 0, 3, 0, 4, 5, 6};
    CHECK(udr_recovery_init(&p, fifo, 8, 16));
    udr_frame_init(&d);
    CHECK(udr_frame_encode(wire, 16, 15, payload, sizeof payload) == 16);
    CHECK(udr_frame_encode(wire+16, 8, 16, NULL, 0) == 8);
    memcpy(ring, wire, 8);
    admission(udr_recovery_push(&p, ring, HT, 8), 0, 8, 8, 0);
    admission(udr_recovery_push(&p, ring, TC, 0), UDR_GAP_FIFO, 0, 8, 0);
    CHECK(udr_recovery_take(&p, words, 8) == 8);
    for (unsigned i = 0; i < 8; ++i) CHECK(!udr_recovery_feed(&d, words[i]));
    memcpy(ring, wire+8, 16);
    admission(udr_recovery_push(&p, ring, HT, 8), 0, 8, 8, UDR_GAP_FIFO);
    CHECK(udr_recovery_take(&p, words, 8) == 8);
    for (unsigned i = 0; i < 8; ++i) CHECK(!udr_recovery_feed(&d, words[i]));
    admission(udr_recovery_push(&p, ring, TC, 0), 0, 8, 8, 0);
    CHECK(udr_recovery_take(&p, words, 8) == 8);
    for (unsigned i = 0; i < 8; ++i)
        CHECK(udr_recovery_feed(&d, words[i]) == (i == 7 ? 1 : 0));
    CHECK(d.seq == 16 && !d.length);
}

static void check_pressure(void)
{
    udr_recovery p;
    uint16_t fifo[8], words[8];
    uint8_t ring[16];
    for (unsigned i = 0; i < 16; ++i) ring[i] = (uint8_t)(0x80+i);
    CHECK(udr_recovery_init(&p, fifo, 8, 16));
    admission(udr_recovery_push(&p, ring, HT, 8), 0, 8, 8, 0);
    admission(udr_recovery_push(&p, ring, TC, 16), UDR_GAP_FIFO, 0, 8, 0);
    CHECK(udr_recovery_take(&p, words, 7) == 7);
    for (unsigned i = 0; i < 7; ++i) CHECK(words[i] == ring[i]);
    /* Seven free slots cannot hold an eight-byte block. */
    admission(udr_recovery_push(&p, ring, HT, 8), UDR_GAP_FIFO, 0, 1, 0);
    CHECK(p.pending == UDR_GAP_FIFO);
    admission(udr_recovery_push(&p, ring, HT|TC, 6), UDR_GAP_DMA, 0, 1, 0);
    admission(udr_recovery_push(&p, ring, HT|TC, 5), UDR_GAP_DMA, 0, 1, 0);
    unsigned both = UDR_GAP_DMA | UDR_GAP_FIFO;
    CHECK(p.pending == both);
    /* Rebased at 11. TC crosses the physical ring and the FIFO boundary. */
    admission(udr_recovery_push(&p, ring, TC, 14), 0, 7, 8, both);
    CHECK(!p.pending && p.cursor == 2);
    CHECK(udr_recovery_take(&p, words, 0) == 0);
    CHECK(udr_recovery_take(&p, words, 8) == 8);
    CHECK(words[0] == ring[7]);
    CHECK(words[1] == ((both << 8) | ring[11]));
    for (unsigned i = 2; i < 8; ++i) CHECK(words[i] == ring[(10+i)%16]);
    admission(udr_recovery_push(&p, ring, HT, 8), 0, 6, 6, 0);
    /* A gap with no subsequent data must not appear as a synthetic byte. */
    admission(udr_recovery_push(&p, ring, HT|TC, 8), UDR_GAP_DMA, 0, 6, 0);
    admission(udr_recovery_push(&p, ring, UDR_END, 8), 0, 0, 6, 0);
    CHECK(p.pending == UDR_GAP_DMA);
    CHECK(udr_recovery_take(&p, words, 8) == 6);
    for (unsigned i = 0; i < 6; ++i) CHECK(words[i] == ring[i+2]);
    CHECK(udr_recovery_take(&p, words, 8) == 0);
}

static void check_wrap(void)
{
    udr_recovery p;
    uint16_t fifo[16], words[16];
    uint8_t ring[10] = {10, 11, 12, 13, 14, 15, 16, 17, 18, 19};
    CHECK(!udr_recovery_init(NULL, fifo, 16, 10));
    CHECK(!udr_recovery_init(&p, NULL, 16, 10));
    CHECK(!udr_recovery_init(&p, fifo, 0, 10));
    CHECK(!udr_recovery_init(&p, fifo, 15, 10));
    CHECK(!udr_recovery_init(&p, fifo, 131072, 10));
    CHECK(!udr_recovery_init(&p, fifo, 16, 9));
    CHECK(!udr_recovery_init(&p, fifo, 16, 65536));
    CHECK(udr_recovery_init(&p, fifo, 16, 10));
    /* Quiescent queue. Both positions wrap independently. */
    atomic_store(&p.produced, UINT_MAX-5);
    atomic_store(&p.consumed, UINT_MAX-5);
    admission(udr_recovery_push(&p, ring, HT, 3), 0, 7, 7, 0);
    CHECK(atomic_load(&p.produced) == 1);
    admission(udr_recovery_push(&p, ring, TC, 8), 0, 5, 12, 0);
    admission(udr_recovery_push(&p, ring, UDR_END, 6), 0, 2, 14, 0);
    CHECK(udr_recovery_take(&p, words, 5) == 5);
    CHECK(atomic_load(&p.consumed) == UINT_MAX);
    CHECK(udr_recovery_take(&p, words+5, 11) == 9);
    CHECK(atomic_load(&p.consumed) == 8 && atomic_load(&p.produced) == 8);
    for (unsigned i = 0; i < 14; ++i) CHECK(words[i] == ring[i%10]);
}

/* Each input line advances the DMA, samples its flags, then runs the
 * consumer once. Print the admission and every returned FIFO word. */
static void replay(void)
{
    udr_recovery p;
    uint16_t fifo[32], words[32];
    uint8_t ring[30] = {0};
    unsigned progress = 0, delta, flags, limit;
    int status;
    CHECK(udr_recovery_init(&p, fifo, 32, 30));
    while ((status = scanf("%u%u%u", &delta, &flags, &limit)) == 3) {
        CHECK(delta <= 90 && limit <= 32);
        for (unsigned i = 0; i < delta; ++i) {
            ring[progress % 30] = (uint8_t)progress;
            ++progress;
        }
        udr_admission a = udr_recovery_push(&p, ring, flags, 30-progress%30);
        printf("%u %u %u %u", a.event, a.accepted, a.depth, a.marker);
        unsigned count = udr_recovery_take(&p, words, limit);
        for (unsigned i = 0; i < count; ++i) printf(" %u", (unsigned)words[i]);
        putchar('\n');
    }
    CHECK(status == EOF && !ferror(stdin));
}

int main(int argc, char **argv)
{
    if (argc == 1) {
        check_order();
        check_splice();
        check_pressure();
        check_wrap();
        puts("Recovery checks passed");
    } else {
        CHECK(argc == 2 && strcmp(argv[1], "--replay") == 0);
        replay();
    }
    return EXIT_SUCCESS;
}
