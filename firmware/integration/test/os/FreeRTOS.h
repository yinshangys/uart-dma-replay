/* Native notification model only. Never include this directory in Cube. */
#ifndef UDR_MODEL_OS_H
#define UDR_MODEL_OS_H
#include <stdint.h>
#include <stddef.h>
typedef int BaseType_t;
typedef uint32_t TickType_t;
typedef void *TaskHandle_t;
typedef unsigned UBaseType_t;
typedef uint32_t StackType_t;
typedef struct { unsigned dummy; } StaticTask_t;
#define configSUPPORT_STATIC_ALLOCATION 1
#define INCLUDE_vTaskSuspend 1
#define configMAX_PRIORITIES 4
#define portMAX_DELAY UINT32_MAX
#define configMAX_SYSCALL_INTERRUPT_PRIORITY 0x50u
#define configUSE_TASK_NOTIFICATIONS 1
#define INCLUDE_xTaskGetCurrentTaskHandle 1
enum { pdFALSE, pdTRUE, eSetBits };
extern unsigned yields;
#define portYIELD_FROM_ISR(wake) do { if (wake) ++yields; } while (0)
#endif
