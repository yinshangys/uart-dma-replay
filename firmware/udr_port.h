/* C11, one serialized producer (DMA/UART IRQs and rearm), one consumer.
 * There is no dynamic allocation. See examples/README.md for the timing,
 * lifetime, quiescence and cache-coherency requirements. */
#ifndef UDR_PORT_H
#define UDR_PORT_H

#include "rx_fault.h"

typedef struct {
    const uint8_t *data;
    unsigned length;
    uint16_t seq;
} udr_packet;

typedef enum {
    UDR_MORE, UDR_PACKET, UDR_BAD_CRC, UDR_BAD_HEADER, UDR_BAD_FORMAT
} udr_parse;

/* If gap != 0, invalidate partial state BEFORE processing this byte.
 * The callback owns custom state and output storage. Packet data must live
 * through deliver(), which must not retain it or recursively drain the port. */
typedef udr_parse (*udr_parser)(void *ctx, unsigned gap, uint8_t byte, udr_packet *out);
typedef void (*udr_delivery)(void *ctx, const udr_packet *packet);

typedef struct {
    const volatile uint8_t *ring;
    unsigned ring_bytes;
    uint16_t *slots;
    unsigned slot_count, retry_limit, max_payload;
    udr_parser parse;                     /* 0 selects COBS + CRC-16 */
    udr_delivery deliver;
    void *ctx;
} udr_port_config;

typedef struct {
    unsigned accepted, peak_slots, idle_noops, window_gaps, fifo_refusals;
    unsigned bad_samples, blocked_samples;
} udr_input_stats;

typedef struct {
    unsigned bytes, gaps, frames, crc_errors, header_errors, format_errors, oversize;
} udr_output_stats;

typedef struct {
    udr_port_config config;
    udr_recovery queue;
    udr_fault fault;
    udr_frame_decoder decoder;
    udr_input_stats input;                /* producer writes only */
    udr_output_stats output;              /* consumer writes only */
} udr_port;

enum { UDR_PORT_IDLE = UDR_END };
typedef enum { UDR_NO_DATA, UDR_ADMITTED, UDR_DROPPED, UDR_HALTED } udr_input;

/* Both sides must be quiescent. Start DMA at index zero only after success.
 * A failed init does not authorize further use until a successful init. */
static inline int udr_port_init(udr_port *p, const udr_port_config *c) {
    if (!p || !c || !c->ring || !c->deliver ||
        (!c->parse && c->max_payload > UDR_FRAME_MAX_PAYLOAD) ||
        !udr_fault_init(&p->fault, c->retry_limit) ||
        !udr_recovery_init(&p->queue, c->slots, c->slot_count, c->ring_bytes)) return 0;
    p->config = *c;
    p->input = (udr_input_stats){0};
    p->output = (udr_output_stats){0};
    udr_frame_init(&p->decoder);
    return 1;
}

/* Producer only. A hardware fault blocks admission, never flushes the FIFO. */
static inline unsigned udr_port_fault(udr_port *p, unsigned causes) {
    return udr_fault_raise(&p->fault, causes);
}

/* Producer only, after hardware reconfiguration with the sender paused.
 * result: 1 successful, 0 retryable, -1 fatal. A short count is not ready. */
static inline unsigned udr_port_rearm(udr_port *p, int result, unsigned ndtr) {
    if (p->fault.state != UDR_RX_BLOCKED) return p->fault.state;
    if (result == 1 && ndtr != p->config.ring_bytes) result = 0;
    return udr_fault_step(&p->fault, &p->queue, result);
}

/* A coherent snapshot uses normalized HT=1, TC=2, IDLE=4. A pending
 * boundary takes precedence over IDLE. Do not supply HAL's Size or enum
 * value in place of NDTR or normalized flags. Use byte-wide circular DMA. */
