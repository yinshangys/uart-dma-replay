/* Exercise real component calls with a byte-oriented circular DMA model. */
#include "udr_port.h"
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#define CHECK(x) do { if (!(x)) { fprintf(stderr, "check failed at line %d: %s\n", __LINE__, #x); exit(1); } } while (0)

static udr_port p;
static uint8_t ring[32];
static uint16_t queue[64], scratch[7];
static unsigned head, count, sequence[8], sizes[8];

static void delivered(void *ctx, const udr_packet *out) {
    (void)ctx;
    CHECK(count < 8);
    for (unsigned i = 0; i < out->length; ++i)
        CHECK(out->data[i] == (uint8_t)(0x33 + i));
    sequence[count] = out->seq;
    sizes[count++] = out->length;
}

static udr_port_config setup(void) {
    udr_port_config c = {
        .ring = ring, .ring_bytes = sizeof ring, .slots = queue, .slot_count = 64,
        .retry_limit = 2, .max_payload = 4, .deliver = delivered
    };
    head = count = 0;
    return c;
}

static void drain(void) {
    while (udr_port_drain(&p, scratch, 7)) { }
}

static void push(const uint8_t *src, unsigned n) {
    for (unsigned i = 0; i < n; ++i) {
        ring[head++] = src[i];
        if (head == sizeof ring/2)
            CHECK(udr_port_irq(&p, UDR_WINDOW_HT, sizeof ring - head) == UDR_ADMITTED);
        if (head == sizeof ring) {
            CHECK(udr_port_irq(&p, UDR_WINDOW_TC, 0) == UDR_ADMITTED);
            head = 0;
        }
    }
    CHECK(udr_port_irq(&p, UDR_PORT_IDLE, sizeof ring - head) ==
          (head % 16u ? UDR_ADMITTED : UDR_NO_DATA));
}

static void frame(unsigned seq, unsigned len, unsigned corruption) {
    const uint8_t payload[5] = {0x33, 0x34, 0x35, 0x36, 0x37};
    uint8_t wire[32];
    unsigned n = udr_frame_encode(wire, sizeof wire, (uint16_t)seq, payload, len);
    CHECK(n == len + 8);
    if (corruption == 1) wire[5] ^= 1;
    if (corruption == 2) wire[1] ^= 1;
    if (corruption == 3) wire[0] = 0xfe;
    push(wire, n);
}

static void test_validation(void) {
    udr_port_config c = setup();
    CHECK(!udr_port_init(NULL, &c) && !udr_port_init(&p, NULL));
    c.ring_bytes = 31;
    CHECK(!udr_port_init(&p, &c));
    c = setup(); c.slot_count = 6;
    CHECK(!udr_port_init(&p, &c));
    c = setup(); c.retry_limit = 0;
    CHECK(!udr_port_init(&p, &c));
    c = setup(); c.deliver = NULL;
    CHECK(!udr_port_init(&p, &c));
    c = setup(); c.max_payload = 49;
    CHECK(!udr_port_init(&p, &c));
    c = setup();
    CHECK(udr_port_init(&p, &c));
    CHECK(udr_port_irq(&p, UDR_WINDOW_HT, 33) == UDR_HALTED);
    CHECK(p.queue.cursor == 0 && p.input.bad_samples == 1);
    CHECK(udr_port_rearm(&p, 1, 31) == UDR_RX_BLOCKED);
    CHECK(udr_port_rearm(&p, 0, 0) == UDR_RX_LATCHED);
    CHECK(udr_port_rearm(&p, 1, 32) == UDR_RX_LATCHED);
    CHECK(p.fault.failures == 1);
    CHECK(udr_port_init(&p, &c));
    CHECK(udr_port_irq(&p, 8, 16) == UDR_HALTED);
    CHECK(udr_port_rearm(&p, -1, 32) == UDR_RX_LATCHED);
}

