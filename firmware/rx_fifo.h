/* Interrupt producer, single task consumer. All-or-nothing block admission.
 * Storage is provided by the application and must outlive all calls.
 * The two monotonic 32-bit positions may wrap; capacity is a power of two.
 * Do not reset the queue while either side can run. */
#ifndef UDR_RX_FIFO_H
#define UDR_RX_FIFO_H
#include <stdint.h>
#include <stdatomic.h>
#include <limits.h>
_Static_assert(sizeof(unsigned)==4 && ATOMIC_INT_LOCK_FREE==2, "requires 32-bit lock-free unsigned");
typedef struct {
    uint8_t *data;
    unsigned capacity;
    atomic_uint write_pos, read_pos;
    /* Written by ISR only. Read after stopping producer or in critical section. */
    unsigned dropped, peak;
} udr_fifo;

static inline int udr_fifo_init(udr_fifo *q, uint8_t *data, unsigned cap) {
    if (!q || !data || !cap || (cap & (cap-1)) || cap > UINT_MAX/2) return 0;
    q->capacity=cap; q->data=data;
    atomic_init(&q->write_pos,0);
    atomic_init(&q->read_pos,0);
    q->dropped=0; q->peak=0;
    return 1;
}

/* Takes a valid source block of n bytes. Returns admitted length. */
static inline unsigned udr_fifo_push(udr_fifo *q, const uint8_t *src, unsigned n) {
    unsigned h=atomic_load_explicit(&q->write_pos,memory_order_relaxed);
    unsigned t=atomic_load_explicit(&q->read_pos,memory_order_acquire);
    unsigned used=h-t;
    if (n > q->capacity-used) { q->dropped+=n; return 0; }
    for (unsigned j=0;j<n;j++) q->data[(h+j)&(q->capacity-1)]=src[j];
    if (q->peak<used+n) q->peak=used+n;
    atomic_store_explicit(&q->write_pos,h+n,memory_order_release);
    return n;
}

/* Returns bytes read, up to limit. Caller supplies a distinct writable buffer. */
static inline unsigned udr_fifo_pop(udr_fifo *q, uint8_t *dst, unsigned limit) {
    unsigned t=atomic_load_explicit(&q->read_pos,memory_order_relaxed);
    unsigned h=atomic_load_explicit(&q->write_pos,memory_order_acquire);
    unsigned n=h-t;
    if (n>limit) n=limit;
    for (unsigned j=0;j<n;j++) dst[j]=q->data[(t+j)&(q->capacity-1)];
    atomic_store_explicit(&q->read_pos,t+n,memory_order_release);
    return n;
}
#endif