static inline udr_input udr_port_irq(udr_port *p, unsigned flags, unsigned ndtr) {
    if (p->fault.state != UDR_RX_RUNNING) {
        ++p->input.blocked_samples;
        return UDR_HALTED;
    }
    unsigned n = p->config.ring_bytes;
    if (!flags || (flags & ~7u) || ndtr > n) {
        ++p->input.bad_samples;
        udr_port_fault(p, UDR_FAULT_DMA);
        return UDR_HALTED;
    }
    unsigned event = flags & (UDR_WINDOW_HT | UDR_WINDOW_TC);
    if (!event) {
        unsigned at = ndtr ? n - ndtr : 0, prior = p->queue.cursor;
        if (at == prior) {
            ++p->input.idle_noops;
            return UDR_NO_DATA;
        }
        /* A partial tail may advance only within the same half. If an IRQ
         * went missing, use the normal ambiguity path and rebase, even
         * when the two endpoints happen to be in the same half. */
        event = at > prior && (at < n/2) == (prior < n/2)
              ? UDR_END : (UDR_WINDOW_HT | UDR_WINDOW_TC);
    }
    udr_admission a = udr_recovery_push(&p->queue, p->config.ring, event, ndtr);
    if (a.event == UDR_GAP_DMA) ++p->input.window_gaps;
    if (a.event == UDR_GAP_FIFO) ++p->input.fifo_refusals;
    if (a.event) return UDR_DROPPED;
    p->input.accepted += a.accepted;
    if (a.depth > p->input.peak_slots) p->input.peak_slots = a.depth;
    return a.accepted ? UDR_ADMITTED : UDR_NO_DATA;
}

/* Keep the common byte path free of packet setup and indirect calls.
 * Snapshot position before feed: an invalid delimiter resets that state. */
static inline udr_parse udr_port_default(udr_frame_decoder *d, unsigned gap,
                                          uint8_t byte, udr_packet *packet) {
    if (gap) udr_frame_gap(d);
    unsigned pos = d->used, next = d->next_code;
    int status = udr_frame_feed(d, byte);
    if (!status) return UDR_MORE;
    if (status < 0) {
        if (!byte && pos >= 7u && pos == next && pos == 7u + d->length)
            return UDR_BAD_CRC;
        if (byte && (pos == 1u || pos == 4u) &&
            !(pos == next && pos + byte > UDR_FRAME_MAX_WIRE - 1u))
            return UDR_BAD_HEADER;
        return UDR_BAD_FORMAT;
    }
    *packet = (udr_packet){d->payload, d->length, d->seq};
    return UDR_PACKET;
}

/* Called only on a completed packet or rejected block. */
static inline void udr_port_result(udr_port *p, udr_parse status, const udr_packet *packet) {
    switch (status) {
    case UDR_MORE: break;
    case UDR_BAD_CRC: ++p->output.crc_errors; break;
    case UDR_BAD_HEADER: ++p->output.header_errors; break;
    case UDR_PACKET:
        if (packet->length > p->config.max_payload) {
            ++p->output.oversize;
        } else if (packet->length && !packet->data) {
            ++p->output.format_errors;
        } else {
            ++p->output.frames;
            p->config.deliver(p->config.ctx, packet);
        }
        break;
    default: ++p->output.format_errors; break;
    }
}

/* Consumer only. Choose a parser once per detached FIFO snapshot. The port
 * configuration must remain unchanged until the consumer stops. */
static inline unsigned udr_port_drain(udr_port *p, uint16_t *scratch, unsigned limit) {
    if (!scratch || !limit) return 0;
    unsigned n = udr_recovery_take(&p->queue, scratch, limit);
    p->output.bytes += n;
    if (!p->config.parse) {
        for (unsigned i = 0; i < n; ++i) {
            unsigned word=scratch[i];
            if (word >> 8) ++p->output.gaps;
            udr_packet packet;
            udr_parse status=udr_port_default(&p->decoder,word>>8,(uint8_t)word,&packet);
            if (status != UDR_MORE) udr_port_result(p,status,&packet);
        }
    } else {
        for (unsigned i = 0; i < n; ++i) {
            unsigned word=scratch[i];
            if (word >> 8) ++p->output.gaps;
            udr_packet packet={0};
            udr_parse status=p->config.parse(p->config.ctx,word>>8,(uint8_t)word,&packet);
            if (status != UDR_MORE) udr_port_result(p,status,&packet);
        }
    }
    return n;
}
#endif
