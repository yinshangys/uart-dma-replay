/* UDR2 is an instrumented diagnostic run, never used by the UDR1 receiver.
 * Mask only RX DMA at the NVIC. TX, RX, SysTick and FreeRTOS keep running.
 * Suppress the normal stop-on-ambiguity only in this controlled experiment:
 * retain actual NDTR-only output to show when the cursor loses a full lap.
 */
_Static_assert(UDR_GATE_PHASE >= 0 && UDR_GATE_PHASE <= 2, "phase index");
#ifdef UDR_MONITOR
#include "rx_window.h"
static udr_window monitor;
#endif
static const uint16_t quarters[18] = {
    0, 4, 64, 128, 192, 240, 244, 248, 249, 250, 251, 252, 253, 254, 255, 256, 260, 320
};
static void hold_first_irq(void) {
    volatile Gate *g=&current->gate;
    unsigned q=quarters[rep.done];
    g->quarters=q;
    while (!(D(0)&B(20))) {
        if (CYC-m->start>72u*FRAME) stop(TIMEOUT);
    }
    uint32_t origin=CYC;
    g->edge=origin;
    while (CYC-origin < (q*FRAME)/4u) { }
    g->rem=RXLEFT;
    g->left=TXLEFT;
    g->status=D(0)&RXFLAGS;
    g->pending=R(0xe000e204)&IRQMASK;
    g->release=CYC;
    R(0xe000e104)=B(26);
    fence();
}
static unsigned joined(void) {
    return m->count && current->irq[0].flags==(HT|TC);
}

static unsigned diagnostic_position(unsigned k,unsigned flags,unsigned rem) {
    /* The only artificial delay is on the first interrupt. The first two
       hardware boundaries can merge, or TC can pend between HT and NDTR. */
    if (rem>N) stop(IRQ);
    if (!k) {
        if (flags!=HT && flags!=(HT|TC)) stop(IRQ);
        unsigned p=(N-rem)%N;
        return p<64 ? N+p : p;
    }
    unsigned index=k+joined();
    if (flags==IDLE) {
        if (index!=SHORT/64 || rem!=125) stop(IRQ);
        return SHORT;
    }
    if (index>=SHORT/64 || flags!=(index%2 ? TC:HT)) stop(IRQ);
    unsigned edge=(index+1)*64u;
    unsigned late=(N-rem+N-edge%N)%N;
    if (late>=64 || edge+late>SHORT) stop(IRQ);
    return edge+late;
}
