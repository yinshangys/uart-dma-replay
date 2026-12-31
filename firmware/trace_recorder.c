#include "trace_recorder.h"
#include <stdatomic.h>

/* Compiler fences complement, but do not replace, interrupt exclusion
 * at the two foreground ownership transitions. */
bool udr_begin(udr_trace_t *t, udr_event_t *storage, uint16_t capacity)
{
    if (!t) return false;
    t->armed = false;
    t->events = storage;
    t->used = 0;
    t->capacity = capacity;
    t->dropped = 0;
    if (!storage || !capacity) return false;
    atomic_signal_fence(memory_order_release);
    t->armed = true;
    return true;
}

bool udr_record(udr_trace_t *t, uint32_t tick, uint8_t irq,
                uint16_t pos, uint16_t ndtr, uint32_t at)
{
    if (!t || !t->armed) return false;
    atomic_signal_fence(memory_order_acquire);
    if (irq < UDR_HT || irq > UDR_IDLE || t->used >= t->capacity) {
        if (t->dropped != UINT32_MAX) ++t->dropped;
        return false;
    }
    udr_event_t *entry = &t->events[t->used];
    entry->tick = tick;
    entry->irq = irq;
    entry->pos = pos;
    entry->ndtr = ndtr;
    entry->at = at;
    ++t->used;
    return true;
}

void udr_freeze(udr_trace_t *t)
{
    if (t) t->armed = false;
    atomic_signal_fence(memory_order_seq_cst);
}

static char *decimal(char *p, uint32_t value)
{
    char digits[10];
    size_t count = 0;
    do {
        digits[count++] = (char)('0' + value % 10u);
        value /= 10u;
    } while (value);
    while (count) *p++ = digits[--count];
    return p;
}

bool udr_export_csv(const udr_trace_t *t, udr_sink_t sink, void *context)
{
    static const char header[] = "tick,irq,pos,ndtr,at,dropped\n";
    if (!t || t->armed || !t->events || !t->capacity || !sink) return false;
    if (!sink(context, header, sizeof header - 1u)) return false;
    for (uint16_t i = 0; i < t->used; ++i) {
        const udr_event_t *e = &t->events[i];
        /* 10 + 1 + 5 + 5 + 10 + 10 digits, five commas and LF. */
        char row[48];
        char *p = decimal(row, e->tick);
        *p++ = ',';
        p = decimal(p, e->irq);
        *p++ = ',';
        p = decimal(p, e->pos);
        *p++ = ',';
        p = decimal(p, e->ndtr);
        *p++ = ',';
        if (e->at != UDR_AT_UNKNOWN) p = decimal(p, e->at);
        *p++ = ',';
        p = decimal(p, t->dropped);
        *p++ = '\n';
        if (!sink(context, row, (size_t)(p - row))) return false;
    }
    return true;
}
