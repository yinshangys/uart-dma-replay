# STM32 HAL + FreeRTOS 接入指南

[English guide](#english-guide) · [C11 核心](../firmware/udr_port.h) · [板级适配](../firmware/integration/cube_rx.c) · [接收任务](../firmware/integration/receiver.c) · [最小应用](../firmware/integration/demo.c)

本例将一个 USART1 接收通道交给一个静态 FreeRTOS 任务。中断负责搬运和通知，任务负责解析、交付与恢复。已有裸机项目或需要其他 UART 的项目可以从 [C11 核心示例](../firmware/examples/README.md) 开始。

## 1. 选择通道并配置 CubeMX

| 工程设备宏 | USART1 默认 RX | 专用 DMA | 中断入口 |
| --- | --- | --- | --- |
| `STM32F103xB` | PA10 | DMA1 Channel 5 | `DMA1_Channel5_IRQHandler` 和 `USART1_IRQHandler` |
| `STM32F407xx` | PA10 | DMA2 Stream 2，Channel 4 | `DMA2_Stream2_IRQHandler` 和 `USART1_IRQHandler` |

- 使用支持 `HAL_UARTEx_ReceiveToIdle_DMA` 和 `HAL_UARTEx_GetRxEventType` 的 STM32Cube HAL。启用 USART1 接收、8N1，首次建议 115200 Bd。使用专用 RX 句柄，同一串口不运行异步 TX。不要把程序接到已由板载转换器驱动的 RX 网线上。
- 配置循环 DMA，外设到内存，两端按字节，外设地址固定，内存递增。F407 选择直接模式，关闭 FIFO 和双缓冲。保留 HT、TC、错误中断以及 UART 全局中断。Cube 生成的处理程序继续调用 `HAL_DMA_IRQHandler` 和 `HAL_UART_IRQHandler`，核对 `huart1.hdmarx` 与 DMA 的 `Parent` 已双向关联。
- 两个 IRQ 使用相同的抢占优先级。以 4 个优先级位为例，选择 `NVIC_PRIORITYGROUP_4`，若 `configMAX_SYSCALL_INTERRUPT_PRIORITY=0x50`，则 CubeMX 两处都填逻辑优先级 6、子优先级 0。确认其他使用 FromISR 接口的中断也满足内核要求。不要把移位后的 0x60 填进 CubeMX。
- FreeRTOS 启用 `configSUPPORT_STATIC_ALLOCATION`、`configUSE_TASK_NOTIFICATIONS`、`INCLUDE_xTaskGetCurrentTaskHandle` 和 `INCLUDE_vTaskSuspend`。示例任务优先级为 2，`configMAX_PRIORITIES` 至少为 3。通知槽 0 只供接收任务内部使用。工具链须支持 C11 和无锁 32 位原子操作。
- 结构体放在零初始化、DMA 可达的普通 SRAM。F407 避免 CCM。预留 128 B DMA 环、512 个双字节槽、128 B 消费快照、384 个栈字和控制块。实际总量用 `sizeof(udr_receiver)` 检查，结合任务栈余量验证业务回调。

## 2. 最小应用

将 `firmware` 和 `firmware/integration` 加入头文件路径，只编译 `cube_rx.c`、`receiver.c` 和 `demo.c`。不要把 `test/`、旧版示例或上板实验程序加入目标。使用 CMake 3.18 及以上时也可在已有 Cube 目标后添加下列内容。

~~~cmake
include(firmware/integration/attach.cmake)
udr_add_receiver(${CMAKE_PROJECT_NAME})
target_sources(${CMAKE_PROJECT_NAME} PRIVATE firmware/integration/demo.c)
~~~

在 `main.c` 增加 `#include "demo.h"`。Cube 完成 DMA、UART 初始化后，在创建任务的位置调用一次。使用 CMSIS-RTOS 包装层时放在 `osKernelInitialize()` 之后、`osKernelStart()` 之前。纯 FreeRTOS 放在 `vTaskStartScheduler()` 前。

~~~c
if (!udr_demo_create(&huart1)) {
    Error_Handler();
}
~~~

任务创建成功后，等待调试器中 `udr_monitor.ready == 1` 再发送。启动阶段需保持发送端静默。若已实现 HAL 全局回调，把 [demo.c](../firmware/integration/demo.c) 中两处转发逻辑合入已有分发器，只保留一套入口。不要重复启动 `ReceiveToIdle`，不要在回调内停 DMA、手动读取 DR 或打印日志。

使用已确认 3.3 V TTL 的 USB 转串口模块，断电后 TXD 接 PA10，GND 接 GND，VCC 和 RXD 留空，保留原供电。以下示例仅向指定端口发数据，替换 COM6 后再执行。板端结果需另行核对。

~~~sh
python -m bench.f103.external.stream send --port COM6 --baud 115200 --nbytes 4096
~~~

此命令使用通用的 COBS 帧格式。一次干净启动后，预期观察到 `frames=128`、`last_seq=127`、`payload_bytes=3072`。主机写入成功只表示本地串口发送完成。调试器变量用于观察，其他任务共享数据时另用队列或同步快照。当前两线示例无法让主机暂停，发生硬件故障时设置 `stopped=1` 并挂起消费任务。此时先停止主机发送，由应用停止外设并重新初始化。不要在 DMA 正运行时清空接收对象。

## 3. 接入业务协议

替换示例时保留 [receiver.h](../firmware/integration/receiver.h) 和 [cube_rx.h](../firmware/integration/cube_rx.h)。应用提供静态 `udr_receiver rx` 与 `udr_receiver_io io`，调用 `udr_receiver_create(&rx, &huart1, &io, 2)`，转发同一对象的两个回调。调用者持有 `ctx` 及其引用的数据。

| 接口 | 执行位置与约束 |
| --- | --- |
| `io.pause(ctx)` | 启动和硬件恢复前，由任务调用。完成有时限的暂停握手，确认线路无在途数据后返回 1。无法确认时返回 0，进入停止处理。 |
| `io.resume(ctx)` | 启动、硬件计数和地址复核成功后才放行对端。 |
| `io.deliver(ctx, packet)` | 只对有效帧同步调用。使用 `packet->seq`、`length`、`data`，回调返回前复制需要保存的内容。不要递归消费或阻塞。 |
| `io.event(ctx, flags)` | 按位处理 `UDR_RX_DATA`、`UDR_RX_LOSS`、`UDR_RX_ERROR`。收到 `UDR_RX_STOPPED` 时安排板级停机与诊断。 |
| `udr_cube_event_isr(&rx.link, uart)` | 从 HAL RxEvent 转发。以实时 NDTR 为准，忽略 Size。IDLE 先到而 HT/TC 仍挂起时，由后续 DMA 回调连同尾部一起采样。 |
| `udr_cube_error_isr(&rx.link, uart)` | 从 HAL Error 转发。登记硬件故障、阻止新入队并通知任务。 |

默认协议为 COBS 编码的 `A5 | 序号 LE16 | 长度 | 0–48 B 载荷 | CRC LE16`，末尾追加零。CRC-16/CCITT-FALSE 覆盖未编码帧头和载荷。IDLE 用于交付短尾，分帧由协议完成。需要自定义解析器时使用底层 [udr_port_config.parse](../firmware/udr_port.h)，按 [已有示例](../firmware/examples/test_port.c) 处理断流后再处理当前字节。

### 已有接收任务时

仅使用 `cube_rx.c`，任务调用一次 `udr_cube_start`，之后循环调用 `udr_cube_service(rx, wait_ticks)`。已有积压时不睡眠，每批最多 64 B。返回 0 表示此次无事件，`UDR_RX_DATA` 表示取出了字节，可能尚无完整帧。其他任务调用返回 `UDR_RX_WRONG_TASK`。不要同时创建上面的静态接收任务。

收到错误时先确认对端静默、HAL 错误回调结束，再从同一任务调用 `udr_cube_recover`。它只屏蔽两条接收 IRQ，保留 HAL 时基。返回 `UDR_RX_RUNNING` 才恢复发送。`UDR_RX_BLOCKED` 等待后重试。`UDR_RX_LATCHED` 进入人工或上层恢复。-1 表示调用条件错误。尝试上限 3 次，包含第一次。启动失败或锁定后由应用负责外设清理。

队列满时整块拒收，HT/TC 次序矛盾时保守丢弃该窗口。恢复保留旧队列，将缺口原因附在下一枚新字节上。默认解码器丢弃到下一处分隔符，所以可能跳过重新同步的第一帧。需保证中断响应与复制早于覆盖，整圈丢标志无法仅凭 NDTR 识别。

统计只在静止或同步保护下读取。请区分下列计数。HT 与 TC 同时挂起时，HAL 可能先转发 HT，清除剩余标志后再转发 TC。首个回调会丢弃有歧义的窗口并更新位置。如果后续 TC 与更新后的预期不符，接收层会再次拒收。在两次回调之间没有新数据入队的情况下，结果如下。

| 统计 | 含义 | 本例 |
| --- | --- | --- |
| `port.input.window_gaps` | 因 DMA 窗口矛盾而拒绝的采样次数 | 增加 2 |
| `udr_monitor.loss_wakeups` | 消费任务观察到 `UDR_RX_LOSS` 的次数 | 同次 IRQ 通知合并，增加 1 |
| `port.output.gaps` | 消费者实际读到的断流标记数 | 下次有新数据入队并消费时增加 1，否则保持不变 |

这些值均无法换算为精确的丢失字节数。如果在 `deliver` 运行期间先拒收、再发生硬件错误，任务会在退避重试前取回待处理的通知。此时同一次 `event` 可同时包含 `UDR_RX_DATA | UDR_RX_LOSS | UDR_RX_ERROR`，应逐位检查。

## 4. 验证范围

从仓库根目录执行，所有命令均不访问硬件。

~~~sh
python -m unittest discover -s tests -p "test_integration*.py" -v
python firmware/integration/check_arm.py --zig zig
python firmware/integration/check_arm.py --zig zig --qemu qemu-system-arm
~~~

| 验证 | 本版本结果 |
| --- | --- |
| F103、F407 主机模型 | 运行实际适配器、消费任务和两线示例，覆盖 30/63/64/65 B、延迟与重复 IDLE、HT 后连续 TC 回调、合并通知、在交付时拒收并报错后退避重试、错误抢先、配置错误、旧计数、队列拒收、重试耗尽和错任务调用。HAL 和内核接口为替身。 |
| F103、F407 原厂头文件 | Zig 0.13.0 对 Cortex-M3、Cortex-M4 分别交叉编译 `cube_rx.c`、`receiver.c` 和 `demo.c`，共 6 个目标文件。HAL、CMSIS、FreeRTOS CM3 端口头的 23 项摘要见 [headers.json](../firmware/integration/headers.json)。 |
| QEMU 9.2.4 Cortex-M4 | 真实 FreeRTOS V11.2.0 内核，NVIC 软件触发，UART/DMA 为测试模型。7 次 IRQ、6 次任务服务、192 B、5 帧、1 个断流标记、1 次恢复。 |
| 实板范围 | [F103C8 实板](../bench/f103/cube/README.md)使用 ST UART/DMA HAL、FreeRTOS 任务和本接入层。时钟、启动与测试程序由实验固件提供。F407 实板仍为寄存器实验。 |

### 原厂头文件的独立编译

首次加 `--fetch` 仅下载缺少的公开依赖，默认保存在 `build/hal-headers`。以后去掉该选项即可离线编译。程序逐文件检查 SHA-256，使用独立目录内的已核验副本。预先准备的头文件也可通过 `--cache` 指定目录。另需 Zig 0.13.0。最后一项 `--qemu` 可省略。

~~~sh
python firmware/integration/check_headers.py --zig zig --fetch
python firmware/integration/check_headers.py --zig zig --qemu qemu-system-arm
~~~

直接使用本机 STM32Cube 目录时，给 `check_arm.py` 重复传入 `--f1-inc` 或 `--f4-inc`。分别指向驱动 Inc、设备 Include、CMSIS Core Include。F1 另加 FreeRTOS 的 `portable/GCC/ARM_CM3`，F4 使用随包端口。该检查针对模块头与目标文件，板级链接、启动文件和 CubeMX 中断配置需在实际工程中验证。

## English guide

### Bring-up

The receiver binds one USART1 RX channel to one FreeRTOS task. Select STM32F103xB with DMA1 Channel 5 or STM32F407xx with DMA2 Stream 2 Channel 4. Use PA10 with its default mapping, 8N1, circular peripheral-to-memory byte transfers and memory increment. Disable the F4 FIFO and double buffering. Keep HT, TC, UART IDLE and error interrupts enabled. Both generated IRQ handlers must call their HAL dispatchers. Verify the RX DMA and UART parent pointers. Reserve this handle for RX.

Use HAL headers offering `HAL_UARTEx_ReceiveToIdle_DMA` and `HAL_UARTEx_GetRxEventType`. Use C11 with lock-free 32-bit integer atomics. Give both IRQs equal preemption priority in the FreeRTOS syscall range. With four priority bits, no subpriority and a shifted syscall threshold of 0x50, logical priority 6 works for both. Keep the HAL tick running. Enable static allocation, task notifications, `INCLUDE_vTaskSuspend` and `INCLUDE_xTaskGetCurrentTaskHandle`. Reserve notification slot 0 for the consumer. Place the zero-initialized receiver in DMA-accessible SRAM outside F407 CCM. Budget 128 bytes for DMA, 512 two-byte slots, 128 bytes of scratch, 384 stack words and the control structures.

Add only `cube_rx.c`, `receiver.c` and optional `demo.c` from [integration](../firmware/integration/) and include both this directory and its parent. The CMake example above attaches them to an existing Cube project. Include `demo.h`, then call `udr_demo_create(&huart1)` after peripheral initialization and before starting the scheduler. Check its return value. Merge the two HAL callback bodies into any existing dispatchers. Do not restart DMA per callback. Wait for `udr_monitor.ready == 1` before sending. The 4096-byte command above should yield 128 valid frames, 3072 payload bytes and final sequence 127. The debug counters do not synchronize other tasks.

### Task and interrupt contract

- Replace the demo with a static `udr_receiver` and call `udr_receiver_create` once. The task copies its I/O configuration. Keep the context alive. Forward RxEvent and Error to `udr_cube_event_isr` and `udr_cube_error_isr` on the same link. The HAL owns flag acknowledgement. The driver samples live NDTR and defers IDLE to a pending DMA boundary.
- The owner task runs `pause`, `resume`, `deliver` and `event`. A successful pause must mean that the peer is quiet with no bytes in flight. A one-way USB cable offers no such handshake. The demo accepts a manually quiet startup and suspends the task on hardware errors. Handle terminal shutdown in the application. Never reset a live FIFO or authorize a blind restart.
- For a custom task, start once with `udr_cube_start`, then call `udr_cube_service` repeatedly. A call drains at most 64 bytes. Inspect the independent DATA, LOSS and ERROR bits. A notification can cover many events. Copy any retained payload before returning from `deliver`. Do not block the task or call the parser recursively.
- A rejection and hardware error may interrupt delivery. The owner collects pending LOSS bits before recovery waits, so DATA, LOSS and ERROR may appear in a single event. Test each bit independently.
- When the sender is quiet and HAL error handling has finished, call `udr_cube_recover` in the owner task. Resume on RUNNING, back off on BLOCKED and stop on LATCHED or misuse. The default limit is three attempts. Old queued bytes survive recovery. The first newly accepted byte carries the discontinuity. The default COBS decoder discards through a delimiter to regain framing.
- If HAL reports HT then TC in the same IRQ, both callbacks can reject a contradictory window. `port.input.window_gaps` counts rejected samples, so it can increase by two. The task can see a single LOSS notification. Consecutive rejections mark the next admitted byte only once. `port.output.gaps` increases on consumption of that byte. None of these counters measures lost bytes.
- RX latency and copy time must stay below the overwrite deadline. An identical NDTR can hide a full lap if the flags have been lost. Read statistics only with the relevant writers stopped or synchronized.

### Evidence

The offline commands above exercise both paths with native doubles. The QEMU MPS2 AN386 executable runs the real FreeRTOS V11.2.0 kernel, software-pended NVIC exceptions and a synthetic UART/DMA model. It verifies 7 interrupts, 6 service calls, 192 bytes, 5 frames, one gap and one recovery. The repeated `--f1-inc` and `--f4-inc` options provide local HAL/CMSIS header directories for independent object builds. F1 also needs FreeRTOS portable/GCC/ARM_CM3. Both chips passed this check. The optional `check_headers.py --fetch` command above downloads the missing headers pinned in `headers.json`. Later builds can use the verified cache completely offline. The [F103C8 board bench](../bench/f103/cube/README.md) runs this receiver, the ST UART/DMA HAL and the FreeRTOS task on silicon with custom startup and clock code. F407 physical captures use register-level firmware.
