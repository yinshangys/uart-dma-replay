/* Standalone C11 boundary tests. --replay reads one event count followed by
 * (raw flags, NDTR) pairs per trial, and emits one decision per DMA IRQ. */
#include "rx_window.h"
#include <limits.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#define CHECK(condition) do { \
    if (!(condition)) { \
        fprintf(stderr, "Window check failed at line %d: %s\n", __LINE__, #condition); \
        exit(EXIT_FAILURE); \
    } \
} while (0)

static void boundaries(void)
{
    udr_window w = {0};
    CHECK(!udr_window_reset(NULL, 128));
    CHECK(!udr_window_check(NULL, UDR_WINDOW_HT, 64));
    CHECK(!udr_window_check(&w, UDR_WINDOW_HT, 64));
    CHECK(!udr_window_reset(&w, 0));
    CHECK(!udr_window_reset(&w, 1));
    CHECK(udr_window_reset(&w, 128));
    CHECK(!udr_window_reset(&w, 127));
    CHECK(!udr_window_check(&w, UDR_WINDOW_HT, 64));
    CHECK(udr_window_reset(&w, 128));
    CHECK(udr_window_check(&w, UDR_WINDOW_HT, 1));   /* 63 slots late */
    CHECK(udr_window_check(&w, UDR_WINDOW_TC, 0));
    CHECK(!udr_window_check(&w, UDR_WINDOW_HT, 128)); /* reloaded after HT */
    CHECK(!udr_window_check(&w, UDR_WINDOW_TC, 128));
    CHECK(!udr_window_check(&w, UDR_WINDOW_HT, 64));
    CHECK(udr_window_reset(&w, 128));
    CHECK(!udr_window_check(&w, UDR_WINDOW_HT | UDR_WINDOW_TC, 128));
    CHECK(!udr_window_check(&w, UDR_WINDOW_HT, 64));
    CHECK(udr_window_reset(&w, 65534));
    CHECK(udr_window_check(&w, UDR_WINDOW_HT, 32767));
    CHECK(udr_window_check(&w, UDR_WINDOW_TC, 65534));
    CHECK(udr_window_check(&w, UDR_WINDOW_HT, 1));
    CHECK(!udr_window_check(&w, UDR_WINDOW_TC, UINT_MAX));
}

static void sweep(void)
{
    unsigned long cases = 0;
    for (unsigned n = 2; n <= 512; n += 2) {
        for (unsigned edge = 1; edge <= 2; ++edge) {
            for (unsigned f = 0; f <= 7; ++f) {
                for (unsigned rem = 0; rem <= n+1; ++rem) {
                    udr_window w;
                    CHECK(udr_window_reset(&w, n));
                    if (edge == 2) CHECK(udr_window_check(&w, 1, n/2));
                    /* Independent reference in terms of progress past the
                       expected boundary, including non-power-of-two rings. */
                    unsigned late = (3*n - rem - edge*(n/2)) % n;
                    int valid = f == edge && rem <= n && late < n/2;
                    CHECK(udr_window_check(&w, f, rem) == valid);
                    CHECK(udr_window_check(&w, 3-edge, edge == 1 ? n : n/2) == valid);
                    CHECK(udr_window_check(&w, edge, edge == 1 ? n/2 : n) == valid);
                    ++cases;
                }
            }
        }
    }
    printf("DMA service window: %lu cases passed, even rings 2..512\n", cases);
}

static void replay(void)
{
    unsigned count;
    int status;
    while ((status = scanf("%u", &count)) == 1) {
        udr_window w;
        CHECK(count > 0 && count <= 16);
        CHECK(udr_window_reset(&w, 128));
        for (unsigned i = 0; i < count; ++i) {
            unsigned flags, ndtr;
            CHECK(scanf("%u%u", &flags, &ndtr) == 2);
            putchar(udr_window_check(&w, flags, ndtr) ? '1' : '0');
        }
        putchar('\n');
    }
    CHECK(status == EOF && !ferror(stdin));
}

int main(int argc, char **argv)
{
    if (argc == 1) {
        boundaries();
        sweep();
    } else {
        CHECK(argc == 2 && strcmp(argv[1], "--replay") == 0);
        replay();
    }
    return EXIT_SUCCESS;
}
