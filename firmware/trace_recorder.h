#ifndef UART_DMA_TRACE_RECORDER_H
#define UART_DMA_TRACE_RECORDER_H

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

/* Wire values for this recorder. Map HAL event constants explicitly. */
enum { UDR_HT = 1, UDR_TC = 2, UDR_IDLE = 3 };
#define UDR_AT_UNKNOWN UINT32_MAX

typedef struct {
    uint32_t tick;
    uint32_t at;          /* Independent cumulative RX progress, or UDR_AT_UNKNOWN. */
    uint16_t pos;         /* Raw HAL Size, including the end-of-buffer value. */
    uint16_t ndtr;
    uint8_t irq;
} udr_event_t;

typedef struct {
    udr_event_t *events;
    uint32_t dropped;
    uint16_t used;
    uint16_t capacity;
    volatile bool armed;
} udr_trace_t;

/* Single core, serialized producers. Exclude all producers while beginning
 * or freezing a capture. Treat the fields as read-only after freeze. */
bool udr_begin(udr_trace_t *trace, udr_event_t *storage, uint16_t capacity);
bool udr_record(udr_trace_t *trace, uint32_t tick, uint8_t irq,
                uint16_t pos, uint16_t ndtr, uint32_t at);
void udr_freeze(udr_trace_t *trace);

/* Foreground only. The sink must consume or copy each span before returning.
 * Spans are LF-terminated, not necessarily NUL-terminated. Return false on
 * error. The capture must stay frozen until this function returns. */
typedef bool (*udr_sink_t)(void *context, const char *bytes, size_t length);
bool udr_export_csv(const udr_trace_t *trace, udr_sink_t sink, void *context);

#ifdef __cplusplus
}
#endif
#endif
