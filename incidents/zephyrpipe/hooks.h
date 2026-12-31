/* Hooks are inactive in the existing two-open and repetition fixtures.
 * Each hook yields at a fixed statement. No host threads or sleep are needed. */
typedef int32_t atomic_val_t;
#define atomic_get(p) (*(p))
#define atomic_cas(p, old, next) ((*(p) == (old)) ? ((*(p) = (next)), true) : false)
enum { SERIAL = 0, IN_READ = 1, IN_RECOVERY = 2 };
static _Thread_local void (*interrupt_at)(unsigned point);
static void checkpoint(unsigned point)
{
    if (interrupt_at) interrupt_at(point);
}
