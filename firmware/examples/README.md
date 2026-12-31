# 接入 UART DMA 接收组件

[udr_port.h](../udr_port.h) 将环形 DMA、带断流标记的队列、硬件错误状态和逐字节解码组合成一个 C11 接口。一次采样由一个串行化的生产者处理，应用层由一个消费者交付。组件不分配堆内存。

## 在主机上运行

在仓库根目录选择一种方式。编译器需要支持 C11 和无锁的 32 位原子操作。

```sh
python -m unittest discover -s tests -p test_port15.py -v
```

或用 CMake 3.20 及以上版本和 Ninja 运行同一组原生测试。

```sh
cmake -S firmware/examples -B build/port-host -G Ninja
cmake --build build/port-host
ctest --test-dir build/port-host --output-on-failure
```

| 文件 | 运行内容 |
| --- | --- |
| [bare_metal.c](bare_metal.c) | 用软件逐字节写入 DMA 环。主循环打印 #0、#1、#2，每帧 4 B。 |
| [test_port.c](test_port.c) | 非法 NDTR、重复与乱序事件、FIFO 满、重试耗尽、旧帧保留、CRC 与帧头错误、80 B 自定义载荷。另用固定种子 0x407A15 在 30 B 环上混合 HT、TC 和重复 IDLE，4,096 帧共 130,782 B，序号与载荷分别核对。 |
| [test_hal.c](test_hal.c) | 用 [mock](mock/stm32f4xx_hal_uart.h) 的 HAL 接口替身驱动真实适配器，覆盖事件映射、待处理中断、错误先于 UART 回调、DMA 未启动却保留旧计数、地址或中断配置异常和重新启动。 |

## 最小接入

将 `firmware` 加入头文件搜索路径，包含 `udr_port.h`。需要同目录下的 `rx_fault.h`、`rx_recovery.h`、`rx_window.h`、`rx_frame.h`。从 CMake 父项目引用时，设 `UDR_HOST=OFF`，再用 `add_subdirectory` 加载本目录，目标可链接 `udr_port` 接口库。

```c
#include "udr_port.h"
static udr_port rx;
static uint8_t ring[128];
static uint16_t slots[512], scratch[64];

static void on_frame(void *ctx, const udr_packet *packet) {
    (void)ctx;
    /* Inspect seq, length and data here. Copy data if needed later. */
    (void)packet;
}

static int prepare_rx(void) {
    const udr_port_config config = {
        .ring = ring, .ring_bytes = sizeof ring,
        .slots = slots, .slot_count = 512,
        .retry_limit = 3, .max_payload = 48, .deliver = on_frame
    };
    return udr_port_init(&rx, &config);
}
```

1. 双方静止时调用 `prepare_rx()`。成功后在索引 0 启动字节宽度循环 DMA，开启 HT、TC、IDLE 和错误处理。DMA 环和队列必须长期有效且互不重叠。初始化复制配置结构，引用的内存仍由调用方持有。
2. 串行地调用 `udr_port_irq(&rx, flags, ndtr)`，传入同一观察点的归一化标志与当前 DMA 剩余计数。HT 为 1，TC 为 2，IDLE 为 4。可同时设置多个标志。返回 `UDR_ADMITTED` 才需要唤醒任务。已有待处理通知的任务也必须将队列排空。
3. 主循环或接收任务调用 `udr_port_drain(&rx, scratch, 64)`。返回值是本批实际取出的字节数。批量复制完成即释放对应队列空间，然后执行解码并同步调用 `deliver`。持续输入时按调度需求限制每轮批次数，尚有积压应继续调度，避免重新休眠。
4. `on_frame` 内使用 `packet->seq`、`packet->data` 和 `packet->length`。回调返回前复制需要长期保存的数据。不要从回调递归调用 `drain`。序号连续性、重传与业务去重由应用决定。

### 时序与容量

