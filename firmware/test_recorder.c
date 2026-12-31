#include "trace_recorder.h"
#include <string.h>

/* A test failure reports its line number as the process exit status. */
#define CHECK(expr) do { if (!(expr)) return __LINE__; } while (0)

typedef struct {
    char buf[256];
    size_t used;
    size_t calls;
    size_t fail_on;
} capture_t;

static bool save(void *context, const char *bytes, size_t size)
{
    capture_t *dest = context;
    if (++dest->calls == dest->fail_on) return false;
    if (size >= sizeof dest->buf - dest->used) return false;
    memcpy(dest->buf + dest->used, bytes, size);
    dest->used += size;
    dest->buf[dest->used] = '\0';
    return true;
}

int main(void)
{
    udr_trace_t rec = {0};
    udr_event_t slots[4];
    capture_t out = {0};
    CHECK(!udr_begin(NULL, slots, 4));
    CHECK(!udr_begin(&rec, NULL, 4));
    CHECK(!udr_begin(&rec, slots, 0));
    CHECK(!udr_record(&rec, 0, UDR_TC, 0, 0, 0));
    CHECK(!udr_export_csv(&rec, save, &out));
    CHECK(udr_begin(&rec, slots, 4));
    CHECK(!udr_export_csv(&rec, save, &out));
    CHECK(out.calls == 0);
    CHECK(udr_record(&rec, UINT32_MAX, UDR_HT, 64, 64, 64));
    CHECK(udr_record(&rec, 0, UDR_TC, 128, 128, 128));
    CHECK(udr_record(&rec, 0, UDR_HT, 64, 64, 192));
    CHECK(udr_record(&rec, 1, UDR_IDLE, 64, 64, UDR_AT_UNKNOWN));
    udr_freeze(&rec);
    CHECK(!udr_record(&rec, 2, UDR_HT, 64, 64, 320));
    CHECK(rec.used == 4 && rec.dropped == 0);
    CHECK(!udr_export_csv(&rec, NULL, &out));
    out.fail_on = 2;
    CHECK(!udr_export_csv(&rec, save, &out));
    CHECK(out.calls == 2);
    out = (capture_t){0};
    CHECK(udr_export_csv(&rec, save, &out));
    CHECK(strcmp(out.buf, "tick,irq,pos,ndtr,at,dropped\n"
                 "4294967295,1,64,64,64,0\n0,2,128,128,128,0\n"
                 "0,1,64,64,192,0\n1,3,64,64,,0\n") == 0);
    CHECK(udr_begin(&rec, slots, 1));
    CHECK(!udr_record(&rec, 0, 0, 0, 0, 0));
    CHECK(!udr_record(&rec, 0, 4, 0, 0, 0));
    CHECK(udr_record(&rec, UINT32_MAX, UDR_TC, UINT16_MAX, UINT16_MAX, UINT32_MAX - 1u));
    CHECK(!udr_record(&rec, 1, UDR_IDLE, 20, 108, 20));
    CHECK(rec.dropped == 3 && rec.used == 1 && slots[0].pos == UINT16_MAX);
    rec.dropped = UINT32_MAX - 1u;
    CHECK(!udr_record(&rec, 2, UDR_HT, 64, 64, 64));
    CHECK(!udr_record(&rec, 3, UDR_HT, 64, 64, 64));
    udr_freeze(&rec);
    CHECK(rec.dropped == UINT32_MAX);
    out = (capture_t){0};
    CHECK(udr_export_csv(&rec, save, &out));
    CHECK(strcmp(out.buf, "tick,irq,pos,ndtr,at,dropped\n"
                 "4294967295,2,65535,65535,4294967294,4294967295\n") == 0);
    CHECK(udr_begin(&rec, slots, 4));
    udr_freeze(&rec);
    CHECK(rec.used == 0 && rec.dropped == 0);
    out = (capture_t){0};
    CHECK(udr_export_csv(&rec, save, &out));
    CHECK(strcmp(out.buf, "tick,irq,pos,ndtr,at,dropped\n") == 0);
    return 0;
}
