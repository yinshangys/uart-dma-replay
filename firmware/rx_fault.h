/* Producer-only recovery state. Serialize with every udr_recovery_push().
 * The hardware adapter owns masking, acknowledgement, deadlines and re-arm.
 * Keep the SPSC queue and its reader live throughout an incident. */
#ifndef UDR_RX_FAULT_H
#define UDR_RX_FAULT_H
#include "rx_recovery.h"

enum {
    UDR_FAULT_PE=1, UDR_FAULT_FE=2, UDR_FAULT_NE=4, UDR_FAULT_ORE=8,
    UDR_FAULT_DMA=16, UDR_FAULT_TIMEOUT=32, UDR_FAULT_LINE=64
};
enum { UDR_RX_RUNNING, UDR_RX_BLOCKED, UDR_RX_LATCHED };
enum { UDR_GAP_HW=4 };
typedef struct udr_fault {
    unsigned state, limit, attempts, causes;
    unsigned incidents, retries, restarts, failures, counts[7];
} udr_fault;

/* Initialize while both sides are quiescent. A latched fault requires
 * an explicit, quiescent reset. limit includes the first attempt. */
static inline int udr_fault_init(udr_fault *f, unsigned limit) {
    if (!f || !limit) return 0;
    *f=(udr_fault){.limit=limit};
    return 1;
}

static inline unsigned udr_fault_raise(udr_fault *f, unsigned causes) {
    if (!f || f->state==UDR_RX_LATCHED) return UDR_RX_LATCHED;
    if (!causes || (causes & ~127u) || !f->limit) {
        ++f->failures;
        return f->state=UDR_RX_LATCHED;
    }
    if (f->state==UDR_RX_RUNNING) {
        f->state=UDR_RX_BLOCKED;
        f->attempts=0;
        f->causes=0;
        ++f->incidents;
    }
    /* Coalescing does not extend the retry budget. */
    f->causes|=causes;
    for (unsigned i=0;i<7;i++) f->counts[i]+=(causes>>i)&1u;
    return f->state;
}

/* result: 1 hardware ready at position zero, 0 retry later, -1 fatal.
 * Stop new RX requests until after successful commit. No waits in this API. */
static inline unsigned udr_fault_step(udr_fault *f, udr_recovery *p, int result) {
    if (!f || f->state!=UDR_RX_BLOCKED) return f ? f->state : UDR_RX_LATCHED;
    ++f->attempts;
    if (result==1 && p && udr_window_reset(&p->window,p->window.ring)) {
        p->cursor=0;
        p->pending|=UDR_GAP_HW;
        ++f->restarts;
        return f->state=UDR_RX_RUNNING;
    }
    if (!result && f->attempts<f->limit) {
        ++f->retries;
        return UDR_RX_BLOCKED;
    }
    ++f->failures;
    return f->state=UDR_RX_LATCHED;
}
#endif
