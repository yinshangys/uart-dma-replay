/* Deterministic host check of sequential SPSC interleavings. The reference
 * stores pending bytes in a linear array, with 64-bit absolute positions.
 * This checks FIFO semantics, not concurrent hardware memory ordering. */
#include "rx_fifo.h"
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

enum { MAX_CAP = 1024, STEPS = 10000, GUARD = 0xa5 };
static unsigned seed = 0x407acafeu;
static unsigned operations;
#define CHECK(condition) do { \
    if (!(condition)) { \
        fprintf(stderr, "FIFO check failed on line %d after %u operations: %s\n", \
                __LINE__, operations, #condition); \
        exit(EXIT_FAILURE); \
    } \
} while (0)

static unsigned random_word(void)
{
    seed ^= seed << 13;
    seed ^= seed >> 17;
    seed ^= seed << 5;
    return seed;
}

typedef struct {
    udr_fifo q;
    uint8_t storage[MAX_CAP + 2];
    uint8_t pending[MAX_CAP];
    uint64_t written, read;
    unsigned cap, used, dropped, peak;
} fixture;

static void verify(const fixture *f)
{
    CHECK(f->q.data == f->storage + 1 && f->q.capacity == f->cap);
    CHECK(f->storage[0] == GUARD && f->storage[f->cap+1] == GUARD);
    CHECK(f->written - f->read == f->used && f->used <= f->cap);
    CHECK(atomic_load(&f->q.write_pos) == (unsigned)f->written);
    CHECK(atomic_load(&f->q.read_pos) == (unsigned)f->read);
    CHECK(f->q.peak == f->peak && f->q.dropped == f->dropped);
}

static void start(fixture *f, unsigned cap, unsigned position)
{
    memset(f->storage, GUARD, sizeof f->storage);
    f->cap = cap;
    f->used = f->dropped = f->peak = 0;
    f->written = f->read = 0;
    CHECK(udr_fifo_init(&f->q, f->storage+1, cap));
    verify(f);
    /* Both participants are stopped. Move an empty queue close to wrap. */
    f->written = f->read = position;
    atomic_store(&f->q.write_pos, position);
    atomic_store(&f->q.read_pos, position);
    verify(f);
}

static void push(fixture *f, unsigned n)
{
    uint8_t src[MAX_CAP+1], old[MAX_CAP+2];
    CHECK(n <= sizeof src);
    for (unsigned i = 0; i < n; ++i) src[i] = (uint8_t)random_word();
    memcpy(old, f->storage, sizeof old);
    ++operations;
    unsigned got = udr_fifo_push(&f->q, src, n);
    if (f->used+n > f->cap) {
        CHECK(got == 0 && memcmp(old, f->storage, sizeof old) == 0);
        f->dropped += n;
    } else {
        CHECK(got == n);
        memcpy(f->pending+f->used, src, n);
        f->written += n;
        f->used += n;
        if (f->used > f->peak) f->peak = f->used;
    }
    verify(f);
}

static void pop(fixture *f, unsigned limit)
{
    uint8_t out[MAX_CAP+3];
    unsigned n = limit < f->used ? limit : f->used;
    CHECK(limit <= MAX_CAP+1u);
    memset(out, GUARD, sizeof out);
    ++operations;
    CHECK(udr_fifo_pop(&f->q, out+1, limit) == n);
    CHECK(memcmp(out+1, f->pending, n) == 0);
    CHECK(out[0] == GUARD);
    for (unsigned i = n+1; i < sizeof out; ++i) CHECK(out[i] == GUARD);
    f->used -= n;
    f->read += n;
    memmove(f->pending, f->pending+n, f->used);
    verify(f);
}

int main(void)
{
    fixture f;
    CHECK(!udr_fifo_init(NULL, f.storage, 8));
    CHECK(!udr_fifo_init(&f.q, NULL, 8));
    CHECK(!udr_fifo_init(&f.q, f.storage, 0));
    CHECK(!udr_fifo_init(&f.q, f.storage, 3));
    CHECK(!udr_fifo_init(&f.q, f.storage, UINT_MAX/2u+1u));

    start(&f, 8, UINT_MAX-3u);
    pop(&f, 8);
    push(&f, 9);                 /* input longer than entire queue */
    push(&f, 6);                 /* writer crosses UINT_MAX */
    CHECK(atomic_load(&f.q.write_pos) == 2u);
    push(&f, 3);                 /* two free slots: reject all three */
    push(&f, 2);
    push(&f, 1);                 /* full */
    push(&f, 0);
    pop(&f, 0);
    CHECK(f.q.dropped == 13 && f.q.peak == 8);
    pop(&f, 3);
    push(&f, 3);
    pop(&f, 9);                  /* reader crosses UINT_MAX */
    CHECK(atomic_load(&f.q.read_pos) == 7u);

    for (unsigned cap = 1; cap <= MAX_CAP; cap *= 2) {
        start(&f, cap, UINT_MAX-cap/2);
        push(&f, cap);
        pop(&f, cap);
        for (unsigned j = 0; j < STEPS; ++j) {
            unsigned size = random_word() % (cap+2u);
            if (random_word() & 1u) push(&f, size);
            else pop(&f, size);
        }
        pop(&f, cap);
        CHECK(f.used == 0 && f.read > UINT_MAX && f.written > UINT_MAX);
    }
    printf("FIFO: %u operations passed, capacities 1..1024, seed 0x407acafe\n", operations);
    return 0;
}