static void test_boundaries(void) {
    udr_port_config c = setup();
    CHECK(udr_port_init(&p, &c));
    CHECK(udr_port_irq(&p, UDR_PORT_IDLE, 30) == UDR_ADMITTED);
    CHECK(udr_port_irq(&p, UDR_PORT_IDLE, 30) == UDR_NO_DATA);
    CHECK(udr_port_irq(&p, UDR_WINDOW_HT | UDR_PORT_IDLE, 13) == UDR_ADMITTED);
    CHECK(udr_port_irq(&p, UDR_PORT_IDLE, 10) == UDR_ADMITTED);
    CHECK(udr_port_irq(&p, UDR_WINDOW_TC | UDR_PORT_IDLE, 32) == UDR_ADMITTED);
    CHECK(p.input.accepted == 32 && p.input.idle_noops == 1);
    CHECK(udr_port_irq(&p, UDR_WINDOW_TC, 32) == UDR_DROPPED);
    CHECK(udr_port_irq(&p, UDR_WINDOW_HT | UDR_WINDOW_TC, 23) == UDR_DROPPED);
    CHECK(udr_port_irq(&p, UDR_PORT_IDLE, 25) == UDR_DROPPED);
    CHECK(udr_port_irq(&p, UDR_PORT_IDLE, 14) == UDR_DROPPED);
    CHECK(p.input.window_gaps == 4);
    CHECK(udr_port_irq(&p, UDR_PORT_IDLE, 13) == UDR_ADMITTED);
    CHECK(udr_port_drain(&p, NULL, 7) == 0);
    drain();
    CHECK(p.output.bytes == 33 && p.output.gaps == 1);
    c.slot_count = 16;
    CHECK(udr_port_init(&p, &c));
    CHECK(udr_port_irq(&p, UDR_WINDOW_HT, 16) == UDR_ADMITTED);
    CHECK(udr_port_irq(&p, UDR_WINDOW_TC, 0) == UDR_DROPPED);
    CHECK(p.input.fifo_refusals == 1 && p.input.peak_slots == 16);
    drain();
    CHECK(udr_port_irq(&p, UDR_PORT_IDLE, 30) == UDR_ADMITTED);
    drain();
    CHECK(p.output.gaps == 1);
}

static void test_protocol(void) {
    udr_port_config c = setup();
    CHECK(udr_port_init(&p, &c));
    frame(0, 4, 0); frame(1, 4, 1); frame(2, 4, 2); frame(3, 4, 3);
    drain();
    frame(4, 5, 0); frame(5, 0, 0);
    drain();
    CHECK(count == 2 && sequence[0] == 0 && sequence[1] == 5);
    CHECK(p.output.crc_errors == 1 && p.output.header_errors == 1);
    CHECK(p.output.format_errors == 1 && p.output.oversize == 1);
    CHECK(p.fault.incidents == 0 && p.output.frames == 2);
}

static void test_rearm(void) {
    udr_port_config c = setup();
    CHECK(udr_port_init(&p, &c));
    frame(9, 4, 0);
    push((const uint8_t[]){2, 0xa5, 7}, 3);
    CHECK(udr_port_fault(&p, UDR_FAULT_ORE) == UDR_RX_BLOCKED);
    CHECK(udr_port_fault(&p, UDR_FAULT_DMA) == UDR_RX_BLOCKED);
    CHECK(udr_port_irq(&p, UDR_WINDOW_HT, 16) == UDR_HALTED);
    CHECK(udr_port_rearm(&p, 0, 0) == UDR_RX_BLOCKED);
    CHECK(udr_port_rearm(&p, 1, sizeof ring) == UDR_RX_RUNNING);
    head = 0;
    frame(10, 4, 0); frame(11, 4, 0);
    drain();
    CHECK(count == 2 && sequence[0] == 9 && sequence[1] == 11);
    CHECK(p.fault.incidents == 1 && p.fault.counts[3] == 1 && p.fault.counts[4] == 1);
    CHECK(p.fault.restarts == 1 && p.input.blocked_samples == 1 && p.output.gaps == 1);
    CHECK(!p.output.crc_errors && !p.output.header_errors && !p.output.format_errors);
}

/* Custom delimiter protocol, with payloads longer than the stock codec. */
typedef struct { unsigned used, dropping, seen_gap; uint8_t data[100]; } parser_state;
static udr_parse custom(void *ctx, unsigned gap, uint8_t byte, udr_packet *packet) {
    parser_state *s = ctx;
    if (gap) { s->used = 0; s->dropping = 1; s->seen_gap |= gap; }
    if (s->dropping) {
        if (!byte) s->dropping = 0;
        return UDR_MORE;
    }
    if (!byte) {
        *packet = (udr_packet){s->data, s->used, 77};
        s->used = 0;
        return UDR_PACKET;
    }
    if (s->used == sizeof s->data) {
        s->used = 0; s->dropping = 1;
        return UDR_BAD_FORMAT;
    }
    s->data[s->used++] = byte;
    return UDR_MORE;
}

