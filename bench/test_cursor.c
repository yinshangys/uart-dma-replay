/* Host-only checks. Exit with the failing source line or zero for success. */
#include "cursor.h"
#include <stddef.h>
#include <stdio.h>

#define CHECK(expr) do { if (!(expr)) return __LINE__; } while (0)

/* Independent oracle: enumerate elapsed bytes, then derive the sample.
 * Exercise all valid transitions for rings 1..64, including odd sizes. */
static int transitions(void)
{
    uint8_t ring[64], out[65];
    unsigned long cases = 0;
    for (unsigned i = 0; i < 64; ++i) ring[i] = (uint8_t)(1 + i);
    for (unsigned n = 1; n <= 64; ++n) {
        for (unsigned ndtr = 0; ndtr <= 1; ++ndtr) {
            for (unsigned old = 0; old <= n - ndtr; ++old) {
                /* At startup Size cannot be zero, but it can represent n. */
                unsigned first = (!ndtr && !old) ? 1u : 0u;
                for (unsigned delta = first; delta < first + n; ++delta) {
                    unsigned slot = (old + delta) % n;
                    unsigned size = slot ? slot : n;
                    unsigned sample = ndtr ? n - slot : size;
                    unsigned variants = (ndtr && !slot) ? 2u : 1u;
                    for (unsigned k = 0; k < variants; ++k) {
                        uint16_t pos = (uint16_t)old;
                        out[delta] = 0xFF;
                        CHECK(udr_deliver(&pos, (uint16_t)n, (uint16_t)(k ? 0 : sample),
                                          (uint8_t)ndtr, ring, out) == delta);
                        CHECK(pos == (ndtr ? slot : size));
                        for (unsigned i = 0; i < delta; ++i)
                            CHECK(out[i] == ring[(old + i) % n]);
                        CHECK(out[delta] == 0xFF);
                        ++cases;
                    }
                }
            }
        }
    }
    CHECK(cases == 183040ul);
    printf("Cursor transitions: %lu passed\n", cases);
    return 0;
}

/* HT is pending after byte 11 or 31. Both services see the same DMA bytes. */
static int replay(unsigned previous, unsigned idle_first, uint8_t ndtr)
{
    uint8_t ring[20] = {0}, out[80];
    uint16_t pos = 0;
    unsigned used = 0;
    if (previous) {
        for (unsigned i = 0; i < 20; ++i) ring[i] = (uint8_t)(i + 1);
        CHECK(udr_deliver(&pos, 20, 10, ndtr, ring, out) == 10);
        CHECK(udr_deliver(&pos, 20, ndtr ? 0 : 20, ndtr, ring, out + 10) == 10);
        used = 20;
    }
    for (unsigned i = 0; i < 11; ++i) ring[i] = (uint8_t)(used + i + 1);
    unsigned sent = used + 11;
    for (unsigned i = 0; i < 2; ++i) {
        unsigned idle = idle_first ^ i;
        uint16_t sample = ndtr ? 9 : (idle ? 11 : 10);
        uint16_t count = udr_deliver(&pos, 20, sample, ndtr, ring, out + used);
        unsigned first = (ndtr || idle_first) ? 11u : 10u;
        unsigned second = ndtr ? 0u : (idle_first ? 19u : 1u);
        CHECK(count == (i ? second : first));
        used += count;
    }
    for (unsigned i = 0; i < sent; ++i) CHECK(out[i] == i + 1);
    if (idle_first && !ndtr) {
        CHECK(used == sent + 19);
        for (unsigned i = 0; i < 9; ++i)
            CHECK(out[sent + i] == (previous ? i + 12 : 0));
        for (unsigned i = 0; i < 10; ++i)
            CHECK(out[sent + 9 + i] == out[sent - 11 + i]);
    } else {
        CHECK(used == sent);
    }
    return 0;
}

static int edge_cases(void)
{
    uint8_t ring[4] = {1, 2, 3, 4}, out[4] = {7, 7, 7, 7};
    uint16_t pos = 0;
    CHECK(udr_deliver(NULL, 4, 1, 0, ring, out) == UINT16_MAX);
    CHECK(udr_deliver(&pos, 4, 1, 0, NULL, out) == UINT16_MAX);
    CHECK(udr_deliver(&pos, 4, 1, 0, ring, NULL) == UINT16_MAX);
    CHECK(udr_deliver(&pos, 0, 0, 1, ring, out) == UINT16_MAX);
    CHECK(udr_deliver(&pos, UINT16_MAX, 1, 0, ring, out) == UINT16_MAX);
    CHECK(udr_deliver(&pos, 4, 1, 2, ring, out) == UINT16_MAX);
    CHECK(udr_deliver(&pos, 4, 0, 0, ring, out) == UINT16_MAX);
    CHECK(udr_deliver(&pos, 4, 5, 1, ring, out) == UINT16_MAX);
    CHECK(udr_deliver(&pos, 4, 5, 0, ring, out) == UINT16_MAX);
    CHECK(pos == 0);
    pos = 5;
    CHECK(udr_deliver(&pos, 4, 1, 0, ring, out) == UINT16_MAX && pos == 5);
    pos = 4;
    CHECK(udr_deliver(&pos, 4, 1, 1, ring, out) == UINT16_MAX && pos == 4);
    for (unsigned i = 0; i < 4; ++i) CHECK(out[i] == 7);

    /* An entire unseen lap is indistinguishable from no new bytes. */
    pos = 0;
    CHECK(udr_deliver(&pos, 4, 4, 1, ring, out) == 0);
    for (unsigned i = 0; i < 4; ++i) ring[i] += 4;
    CHECK(udr_deliver(&pos, 4, 0, 1, ring, out) == 0 && pos == 0);
    CHECK(udr_deliver(&pos, 4, 4, 0, ring, out) == 4 && pos == 4);
    CHECK(udr_deliver(&pos, 4, 4, 0, ring, out) == 0 && pos == 4);
    return 0;
}

int main(void)
{
    int rc = transitions();
    if (rc) return rc;
    rc = edge_cases();
    if (rc) return rc;
    for (unsigned lap = 0; lap < 2; ++lap)
        for (unsigned order = 0; order < 2; ++order)
            for (uint8_t mode = 0; mode < 2; ++mode) {
                rc = replay(lap, order, mode);
                if (rc) return rc;
            }
    puts("8 ordered replays and boundary checks passed");
    return 0;
}
