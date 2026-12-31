/* Standalone executable. Demo IRQ snapshots come from a software DMA model.
 * On a target, call udr_port_irq() from the DMA/USART producer instead. */
#include "udr_port.h"
#include <stdio.h>

static udr_port rx;
static uint8_t ring[32];
static uint16_t queue[64], scratch[12];
static unsigned delivered;

static void receive(void *ctx, const udr_packet *p) {
    (void)ctx;
    printf("frame %u, payload %u B\n", (unsigned)p->seq, p->length);
    ++delivered;
}

int main(void) {
    const udr_port_config setup = {
        .ring = ring, .ring_bytes = sizeof ring, .slots = queue, .slot_count = 64,
        .retry_limit = 3, .max_payload = 16, .deliver = receive
    };
    if (!udr_port_init(&rx, &setup)) return 1;
    unsigned pos = 0;
    for (unsigned seq = 0; seq < 3; ++seq) {
        uint8_t message[] = {'D', 0, 'M', 'A'}, wire[UDR_FRAME_MAX_WIRE];
        unsigned n = udr_frame_encode(wire, sizeof wire, (uint16_t)seq, message, sizeof message);
        if (!n) return 1;
        for (unsigned i = 0; i < n; ++i) {
            ring[pos++] = wire[i];
            if (pos == sizeof ring/2)
                udr_port_irq(&rx, UDR_WINDOW_HT, sizeof ring - pos);
            if (pos == sizeof ring) {
                pos = 0;
                udr_port_irq(&rx, UDR_WINDOW_TC, sizeof ring);
            }
        }
        udr_port_irq(&rx, UDR_PORT_IDLE, sizeof ring - pos);
        /* Foreground loop. Bound the number of batches per iteration if
         * other foreground services have a strict response deadline. */
        while (udr_port_drain(&rx, scratch, 12)) { }
    }
    return delivered == 3 ? 0 : 1;
}