- `ring_bytes` 是 2 至 65,534 的偶数。`slot_count` 是 1 至 65,536 的 2 的幂。每槽占 2 B。上例中 DMA 环、队列、临时快照分别占 128、1,024、128 B，另计 `sizeof(udr_port)`、调用栈和应用存储。各存储区不能别名。容量估算见 [试算说明](../../docs/SIZING.md)。
- 保证一个生产者和一个消费者。避免 UART 和 DMA 中断彼此嵌套，重启时也必须与生产者互斥。C11 原子序号只发布 CPU 间的队列内容。带数据缓存的芯片还需选用 DMA 可达、缓存一致的内存，或在采样前依芯片要求同步缓存。
- IDLE 可以出现在流的中途。相同位置的 IDLE 无动作，同一半环的正向尾块可入队。若有挂起的 HT 或 TC，优先让该边界参与判断。跨半环却只收到 IDLE、反向位置、连续重复同一边界、HT 和 TC 同时出现，都会保守放弃本次区域并重定游标。FIFO 空间不足则整块拒收。下一个成功入队字节携带累积的断流原因。
- 如果硬件丢失了整个环的标志，位置可能恰好与上次一致。需约束最坏中断响应及复制时间，避免 DMA 在复制期间覆盖待读字节。未读取的尾块需要最终采样，停机前还需排空队列。流末尾没有后续字节时不会凭空生成断流标记。

## 解码与诊断

默认帧采用 [COBS 与 CRC-16](../../docs/SERIAL.md)，`max_payload` 指应用允许的最大有效载荷，范围 0 至 48。超限的完整帧不交付。超过内置格式上限的长度字段属于帧头错误。要支持其他协议或更长的报文，设置 `config.parse`、`config.ctx` 和应用上限。`parse(ctx, gap, byte, out)` 每次接收一个字节。`gap` 可能同时包含 `UDR_GAP_DMA`、`UDR_GAP_FIFO`、`UDR_GAP_HW`。必须先丢弃旧半帧，再处理当前字节。内置解码器等待下一个零分隔符，可能保守跳过一条完整帧。

自定义解析器返回 `UDR_MORE`、`UDR_PACKET`、`UDR_BAD_HEADER`、`UDR_BAD_CRC` 或 `UDR_BAD_FORMAT`。输出数据须在后续交付回调结束前有效。自定义解析器自行维护有界缓冲、长度验证、同步策略和初始化。[test_port.c](test_port.c) 的 `custom` 演示了超过 48 B 的载荷。

查看统计时让双方静止或在调用方保护下一致地复制快照。普通计数按 32 位无符号数回绕。

| 结构 | 关键字段 |
| --- | --- |
| `rx.input` | 成功入队字节、峰值槽数、无动作 IDLE、窗口丢弃、FIFO 拒收、非法采样、阻塞期间的采样 |
| `rx.output` | 任务取出字节、断流标记、有效帧、CRC、帧头、格式及应用长度错误 |
| `rx.fault` | 事件、重试、重启和失败次数。按 PE、FE、NE、ORE、DMA、超时、线路异常顺序分别计数 |

### 故障恢复

发生硬件错误时，串行生产者调用 `udr_port_fault(&rx, causes)` 并安排设备停止、清错和恢复。非法 NDTR、空标志或未定义标志也会阻塞入队。期间消费者可继续处理已排队的旧帧。

硬件适配器先暂停对端和接收请求，完成错误确认、重新配置与计数器复位，再调用 `udr_port_rearm(&rx, result, ndtr)`。成功传 1，允许再次尝试传 0，不可恢复传 -1。成功条件还包括 NDTR 等于环长。返回 `UDR_RX_RUNNING` 后才放行新请求。限额包含首次尝试。耗尽后进入 `UDR_RX_LATCHED`，停止接收并由上层在双方静止时决定是否重新初始化。成功的重启保留旧队列，下一块数据携带硬件断流标记。

## FreeRTOS 与 STM32F4 HAL 示例

[freertos_rx.c](freertos_rx.c) 只使用静态任务和通知。在初始化端口后调用 `udr_os_start(&rx)`，调度器运行后再允许收包。按项目要求检查任务优先级、栈余量和 `...FromISR` 的中断优先级。直接处理底层标志时调用 `udr_os_irq(flags, ndtr)`。使用 HAL 时，改为将 `udr_f4_event` 的返回值交给 `udr_os_notify`，同一观察点只入队一次。

