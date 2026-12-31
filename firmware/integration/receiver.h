/* Optional policy task around cube_rx.h. For the fixed USART1 route only. */
#ifndef UDR_RECEIVER_H
#define UDR_RECEIVER_H
#include "cube_rx.h"

enum { UDR_RX_STOPPED = 16u };
typedef struct {
    void *ctx;
    udr_delivery deliver;                 /* copy payload before returning */
    int (*pause)(void *ctx);              /* 1 only once the peer is quiet */
    void (*resume)(void *ctx);            /* release sender after verification */
    void (*event)(void *ctx, unsigned flags); /* task context, includes STOPPED */
} udr_receiver_io;

typedef struct {
    udr_cube link;
    udr_receiver_io io;
    UART_HandleTypeDef *uart;
    StaticTask_t control;
    StackType_t stack[384];
} udr_receiver;

/* One zero-initialized object in DMA-accessible SRAM, retained forever.
 * Call once after CubeMX peripheral setup, before vTaskStartScheduler(). */
int udr_receiver_create(udr_receiver *rx, UART_HandleTypeDef *uart,
                        const udr_receiver_io *io, UBaseType_t priority);
#endif
