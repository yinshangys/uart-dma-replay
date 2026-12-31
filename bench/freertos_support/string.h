/* Declarations needed by the freestanding FreeRTOS build. */
#ifndef UDR_FREESTANDING_STRING_H
#define UDR_FREESTANDING_STRING_H
#include <stddef.h>

void *memcpy(void *restrict dst, const void *restrict src, size_t n);
void *memset(void *dst, int value, size_t n);

#endif