[stm32f4_hal.c](stm32f4_hal.c) 使用专用 RX 句柄。由 Cube 工程完成时钟、引脚、NVIC、UART 及 DMA 配置，用 `__HAL_LINKDMA` 关联 `hdmarx` 和 DMA 的 `Parent`。示例要求 8 位无校验、外设到内存、字节宽度、内存递增、外设地址固定、直接模式和循环 DMA。保留 HT 和 TC。确认链接 [STM32F4 HAL v1.8.3 的 UART 实现](https://github.com/STMicroelectronics/stm32f4xx-hal-driver/blob/v1.8.3/Src/stm32f4xx_hal_uart.c) 或已核对接口的兼容版本。

```c
#include "stm32f4_hal.h"
static udr_f4 link1;

/* During setup, with a quiet peer:
 * if (!prepare_rx() || !udr_f4_bind(&link1, &huart1, &rx, ring) ||
 *     !udr_f4_start(&link1)) { ... stop and handle failed startup ... }
 */

void HAL_UARTEx_RxEventCallback(UART_HandleTypeDef *uart, uint16_t size) {
    (void)size;
    udr_input result = udr_f4_event(&link1, uart);
    /* FreeRTOS: udr_os_notify(result). Bare metal: drain in main. */
    /* UDR_HALTED: schedule recovery in the main loop or supervisor. */
    (void)result;
}
void HAL_UART_ErrorCallback(UART_HandleTypeDef *uart) {
    udr_f4_error(&link1, uart);
    /* Schedule hardware cleanup and recovery outside the IRQ. */
}
```

启动前必须暂停发送端，保证 UART 已启用接收、RX DMA 空闲且未锁定。所用 HAL 版本的 [UART_Start_Receive_DMA](https://github.com/STMicroelectronics/stm32f4xx-hal-driver/blob/v1.8.3/Src/stm32f4xx_hal_uart.c#L3271) 没有传递底层 DMA 启动失败。仅凭 HAL 返回成功和 NDTR 等于环长，可能把旧计数误当成启动成功。适配器会复核 DMA 状态、流使能、循环和中断配置、源和目标地址、UART 接收及 DMA 请求、错误状态和实际 NDTR。复核失败时尝试同步中止。初次启动失败交由上层检查硬件并重新初始化。

合并到已有回调时保留其他句柄的处理。适配器用 `HAL_UARTEx_GetRxEventType` 映射事件、读取实时 NDTR，并在 IDLE 抢先而 DMA 边界仍挂起时等待边界回调。中断处理函数仍由项目调用 HAL。[HAL 的 DMA 中断处理](https://github.com/STMicroelectronics/stm32f4xx-hal-driver/blob/v1.8.3/Src/stm32f4xx_hal_dma.c#L746) 可能先报告 HT 或 TC，再把错误转给 UART。因此事件入口也检查 DMA 错误码和待处理的 TE、DME。重复报告同一故障时，原因计数表示观察次数，阻塞期间的多个报告合并成一次故障事件。未处理的设备报错和 DMA 停止必须由板级代码兜底。

在主循环或监督任务中，确认 HAL 错误及异步中止回调已结束、对端静默、无未清除的外设错误和挂起请求。只屏蔽相关接收回调并保持 HAL 时基有效，再尝试 `udr_f4_rearm(&link1)`。它调用同步停止和重新启动，检测重启后计数器。遇到 `HAL_BUSY` 时保持软件阻塞并消耗一次尝试。仅在返回 `UDR_RX_RUNNING` 后放行对端。中止失败或重试耗尽时由上层检查外设是否仍在运行，完成硬件清理。示例不驱动 TX，不能用同一错误回调推断独立 TX 的状态。

## 交叉编译示例

本次验证用 Zig 0.13.0、仓库中的 FreeRTOS V11.2.0 和以下外部头文件。头文件由使用者的本地工具链提供，主机测试不需要它们。

- [STM32F4xx HAL v1.8.3](https://github.com/STMicroelectronics/stm32f4xx-hal-driver/tree/v1.8.3/Inc)
- [CMSIS Device F4 v2.6.10](https://github.com/STMicroelectronics/cmsis-device-f4/tree/v2.6.10/Include)
- [CMSIS Core 5.9.0](https://github.com/ARM-software/CMSIS_5/tree/5.9.0/CMSIS/Core/Include)

下例在类 Unix 命令行设置工具链。把三个占位目录替换为本机头文件目录。若只构建 FreeRTOS 示例，去掉两个 HAL 选项即可。

```sh
export CC="zig cc -target thumb-freestanding-eabihf -mcpu=cortex_m4+vfp4d16sp -ffreestanding -nostdlib"
cmake -G Ninja -S firmware/examples -B build/port-arm \
  -DCMAKE_SYSTEM_NAME=Generic -DUDR_HOST=OFF -DUDR_FREERTOS=ON \
  -DUDR_HAL=ON "-DUDR_HAL_INCLUDE_DIRS=/path/hal/Inc;/path/device/Include;/path/core/Include"
cmake --build build/port-arm
```

上述两项产出 Cortex-M4 目标文件。项目中 HAL 对接仅通过原厂头文件编译及主机模拟，FreeRTOS 适配示例通过目标文件编译。具体板级引脚、中断顺序、时钟及错误恢复时机需要结合目标应用实测。
