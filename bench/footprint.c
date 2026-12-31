/* Size-only linkage harness. No MCU startup code or device accesses.
 * The external caller supplies live samples, receives the ring address
 * at reset, and supplies 512 raw output bytes and an optional frame sink.
 * Use the same command boundary and dead-section elimination for each core. */
#include <stdint.h>
#include "cursor.h"
#include "rx_fifo.h"
#include "rx_fault.h"
#if CORE < 1 || CORE > 4
#error "Select CORE=1 (cursor), 2 (FIFO), 3 (frames), or 4 (frames and faults)"
#endif

enum { RING=128, CAP=512 };
enum { RESET=0, RECEIVE=1, DRAIN=2, RAISE=3, REARM=4 };
typedef void (*sink_fn)(uint16_t, const uint8_t *, unsigned);
typedef struct {
    unsigned action, flags, ndtr;
    int result;
    uint8_t *ring, *out;
    sink_fn sink;
} Command;

static uint8_t ring[RING] __attribute__((aligned(4)));
#if CORE == 1
static uint16_t cursor;
#elif CORE == 2
static unsigned cursor;
static uint8_t storage[CAP];
static udr_fifo queue;
#else
static uint16_t storage[CAP], snapshot[CAP];
static udr_recovery queue;
static udr_frame_decoder decoder;
#if CORE == 4
static udr_fault fault;
#endif
#endif

unsigned udr_entry(Command *c) {
    if (c->action==RESET) {
        c->ring=ring;
#if CORE == 1
        cursor=0;
        return 1;
#elif CORE == 2
        cursor=0;
        return udr_fifo_init(&queue,storage,CAP);
#else
#if CORE == 4
        if (!udr_fault_init(&fault,3)) return 0;
#endif
        udr_frame_init(&decoder);
        return udr_recovery_init(&queue,storage,CAP,RING);
#endif
    }
#if CORE == 4
    if (c->action==RAISE) return udr_fault_raise(&fault,c->flags);
    if (c->action==REARM) return udr_fault_step(&fault,&queue,c->result);
    if (c->action==RECEIVE && fault.state!=UDR_RX_RUNNING) return 0;
#endif
    if (c->action==RECEIVE && c->ndtr<=RING) {
#if CORE == 1
        return udr_deliver(&cursor,RING,(uint16_t)c->ndtr,1,ring,c->out);
#elif CORE == 2
        unsigned at=(RING-c->ndtr)%RING, accepted=0;
        if (at<cursor) {
            accepted=udr_fifo_push(&queue,ring+cursor,RING-cursor);
            cursor=0;
        }
        if (at!=cursor) accepted+=udr_fifo_push(&queue,ring+cursor,at-cursor);
        cursor=at;
        return accepted;
#else
        udr_admission a=udr_recovery_push(&queue,ring,c->flags,c->ndtr);
        return a.accepted;
#endif
    }
#if CORE >= 2
    if (c->action==DRAIN) {
#if CORE == 2
        return udr_fifo_pop(&queue,c->out,CAP);
#else
        unsigned n=udr_recovery_take(&queue,snapshot,CAP);
        for (unsigned i=0;i<n;i++) {
            c->out[i]=(uint8_t)snapshot[i];
            if (udr_recovery_feed(&decoder,snapshot[i])==1)
                c->sink(decoder.seq,decoder.payload,decoder.length);
        }
        return n;
#endif
    }
#endif
    return 0;
}
