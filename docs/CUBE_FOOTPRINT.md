# STM32F103C8 接收示例的资源核算

本次实测把向量表、程序和数据一起装入 20 KiB SRAM。**写入片上 Flash 的字节数为 0。** 若按常规固件的初始化内容计，向量、代码、常量和初始数据合计 12,008 B。这个数用于比较同一构建配置的开销，最终产品须按自身的启动文件、链接脚本和任务配置重新链接。

## 离线复核

在仓库根目录运行，使用 Zig 0.13.0 与已准备好的 [SDK](../bench/f103/cube/sdk.py)。若已有 `build/cube-sdk` 缓存，只需最后一行。将 `--sdk` 指向自己的缓存目录也可以。

```sh
python -m bench.f103.cube.sdk --fetch
python -m bench.f103.cube.footprint --sdk build/cube-sdk --zig zig
```

只有第一行按需联网下载公开依赖。第二行只读本地源码和 SDK，输出 JSON，不连接串口或调试器，不写入开发板。

[核算脚本](../bench/f103/cube/footprint.py) 在临时目录使用 Cortex-M3、`-Oz`、LTO 和[原 SRAM 布局](../bench/f103/cube/cube.ld)重链接。为取得符号表，将 `-g0` 换成 `-gline-tables-only`。先提取可装载段，核对长度、[冻结镜像 SHA-256](../bench/f103/cube/image.json)、BSS 及主栈保留区，任一不符即停止。另编一个只有 `sizeof` 常量的 ARM 目标文件，直接读取其中的字节数，对照 ELF 数据符号。所有临时产物退出后清除，整个过程不生成 Flash 烧录文件。

## 整体布局

| SRAM 用途 | 地址起点 | 字节数 |
| --- | --- | ---: |
| 异常向量表 | `0x20000000` | 216 |
| 代码、只读常量及段内对齐 | `0x200000D8` | 11,784 |
| 已初始化数据 | `0x20002EE0` | 8 |
| 零初始化数据 BSS | `0x20002EE8` | 4,160 |
| MSP 主栈保留区 | `0x20003F28` | 4,024 |
| 本次实验配置 | `0x20004EE0` | 32 |
| 实验结果 | `0x20004F00` | 256 |
| 合计 | | **20,480** |

- 初始化载荷为 **12,008 B**，取前三行之和。链接目标是 SRAM，未测生产版 Flash 布局或启动时长。
- 数据段与 BSS 合计 **4,168 B**，包含两个静态任务的栈。初始化数据 8 B 在上述两个口径中都会出现，计算 SRAM 总用量时只计一次。
- MSP 的 4,024 B 是代码和静态对象之后留给启动与异常处理的地址空间。它与 FreeRTOS 任务栈分开，不能据此判断主栈实际峰值。结果区和配置区仅用于采集。

## 数据段与 BSS 拆分

| 分组 | 内容 | 字节数 |
| --- | --- | ---: |
| `udr_receiver` | 适配器、回调、句柄指针、任务控制块和栈 | 3,168 |
| HAL 句柄 | UART 80 B、DMA 72 B | 152 |
| 实验变量 | 验证参数、计数器和计时状态 | 32 |
| FreeRTOS 空闲任务 | 任务控制块 72 B、栈 512 B | 584 |
| 其余内核状态及对齐 | 由总量减去以上四项 | 232 |
| 合计 | | **4,168** |

接收器对象内部的 3,168 B 可继续拆开，不再重复计入上表。

| 组成 | 字节数 |
| --- | ---: |
| `udr_port`，含队列控制、解码器和统计 | 244 |
| DMA 环形缓冲区 | 128 |
| FIFO，512 个带标记的 16 位槽 | 1,024 |
| 取数快照，64 个 16 位槽 | 128 |
| UART 和任务引用、阻塞标记 | 12 |
| **上述五项组成的 `udr_cube` 小计** | **1,536** |
| 外层回调表及句柄引用 | 24 |
| 接收任务控制块 | 72 |
| 接收任务栈，384 个 32 位字 | 1,536 |
| **接收器对象合计** | **3,168** |

若目标工程已有 HAL 句柄、空闲任务或自有接收任务，请按实际复用情况核算新增资源。单独移植 C11 核心时，可参考[独立核心对照](FOOTPRINT.md)。

## 代码符号举例

链接后 `consume` 占 2,104 B，`irq` 占 1,220 B，`HAL_UARTEx_RxEventCallback` 占 988 B，`xTaskCreateStatic` 占 550 B，`vTaskStartScheduler` 占 524 B。这些是同一 ELF 内的部分符号。编译器已经跨模块内联函数，不能把符号大小直接作为移除某项功能可节省的字节数。两个接收策略同时链接在镜像中，两者共用接收器对象。

## English summary

The F103 harness runs entirely in SRAM. The 12,008-byte initialization payload includes the vectors, linked code, constants and 8 bytes of initialized data. No Flash is programmed. Static data and BSS total 4,168 bytes, including the 3,168-byte receiver object with its own task stack. The 4,024-byte MSP reservation and the 288-byte configuration and results area are separate. Use the second command above with a local SDK to verify the image hash, inspect linked symbols and cross-check target ABI sizes. These numbers describe this instrumented test image. Re-link the intended application to measure deployment requirements.
