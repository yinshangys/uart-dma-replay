#include "FreeRTOS.h"
TaskHandle_t xTaskGetCurrentTaskHandle(void);
TaskHandle_t xTaskCreateStatic(void (*task)(void *), const char *name, unsigned depth, void *arg,
                               UBaseType_t priority, StackType_t *stack, StaticTask_t *control);
void vTaskSuspend(TaskHandle_t task);
int xTaskNotifyFromISR(TaskHandle_t task, uint32_t value, int mode, BaseType_t *wake);
int xTaskNotifyWait(uint32_t enter, uint32_t leave, uint32_t *value, TickType_t wait);
