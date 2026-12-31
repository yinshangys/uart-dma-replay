/* Minimal freestanding byte operations. Build with -ffreestanding -fno-builtin. */
#include "string.h"

void *memcpy(void *restrict dst, const void *restrict src, size_t n)
{
    unsigned char *out = dst;
    const unsigned char *in = src;
    while (n--) *out++ = *in++;
    return dst;
}

void *memset(void *dst, int value, size_t n)
{
    unsigned char *out = dst;
    while (n--) *out++ = (unsigned char)value;
    return dst;
}
