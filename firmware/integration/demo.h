#ifndef UDR_CUBE_DEMO_H
#define UDR_CUBE_DEMO_H
#include "receiver.h"

/* Debugger display only. These fields do not publish data to another task. */
typedef struct {
    unsigned ready, started, stopped, frames, payload_bytes, last_seq, loss_wakeups;
} udr_demo_status;
extern volatile udr_demo_status udr_monitor;
int udr_demo_create(UART_HandleTypeDef *uart);
#endif
