# STM32F103C8 · HAL ReceiveToIdle + FreeRTOS · v2.3

**8 帧输入，能不能收到 12 帧，而且每帧 CRC 都正确？** 在下面的受控覆盖中，按 HAL `Size` 推进的游标重复读到了旧帧。检查路径报告一次数据缺口（gap），重新同步后交付最后两帧。

## 离线复核 · Verify offline

从仓库根目录运行。Python 3.10+，无需开发板、SDK 或第三方包。第二条另存逐次结果与长流统计。

```sh
python lab.py check cube
python -m bench.f103.cube.check --out build/comparison.json
```

[检查器](check.py)核对[归档](data/)摘要、镜像和 SWD 读回、发送字节与主机记录、OpenOCD 日志及 256 B 报告。可按[用例名](cases.py)单独检查，例如 `python -m bench.f103.cube.check --case bench/f103/cube/data/checked-hold-1000000-r1`。

## 56 次常规接收 · Normal traffic

同一 SRAM 镜像、64 MHz Cortex-M3、USART1 8N1、DMA1 通道 5 的 128 B 循环缓冲。两条路径共用 HAL、512 槽 FIFO、FreeRTOS 11.2.0 [接收任务](../../../firmware/integration/receiver.c)与 COBS/CRC16 解码器。

- `cursor` 把 HAL 回调的 `Size` 当作结束位置，按环长取差值。
- `checked` 通过[适配器](../../../firmware/integration/cube_rx.c)核对回调类型、实时 NDTR 和待处理的半传输或全传输标志，拒收无法判定的区间。

两种速率 × 两条路径，每组 11 个功能用例加 3 次 32 KiB 长流。功能用例覆盖 30 B 尾包、63/64/65 B、127/128/129 B、分段、固定种子随机输入、正常帧与损坏帧。合计 **400,732 B、12,532 帧有效**。四次 `damaged` 各检出一次 CRC 错误和一次格式错误。

| 波特率 Bd | 路径 | 接收占比中位数（范围） | 周期/B 中位数 | 单次 IRQ 最大值 |
| ---: | --- | ---: | ---: | ---: |
| 115,200 | checked | 2.8735%（2.8728–2.8737%） | 159.04 | 34.72 µs |
| 115,200 | cursor | 2.8090%（2.8049–2.8091%） | 155.47 | 31.17 µs |
| 1,000,000 | checked | 22.5193%（22.5184–22.5247%） | 159.31 | 34.81 µs |
| 1,000,000 | cursor | 22.0125%（22.0087–22.0133%） | 155.71 | 31.23 µs |

表中只统计 `stream32k`，每行 3 次，每次 1,024 帧 × 32 B。DWT 占比为 `100 × (irq_cycles + task_cycles) / cycles`。分母从首次接纳数据的 IRQ 入口计至任务处理完成。每字节周期数使用同一分子除以 32,768 B，IRQ 时长按 64 MHz 换算。分子统计 UART/DMA 中断处理和接收任务运行区间，从任务时间扣除嵌套的 UART、DMA 和 SysTick 处理。包含搬运、解析、校验与测量开销，未完整覆盖异常进出、上下文切换及其他系统工作。1 MBd 时两条路径的中位数相差约 **0.51 个百分点**。

## 12 次受控覆盖 · Controlled overwrite

独立的 `--hold` 镜像按两种速率、两条路径各跑 3 次，排除在上表之外。主机发送序号 0 至 7 的 8 个有效帧，先发 160 B，暂停 120 ms，再发 96 B。启动接收后用 PRIMASK 屏蔽中断，DMA 仍在运行。收到 160 B 时已有 32 B 被覆盖。解除屏蔽前记录 NDTR=96、HT/TC 同时挂起、UART IDLE 和环缓冲指纹。

同优先级的 DMA 与 USART 在本次实测中先后触发 **HT → IDLE → TC**，对应 `Size` 为 64、32、128。游标按 128 取模依次前进 64、96、96 B，仅这三次就读取了 256 B。后续事件为 HT → TC → IDLE。两条路径各 6 次均得到下列结果。

| 路径 | 入队字节 | 交付序号 | 观察 |
| --- | ---: | --- | --- |
| cursor | 384 | `4 1 2 3 4 1 2 3 4 5 6 7` | 12 帧 CRC 全对，重复和乱序仍然存在 |
| checked | 96 | `6 7` | 两次拒收合并为一次 gap，跳过 #5 至帧分隔符后恢复 |

预跑曾按假定的回调顺序提前停止。正式镜像记录实际事件顺序，等第二次 TC 且已入队字节全部处理后再停止。这个实验验证已知覆盖后的行为，无法估计日常丢包概率，也没有还原已被覆盖的数据。其他 HAL 版本和中断优先级可能改变回调顺序。

## 构建与采集 · Build and capture

使用 Zig 0.13.0。仅 `--fetch` 会联网补齐缺失的 SDK 文件，按固定版本和 SHA-256 校验。已有 `build/cube-sdk` 缓存可省略 `--fetch`。最后两条只预览，分别核对[常规镜像](image.json)和[故障镜像](hold.json)。另见[资源核算](../../../docs/CUBE_FOOTPRINT.md)。

```sh
python -m bench.f103.cube.sdk --fetch
python -m bench.f103.cube.build --zig zig
python -m bench.f103.cube.build --zig zig --hold
python -m bench.f103.cube.capture checked-tail30-115200-r1
python -m bench.f103.cube.capture cursor-hold-1000000-r1
```

实采使用 Windows PowerShell、OpenOCD、ST-Link SWD 和 STM32F103C8T6。CH340 仅接 **3.3 V 逻辑 TXD → PA10、GND → GND**，保持 PA10 单一驱动。将示例 COM6 换成已确认的端口，使用新的用例目录。执行会复位目标、覆盖 SRAM，在接收就绪后发送，正常结束时复位运行原程序。全程不烧写 Flash。

```powershell
python -m bench.f103.cube.capture checked-tail30-115200-r1 --execute --f103c8 --port COM6 --out build/new-cube
python -m bench.f103.cube.check --case build/new-cube/checked-tail30-115200-r1
```

## English summary

Run the first two commands from the repository root with Python 3.10+ to verify all 68 captures offline and export JSON. The timing table uses only the 32 KiB streams from 56 normal runs. Each row gives the median and range of DWT receive time, median cycles per byte and worst IRQ duration across three trials. The interval starts at the first IRQ admitting data and ends when the task finishes. Task time excludes nested UART, DMA and SysTick handlers. The figures include payload checks and instrumentation and cover only the measured receive path.

The separate 12-run test masks interrupts with PRIMASK while DMA overwrites 32 unread bytes. After HT → IDLE → TC, the Size cursor delivers 12 CRC-valid frames from eight inputs. The checked receiver reports one gap, discards frame 5 to resynchronize and delivers 6 and 7. This forced schedule measures neither ordinary loss probability nor recovery of overwritten bytes.

Build with Zig 0.13.0. Only `sdk --fetch` needs network access. Capture defaults to preview. On Windows, use ST-Link over SWD and connect only the 3.3 V UART TXD to PA10 and common ground. Replace COM6 with the verified port. Execution resets the board and overwrites SRAM, leaving Flash intact.
