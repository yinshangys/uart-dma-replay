/* Circular DMA -> tagged SPSC FIFO -> framed task.
 * The producer owns cursor/window/pending and copies data in IRQ order.
 * A discontinuity travels WITH the next admitted byte. No async reset of a
 * live FIFO, and no gap flag that could overtake unread data.
 * Use normalized HT=1, TC=2, terminal IDLE=4. Process UART/DMA errors separately.
 */
#ifndef UDR_RECOVERY_H
#define UDR_RECOVERY_H
#include <stdatomic.h>
#include <stdint.h>
#include "rx_window.h"
#include "rx_frame.h"

_Static_assert(sizeof(unsigned)==4 && ATOMIC_INT_LOCK_FREE==2, "need 32-bit lock-free counters");
enum { UDR_GAP_DMA=1, UDR_GAP_FIFO=2, UDR_END=4 };
typedef struct {
    uint16_t *store;                   /* low byte data, high byte gap reasons */
    unsigned capacity;
    atomic_uint produced, consumed;
    unsigned cursor, pending;
    udr_window window;
} udr_recovery;
typedef struct {
    unsigned event, accepted, depth, marker;
} udr_admission;

/* Both sides must be quiescent. Storage must hold capacity uint16_t words. */
static inline int udr_recovery_init(udr_recovery *p,uint16_t *storage,unsigned capacity,unsigned n) {
    if (!p || !storage || !capacity || capacity>65536 || (capacity&(capacity-1)) ||
        n>65534 || !udr_window_reset(&p->window,n)) return 0;
    p->store=storage; p->capacity=capacity; p->cursor=0; p->pending=0;
    atomic_init(&p->produced,0);
    atomic_init(&p->consumed,0);
    return 1;
}

/* Sample once. Reject an ambiguous block and rebase at the live cursor.
 * The next HT/TC must agree with the newly observed half. Another late
 * flag may cause another conservative discard. Nothing is reconstructed.
 * Invalid counters need device-level recovery; don't feed them here. */
static inline udr_admission udr_recovery_push(udr_recovery *p,const volatile uint8_t *ring,
                                               unsigned flags,unsigned ndtr) {
    unsigned head=atomic_load_explicit(&p->produced,memory_order_relaxed);
    unsigned tail=atomic_load_explicit(&p->consumed,memory_order_acquire);
    udr_admission a={0,0,head-tail,0};
    unsigned n=p->window.ring, at=ndtr ? n-ndtr : 0, start=p->cursor;
    unsigned length=at>=start ? at-start : n-start+at;
    p->cursor=at;
    if (flags!=UDR_END && !udr_window_check(&p->window,flags,ndtr)) {
        p->window.expected=at<n/2 ? UDR_WINDOW_HT : UDR_WINDOW_TC;
        p->pending |= UDR_GAP_DMA;
        a.event=UDR_GAP_DMA;
    } else if (length > p->capacity-a.depth) {
        p->pending |= UDR_GAP_FIFO;
        a.event=UDR_GAP_FIFO;
    } else if (length) {
        unsigned mask=p->capacity-1;
        a.marker=p->pending;
        for (unsigned i=0;i<length;i++) {
            uint16_t word=ring[start++];
            if (start==n) start=0;
            if (!i) word|=(uint16_t)(a.marker<<8);
            p->store[(head+i)&mask]=word;
        }
        p->pending=0;
        a.depth+=length; a.accepted=length;
        atomic_store_explicit(&p->produced,head+length,memory_order_release);
    }
    return a;
}

/* Snapshot first, release only after the copy. A terminal pending gap
 * without further data must be discarded when the session ends. */
static inline unsigned udr_recovery_take(udr_recovery *p,uint16_t *out,unsigned limit) {
    unsigned t=atomic_load_explicit(&p->consumed,memory_order_relaxed);
    unsigned n=atomic_load_explicit(&p->produced,memory_order_acquire)-t;
    if (n>limit) n=limit;
    for (unsigned i=0;i<n;i++) out[i]=p->store[(t+i)&(p->capacity-1)];
    atomic_store_explicit(&p->consumed,t+n,memory_order_release);
    return n;
}

static inline int udr_recovery_feed(udr_frame_decoder *d, uint16_t word) {
    if (word>>8) udr_frame_gap(d);
    return udr_frame_feed(d,(uint8_t)word);
}
#endif
