/* Service-window check for one circular DMA stream with an even ring.
 * Reset at a known start (position 0, flags cleared, HT and TC enabled).
 * One serialized handler passes the observed flags (HT=1, TC=2, both=3)
 * and live NDTR before copying. Handle IDLE and DMA errors separately.
 * Never split combined flags into two calls. Both functions return 1 on
 * success. On zero, stop trusting the cursor until resynchronized.
 *
 * This detects contradictory observations. Whole laps can alias if flags
 * are lost. The caller must still bound service latency and finish copying
 * before the DMA overwrites unread bytes. No FIFO capacity check is implied.
 */
#ifndef UDR_RX_WINDOW_H
#define UDR_RX_WINDOW_H

enum { UDR_WINDOW_HT = 1, UDR_WINDOW_TC = 2 };

typedef struct {
    unsigned ring;
    unsigned expected;  /* zero latches a fault */
} udr_window;

static inline int udr_window_reset(udr_window *w, unsigned ring)
{
    if (!w) return 0;
    w->ring = ring;
    w->expected = (ring >= 2 && ring % 2 == 0) ? UDR_WINDOW_HT : 0;
    return w->expected != 0;
}

static inline int udr_window_check(udr_window *w, unsigned flags, unsigned ndtr)
{
    if (!w || !w->expected) return 0;
    /* HT owns positions [N/2, N), TC owns [0, N/2).
       Both zero and the reloaded NDTR=N denote position zero. */
    int after_ht = ndtr != 0 && ndtr <= w->ring/2;
    if (flags != w->expected || ndtr > w->ring || (flags == UDR_WINDOW_HT) != after_ht) {
        w->expected = 0;
        return 0;
    }
    w->expected = (flags == UDR_WINDOW_HT) ? UDR_WINDOW_TC : UDR_WINDOW_HT;
    return 1;
}

#endif