static void test_custom(void) {
    parser_state s = {0};
    udr_port_config c = setup();
    c.parse = custom; c.ctx = &s; c.max_payload = 80;
    CHECK(udr_port_init(&p, &c));
    uint8_t payload[82];
    for (unsigned i = 0; i < 81; ++i) payload[i] = (uint8_t)(0x33 + i);
    payload[81] = 0;
    push(payload, 50); drain(); push(payload + 50, 32); drain();
    CHECK(p.output.oversize == 1);
    CHECK(udr_port_fault(&p, UDR_FAULT_FE) == UDR_RX_BLOCKED);
    CHECK(udr_port_rearm(&p, 1, sizeof ring) == UDR_RX_RUNNING);
    head = 0;
    push((const uint8_t[]){0x33, 0}, 2); drain();
    CHECK(s.seen_gap == UDR_GAP_HW && count == 0);
    payload[80] = 0;
    push(payload, 48); drain(); push(payload + 48, 33); drain();
    CHECK(count == 1 && sizes[0] == 80 && sequence[0] == 77);
}

/* Sweep delivery offsets independently of the 32-byte boundary checks.
 * Every service interval is shorter than half a ring. Idle and boundary
 * flags can coincide. Duplicate idle calls must never duplicate data. */
static unsigned next_seq;
static uint32_t state = 0x407a15u;
static unsigned jitter(void) {
    state = state * 1664525u + 1013904223u;
    return state >> 16;
}

static void verify_packet(void *ctx, const udr_packet *packet) {
    (void)ctx;
    CHECK(packet->seq == next_seq && packet->length == next_seq % 49u);
    for (unsigned i = 0; i < packet->length; ++i)
        CHECK(packet->data[i] == (uint8_t)((next_seq * 19u + i * 73u) % 11u));
    ++next_seq;
}

static void test_stream(void) {
    udr_port_config c = setup();
    c.ring_bytes = 30;
    c.max_payload = 48;
    c.deliver = verify_packet;
    CHECK(udr_port_init(&p, &c));
    unsigned position = 0, total = 0;
    for (unsigned seq = 0; seq < 4096; ++seq) {
        uint8_t payload[48], wire[56];
        unsigned length = seq % 49u;
        for (unsigned i = 0; i < length; ++i)
            payload[i] = (uint8_t)((seq * 19u + i * 73u) % 11u);
        unsigned size = udr_frame_encode(wire, sizeof wire, (uint16_t)seq, payload, length);
        CHECK(size == length + 8);
        total += size;
        for (unsigned start = 0; start < size; ) {
            unsigned n = 1u + jitter() % 14u;
            if (n > size - start) n = size - start;
            unsigned flags = UDR_PORT_IDLE;
            for (unsigned i = 0; i < n; ++i) {
                ring[position++] = wire[start++];
                if (position == 15) flags |= UDR_WINDOW_HT;
                if (position == 30) { flags |= UDR_WINDOW_TC; position = 0; }
            }
            if (flags != UDR_PORT_IDLE && jitter() % 2u) flags &= ~UDR_PORT_IDLE;
            CHECK(udr_port_irq(&p, flags, 30 - position) == UDR_ADMITTED);
            if (jitter() % 2u)
                CHECK(udr_port_irq(&p, UDR_PORT_IDLE, 30 - position) == UDR_NO_DATA);
            if (jitter() % 2u) udr_port_drain(&p, scratch, 1u + jitter() % 7u);
        }
        drain();
    }
    CHECK(next_seq == 4096 && p.output.frames == 4096);
    CHECK(p.input.accepted == total && p.output.bytes == total);
    CHECK(!p.output.gaps && !p.input.bad_samples);
    printf("mixed IDLE: %u bytes, %u frames\n", total, next_seq);
}

int main(void) {
    test_validation();
    test_boundaries();
    test_protocol();
    test_rearm();
    test_custom();
    test_stream();
    puts("port API checks passed");
    return 0;
}
