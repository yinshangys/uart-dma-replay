#ifndef UDR_BENCH_CM3_CONFIG_H
#define UDR_BENCH_CM3_CONFIG_H
#include <stdint.h>
void udr_assert(unsigned line);
void cube_task_in(const void *task);
void cube_task_out(void);
#define configASSERT(x) do { if (!(x)) udr_assert(__LINE__); } while (0)
#define traceTASK_SWITCHED_IN()  cube_task_in(pxCurrentTCB)
#define traceTASK_SWITCHED_OUT() cube_task_out()
#define configUSE_PREEMPTION 1
#define configUSE_TIME_SLICING 0
#define configCPU_CLOCK_HZ 64000000UL
#define configTICK_RATE_HZ 1000
#define configMAX_PRIORITIES 4
#define configMAX_TASK_NAME_LEN 10
#define configMINIMAL_STACK_SIZE 128
#define configUSE_IDLE_HOOK 0
#define configUSE_TICK_HOOK 0
#define configUSE_16_BIT_TICKS 0
#define configUSE_TIMERS 0
#define configUSE_MUTEXES 0
#define configUSE_TASK_NOTIFICATIONS 1
#define configCHECK_FOR_STACK_OVERFLOW 2
#define configSUPPORT_STATIC_ALLOCATION 1
#define configSUPPORT_DYNAMIC_ALLOCATION 0
#define configKERNEL_PROVIDED_STATIC_MEMORY 1
#define configUSE_PORT_OPTIMISED_TASK_SELECTION 1
#define configPRIO_BITS 4
#define configKERNEL_INTERRUPT_PRIORITY 0xf0
#define configMAX_SYSCALL_INTERRUPT_PRIORITY 0x50
#define INCLUDE_vTaskSuspend 1
#define INCLUDE_uxTaskGetStackHighWaterMark 1
#define INCLUDE_xTaskGetCurrentTaskHandle 1
#endif
