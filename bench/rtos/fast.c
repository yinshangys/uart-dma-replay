/* Same instrumented workload as perf.c, built at -O2 instead of -Os.
 * A distinct magic word prevents an archive mix-up. */
#define UDR_PERF_O2
#include "perf.c"
