/* Host-only F103 callback replay. NDTR and pending flags are reconstructed
 * from a supplied schedule. No per-IRQ timings are inferred. */
#include "cube_rx.h"
#include <inttypes.h>
#include <stdio.h>
#include <stdlib.h>

enum { WIRE = 256, MAX_EVENTS = 8 };
static udr_cube rx;
static unsigned frames, seq[WIRE/8], notifications;
static uint32_t digest = UINT32_C(2166136261);
unsigned yields;

/* One owner, no real scheduler. Coalesce notifications until service. */
TaskHandle_t xTaskGetCurrentTaskHandle(void) { return &rx; }
int xTaskNotifyFromISR(TaskHandle_t task, uint32_t bits, int mode, BaseType_t *wake) {
    if (task != &rx || mode != eSetBits) exit(2);
    notifications |= bits;
    *wake = pdTRUE;
    return pdTRUE;
}
int xTaskNotifyWait(uint32_t enter, uint32_t leave, uint32_t *out, TickType_t ticks) {
    if (ticks) exit(2);
    *out = notifications & ~enter;
    notifications = *out & ~leave;
    return *out ? pdTRUE : pdFALSE;
}

static void packet(void *ctx, const udr_packet *p) {
    if (ctx != &rx || frames >= WIRE/8) exit(2);
    seq[frames++] = p->seq;
}

/* Same byte fingerprint as the SRAM worker, excluding the gap tag. */
static void drain(void) {
    for (;;) {
        unsigned before = rx.port.output.bytes;
        unsigned state = udr_cube_service(&rx, 0);
        if (state & (UDR_RX_ERROR | UDR_RX_WRONG_TASK)) exit(2);
        if (!(state & UDR_RX_DATA)) return;
        unsigned n = rx.port.output.bytes - before;
        if (!n || n > sizeof rx.scratch / sizeof rx.scratch[0]) exit(2);
        for (unsigned i = 0; i < n; ++i)
            digest = (digest ^ (uint8_t)rx.scratch[i]) * UINT32_C(16777619);
    }
}

int main(void) {
    uint8_t wire[WIRE];
    unsigned count, written = 0, chunks[MAX_EVENTS];
    if (scanf("%u", &count) != 1 || !count || count > MAX_EVENTS) return 1;
    for (unsigned i = 0; i < WIRE; ++i) {
        unsigned b;
        if (scanf("%2x", &b) != 1 || b > UINT8_MAX) return 1;
        wire[i] = (uint8_t)b;
    }
    model_init();
    if (!udr_cube_start(&rx, &uart, packet, &rx)) return 2;
    const unsigned ring = sizeof rx.ring;
    for (unsigned i = 0; i < count; ++i) {
        unsigned at;
        char event;
        if (scanf("%u %c", &at, &event) != 2 || at < written || at > WIRE) return 1;
        if (at > written) drain();
        while (written < at) {
            rx.ring[written % ring] = wire[written];
            ++written;
            if (written % ring == ring/2) FLAGS |= HT;
            if (written % ring == 0) FLAGS |= TC;
        }
        NDTR_VALUE = ring - written % ring;
        /* The HAL has acknowledged only the boundary it is dispatching.
         * An intervening IDLE callback can still see a pending TC. */
        if (event == 'H' && (FLAGS & HT)) {
            FLAGS &= ~HT;
            uart.event = HAL_UART_RXEVENT_HT;
        } else if (event == 'T' && (FLAGS & TC)) {
            FLAGS &= ~TC;
            uart.event = HAL_UART_RXEVENT_TC;
        } else if (event == 'I') {
            uart.event = HAL_UART_RXEVENT_IDLE;
        } else return 1;
        unsigned before = rx.port.input.accepted;
        udr_cube_event_isr(&rx, &uart);
        chunks[i] = rx.port.input.accepted - before;
    }
    if (written != WIRE || FLAGS) return 1;
    drain();
    if (rx.port.output.bytes != rx.port.input.accepted || frames != rx.port.output.frames) return 2;
    printf("{\"admitted\":%u,\"refused\":%u,\"gaps\":%u,\"fnv\":%" PRIu32 ",\"seq\":[",
           rx.port.input.accepted, rx.port.input.window_gaps, rx.port.output.gaps, digest);
    for (unsigned i = 0; i < frames; ++i) printf("%s%u", i ? "," : "", seq[i]);
    printf("],\"chunks\":[");
    for (unsigned i = 0; i < count; ++i) printf("%s%u", i ? "," : "", chunks[i]);
    puts("]}");
    return 0;
}
