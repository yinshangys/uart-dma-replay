#ifndef UDR_EXAMPLE_FREERTOS_H
#define UDR_EXAMPLE_FREERTOS_H
#include "udr_port.h"

/* One static receiver. Initialize the port before binding. */
int udr_os_start(udr_port *port);
void udr_os_notify(udr_input result);
udr_input udr_os_irq(unsigned flags, unsigned ndtr);
#endif
