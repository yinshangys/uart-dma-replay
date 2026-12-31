# STM32F103C8T6 板上复现

[交互对照](../../f103.html) · [板端代码](dma.c) · [串行位流发生器](bias.h) · [原始记录](data/) · [离线校验](check.py)

## 先看故障

每轮发两组相同的输入。每组 512 帧，帧号从 0 开始。每帧有 24 B 载荷，加上头部、CRC-16、COBS 编码及分隔符共 32 B，恰好填满 64 B DMA 环的一半。

正常组每半环进一次中断，收齐 512 帧。延迟组在 #256 开始前屏蔽可屏蔽中断，DMA 仍在工作。到 #257 的最后一个字节，半传输和全传输标志都已置位。固件记录 DMA1_ISR 掩码 0x60000、CNDTR5 回到 64、NVIC 的 IRQ15 挂起位 0x8000，三者一起证明两次边界共用一次待处理中断。

| 观测量 | 正常 | 延迟一圈 |
| --- | ---: | ---: |
| DMA 环写入且逐字节比对相符 | 16,384 B | 16,384 B |
| 仅半传输 / 仅全传输 / 两者同时挂起 | 256 / 256 / 0 | 255 / 255 / 1 |
| 接收组件接纳字节 | 16,384 | 16,320 |
| 组件标记缺口 | 0 | 1 |
| 解析器交付帧数 | 512 | 509 |
| 最后一帧 | #511 | #511 |

组件遇到合并标志，无法只靠写指针还原传输了几圈，保守放弃 #256、#257 的 64 B。#258 的字节进入解析器，解析器用其末尾的分隔符重新同步。回调核对其后的每个序号、每个载荷字节，第一帧是 #259。这样可以区分硬件已收到的字节、软件接受的字节和最后交付的帧。这里按已知输入及固件断言重建顺序，没有记录逐帧时间戳。

## 三条独立路径

| 档名 | 板上运行内容 | 每轮结果 |
| --- | --- | --- |
| core-r1 至 r3 | [原组件六组测试](core/README.md)，Cortex-M3 执行，软件生成事件 | 混合事件流 130,782 B，4,096 帧，0 缺口 |
| timer-r1 至 r3 | CPU 写 TIM2_CCR2 并产生 CC1 事件，DMA1 通道 5 从 CCR2 搬运到环，使用真实中断 | 两组共 32,768 B |
| uart-r1 至 r3 | TIM2 更新请求驱动 DMA1 通道 2 写 GPIOA_BSRR，USART1 从 PA10 采样，接收请求驱动 DMA1 通道 5 读 USART1_DR | 两组共 32,768 B，串口错误掩码 0 |

三条路径使用独立镜像。后两条复用同一套中断和 C11 接收组件。每次传输前先把目标槽写成待发字节的反码，等待硬件计数前进后再检查真实写入值。固件启用 DMA 半传输、全传输和传输错误中断，未使用串口 IDLE 中断。

**串口激励的边界**。PA10 保持输入，依次检查内部上拉、下拉、上拉后的电平。定时器每 69 个时钟节拍请求一次偏置切换，每个字节为 1 个起始位、8 个数据位、3 个高电平时隙。最后三个时隙包含停止位和空闲时间。 USART1 按 8N1 采样。两端均用标称 8 MHz 的板内时钟，对应约 115,942 Bd，目标档位为 115,200 Bd。此为本板上实测可用的测试激励，外接负载及引脚电容会影响边沿。PA9 和 USART1_TX 不参与。每字节之间留有软件处理间隙。此实验没有评估异步外部发送器、线缆、时钟偏差和持续吞吐率。

外设映射参考 ST [RM0008](https://www.st.com/resource/en/reference_manual/rm0008-stm32f101xx-stm32f102xx-stm32f103xx-stm32f105xx-and-stm32f107xx-advanced-armbased-32bit-mcus-stmicroelectronics.pdf) 的 GPIO 输入模式、DMA1 请求映射和 USART 章节。弱上下拉产生测试位流是本项目的实测方法。

## 无硬件复核

在仓库根目录使用 Python 3.10 或更高版本，以下命令只使用标准库。

~~~sh
python lab.py check f103
python -m bench.f103.check
python -m bench.f103.page
python -m unittest discover -s tests -p "test_f103*.py" -v
~~~

每次运行目录保留 8 KiB 的 firmware.bin、逐字节读回的 readback.bin、run.log 和 core.bin 或 dma.bin。校验器固定镜像摘要，逐字核对 OpenOCD 打印值、结果区内容、故障寄存器及复位后状态，独立重建两组环尾 64 B。日志中的工作区不足提示来自主动关闭 OpenOCD 的 SRAM 工作区，后面仍须有完整验证和回读。页面输出在 build/lab/f103.html。

## 重新编译

使用 Zig 0.13.0。预览只显示计划，不启动调试器。

~~~sh
python bench/f103/core/build.py --zig zig
python -m bench.f103.build timer --zig zig
python -m bench.f103.build uart --zig zig
python -m bench.f103.capture core-r1
python -m bench.f103.capture timer-r1
python -m bench.f103.capture uart-r1
~~~

实际采集只接受本版固定的三个镜像。更改固件后须单独审查新镜像、地址、引脚和摘要。core 使用前 8 KiB，结果位于 0x200018C0。两类外设镜像使用前 8 KiB 作为代码及数据，后接 4 KiB 栈，0x20003000 开始存放结果。timer 记录 384 B，uart 多出 64 B，分别记录引脚自检、位定时、DMA 源配置、USART 状态和位流计数。

## 连接实机

本版在 STM32F103C8T6 与 ST-Link V2 上验证。确认实物型号、允许复位并覆盖易失性 SRAM。仅在 PA10 断开外设和跳线时使用 uart 模式。设备 ID 0x410 不能唯一确定具体料号。命令会核对 Cortex-M3、设备 ID、64 KB 容量及启动映射，验证镜像后从 SRAM 运行，完成后复位并检查运行状态。不会写 Flash。若采集中途失联，先检查板卡状态和已保存的日志。

~~~sh
python -m bench.f103.capture core-r1 --execute --f103c8
python -m bench.f103.capture timer-r1 --execute --f103c8
python -m bench.f103.capture uart-r1 --execute --f103c8 --pa10-free
~~~

每次生成新目录，拒绝覆盖旧记录。可指定 --openocd 和 --out，轮号使用 r1 至 r3。采齐九轮后用 python -m bench.f103.check build/f103-runs 核对本机新记录。随包默认校验针对实测芯片修订号和 OpenOCD 输出格式，其他修订号或日志格式须独立确认。
