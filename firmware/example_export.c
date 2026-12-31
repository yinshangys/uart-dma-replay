/* Synthetic host-only fixture. Run from the project root and redirect stdout
 * to a CSV file. Independent sender payload is the ASCII string ABCDEFGHI. */
#include "trace_recorder.h"
#include <stdio.h>

static bool write_stdout(void *ctx, const char *buf, size_t count)
{
    return fwrite(buf, 1, count, (FILE *)ctx) == count;
}

int main(void)
{
    udr_event_t events[3];
    udr_trace_t trace;
    if (!udr_begin(&trace, events, 3)) return 1;
    if (!udr_record(&trace, 10, UDR_HT, 4, 4, 4)) return 1;
    /* The TC interrupt fired at byte 8, but the cursor was read after byte 9. */
    if (!udr_record(&trace, 15, UDR_TC, 1, 7, 9)) return 1;
    if (!udr_record(&trace, 16, UDR_IDLE, 1, 7, 9)) return 1;
    udr_freeze(&trace);
    return udr_export_csv(&trace, write_stdout, stdout) ? 0 : 1;
}
