/* Freestanding EABI helpers, no libc and no heap. */
void __aeabi_memclr(void *p, unsigned n) {
    volatile uint8_t *d = p;
    while (n--) *d++ = 0;
}
void __aeabi_memclr4(void *p, unsigned n) { __aeabi_memclr(p, n); }
void __aeabi_memcpy(void *d, const void *s, unsigned n) {
    volatile uint8_t *dst = d;
    const uint8_t *src = s;
    while (n--) *dst++ = *src++;
}
void __aeabi_memcpy4(void *d, const void *s, unsigned n) { __aeabi_memcpy(d, s, n); }

extern volatile unsigned _bss[], _end[];
static void trap(void) { fail(0xFFFFFFFFu); }
void reset(void) {
    for (volatile unsigned *v = _bss; v < _end; ++v) *v = 0;
    (void)main();
    for (;;) {}
}
__attribute__((used,section(".vectors"))) const uintptr_t vectors[16] = {
    0x20002000u, (uintptr_t)reset, [2 ... 15] = (uintptr_t)trap
};
