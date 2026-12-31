# 在 STM32 上记录 UART DMA 回调

每次回调只写一条定长记录。前台冻结记录后，再用单独的调试通道导出 CSV。全程使用调用方提供的静态数组，回调内无堆分配、格式化、等待或串口输出。记录器只观察事件，原有接收逻辑继续照常执行。

## 接入 STM32F407

以下示例假设 USART2 使用 8 位数据、128 字节循环 DMA，保留半满中断。工程使用提供 `HAL_UARTEx_GetRxEventType` 的 [STM32F4 HAL](https://github.com/STMicroelectronics/stm32f4xx-hal-driver/blob/master/Inc/stm32f4xx_hal_uart.h)。将记录器源文件加入工程，并将示例逻辑合入已有的回调。工程已有接收区时复用该缓冲区。

```c
#include "main.h"
#include "trace_recorder.h"

extern UART_HandleTypeDef huart2;
static uint8_t rx_dma[128];
static udr_event_t log_slots[128];
static udr_trace_t capture;

/* 在首次启动接收之前调用，确保没有其他写入者。 */
static HAL_StatusTypeDef start_capture(void)
{
    if (!udr_begin(&capture, log_slots, 128)) return HAL_ERROR;
    HAL_StatusTypeDef rc = HAL_UARTEx_ReceiveToIdle_DMA(&huart2, rx_dma, sizeof rx_dma);
    if (rc != HAL_OK) udr_freeze(&capture);
    return rc;
}

void HAL_UARTEx_RxEventCallback(UART_HandleTypeDef *h, uint16_t size)
{
    if (h == &huart2) {
        uint32_t tick = HAL_GetTick();
        uint16_t remaining = (uint16_t)__HAL_DMA_GET_COUNTER(h->hdmarx);
        uint8_t irq;
        switch (HAL_UARTEx_GetRxEventType(h)) {
        case HAL_UART_RXEVENT_HT:   irq = UDR_HT; break;
        case HAL_UART_RXEVENT_TC:   irq = UDR_TC; break;
        case HAL_UART_RXEVENT_IDLE: irq = UDR_IDLE; break;
        default:                    irq = 0; break;
        }
        (void)udr_record(&capture, tick, irq, size, remaining, UDR_AT_UNKNOWN);
    }
    /* 在此执行原有接收处理。 */
}

/* 从前台调用。write_copy 必须在返回前消费或复制全部字节。 */
static bool finish_capture(udr_sink_t write_copy, void *context)
{
    uint32_t mask = __get_PRIMASK();
    __disable_irq();
    udr_freeze(&capture);
    __set_PRIMASK(mask);
    return udr_export_csv(&capture, write_copy, context);
}
```

使用单核、单写入者模型。UART 与 DMA 中断要避免相互抢占写入，例如配置相同抢占优先级。开始、重置和冻结时都要排除写入者。导出期间保持冻结，勿重启捕获。示例只在冻结时短暂屏蔽可屏蔽中断，导出在恢复原屏蔽状态后执行。冻结后新回调直接返回，不计入本次丢数。

每次导出先调用一次写入函数传送表头，再逐行传送。传入的长度包含换行，不保证字符串以零结尾。异步发送需先复制至自己的发送队列。任何一次写入返回 false 都会中止导出，此时应丢弃半份文件，从头重试。

## CSV 数据与边界

以下为模拟格式示例。所有数字均为十进制，行尾为 LF。

```csv
tick,irq,pos,ndtr,at,dropped
210,1,64,64,,0
210,2,128,128,,0
211,3,128,128,,0
```

| 字段 | 含义 |
|---|---|
| tick | 32 位时间计数，可回绕。默认 HAL 毫秒时钟可能同一毫秒出现多个事件，保留原始行序。细粒度测量可改用自由运行的定时器，同时记录频率。 |
| irq | 1 为半满 HT，2 为全满 TC，3 为空闲 IDLE。需显式映射 HAL 常量。 |
| pos | 回调原样上报的 Size，保留 0 和环长两种取值。 |
| ndtr | 回调内读取的 DMA 剩余计数。DMA 仍在运行，此读数可能晚于 HAL 取样。 |
| at | 从本次采集起点累计写入的字节数，只有独立、可靠的进度来源才填写。缺失用 UDR_AT_UNKNOWN，在 CSV 中留空。最大有效值为 4294967294。 |
| dropped | 全次采集被记录器拒绝的事件数，每行重复。容量满时保留最早记录，非法事件编号也计入此数，达到 UINT32_MAX 后饱和。 |

没有有效记录时只输出表头，丢数可读冻结后的 `capture.dropped`。该计数不覆盖硬件溢出、未触发回调和导出链路丢失。即使为零，只有位置和剩余计数也无法确定间隔内是否已完整绕圈。没有可靠的进度和独立发送字节流时，只分析事件顺序和可疑位置。记录中未保存实际接收字节，利用发送流重建缓冲区还需要假设串口到 DMA 的字节传输正确。

## 在电脑上运行测试

```sh
cc -std=c11 -O2 -Wall -Wextra -Werror trace_recorder.c test_recorder.c -o test_recorder
./test_recorder
```

零退出码表示通过，失败时返回测试文件中对应的源码行号。覆盖计数器回绕、同位置事件、未知进度、满容量、计数饱和、重复冻结后导出、写入失败重试和空采集。
