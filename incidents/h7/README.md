# STM32H7 #120 · 500 字节为什么会报成 2,048

[问题原帖](https://github.com/STMicroelectronics/stm32h7xx-hal-driver/issues/120) · [交互回放](../../incidents.html#h7) · [运行结果](result.json) · [主机外设模型](probe.c)

原报告使用 UART9、2,048 字节缓冲区和普通 DMA。线路约每 500 字节空闲一次。报告者在 IDLE 回调中看到整个缓冲区的长度，并贴出了停止 DMA 期间进入完成中断的调用栈。起初报告的是 STM32CubeH7 1.13.0，后来[报告者复核了 HAL 1.11.7](https://github.com/STMicroelectronics/stm32h7xx-hal-driver/issues/120#issuecomment-7478757630)。

## 哪一次写操作改变了长度

在主机设置 2,048 个单字节传输，500 个完成，1,548 个剩余。只处理已进入 IDLE 中断后的正常路径。

| 步骤 | 执行路径 | 共享计数 RxXferCount |
| --- | --- | ---: |
| 1 | [UART 读取 NDTR](https://github.com/STMicroelectronics/stm32h7xx-hal-driver/blob/65e5c7e40456f4d76d79f972738a16cb3a17762c/Src/stm32h7xx_hal_uart.c#L2381-L2406)，切换到标准接收，调用 HAL_DMA_Abort | 1,548 |
| 2 | [停止数据流](https://github.com/STMicroelectronics/stm32h7xx-hal-driver/blob/65e5c7e40456f4d76d79f972738a16cb3a17762c/Src/stm32h7xx_hal_dma.c#L805-L813)，完成中断此时仍启用 | 1,548 |
| 3 | 在该处注入完成标志，允许抢占，[DMA 中断分派](https://github.com/STMicroelectronics/stm32h7xx-hal-driver/blob/65e5c7e40456f4d76d79f972738a16cb3a17762c/Src/stm32h7xx_hal_dma.c#L1308-L1385)调用 [UART_DMAReceiveCplt](https://github.com/STMicroelectronics/stm32h7xx-hal-driver/blob/65e5c7e40456f4d76d79f972738a16cb3a17762c/Src/stm32h7xx_hal_uart.c#L3717-L3783) | 0 |
| 4 | UART 恢复执行，[根据当前计数算出 Size](https://github.com/STMicroelectronics/stm32h7xx-hal-driver/blob/65e5c7e40456f4d76d79f972738a16cb3a17762c/Src/stm32h7xx_hal_uart.c#L2411-L2419) | 0 |

因此 IDLE 回调报告 2,048 − 0 = 2,048。主机还观测到一次普通接收完成回调。这个额外调用是本实验的观测，原帖没有给出应用消费的数据量。若只检查最后一次长度，就会漏掉这个副作用。

## 交叉编译对照

保留相同的普通 DMA、接收长度和测试桩。表中各项为上报长度，单位为字节。两行混合编译仅用于隔离变量，不用于给板子装载固件。

| UART 源文件 | DMA 源文件 | 不注入完成标志 | 延后处理 | 停止瞬间允许抢占 |
| --- | --- | ---: | ---: | ---: |
| 1.11.7 | 1.11.7 | 500 | 500 | 2,048 |
| 1.11.5 | 1.11.5 | 500 | 500 | 500 |
| 1.11.7 | 1.11.5 | 500 | 500 | 500 |
| 1.11.5 | 1.11.7 | 500 | 500 | 2,048 |

[1.11.5 的停止顺序](https://github.com/STMicroelectronics/stm32h7xx-hal-driver/blob/57ed86b4c358e2333a71fd895b17f1ccdb68739e/Src/stm32h7xx_hal_dma.c#L808-L832)先屏蔽完成中断，随后关闭数据流。1.11.7 先关闭数据流。两版在此处的 UART IDLE 分支相同。延后处理时，停止流程已清除标志，分派器不会调用完成回调。仅凭一个正确的 Size，无法区分没有出现完成标志和延后处理两种情况。

## 复核范围

使用 2,048 和 100 两种容量，遍历每个非空、未满的长度。100 字节容量和 24 字节示例来自维护者对照。四对源码 × 三种调度 × (2,047 + 99) 个长度，共 25,752 次主机调用。每次独立初始化，假定更早的中断都已处理完毕。每行结果保留一个详细示例、两项异常计数和全扫描摘要。

摘要按实际长度从小到大计算。每条记录依次写入 9 个小端无符号 32 位数，分别为输入长度、停止次数、停止前共享计数、停止时完成中断开关、嵌套次数、返回时共享计数、普通完成回调次数、IDLE 回调次数、上报长度。拼接后取 SHA-256。离线检查根据独立预期逐条重算。扫描覆盖人为指定的顺序，不估计设备上的出现概率。

[提取器](__init__.py) 校验四个固定版本文件，复用项目已有 HAL 提取逻辑，编译完整 HAL_DMA_Abort 和 UART_DMAReceiveCplt、DMA 中断的 TC 分支及 UART IDLE 的 DMA 分支。停止时机和外设标志由测试桩注入。它没有模拟总线周期、NVIC 时延或真实 DMA 的电气行为，也没有直接改写共享计数。该结果验证了原调用栈在指定条件下足以产生症状。实际板子是否进入这个窗口，仍需中断时序证据。

## English

The [report](https://github.com/STMicroelectronics/stm32h7xx-hal-driver/issues/120) includes a stack trace in which DMA completion preempts a normal-mode UART IDLE handler during abort. The host injects that schedule and uses a representative 500-byte burst. In HAL 1.11.7, the completion path clears the shared remaining count, calls the ordinary RX completion callback once and leaves IDLE to report 2,048. Deferring service until abort clears the flags gives 500. The 1.11.5 control masks transfer interrupts before disabling the stream.

The two mixed builds isolate the DMA source change. They are experimental controls only. A sweep over all partial lengths for capacities 100 and 2,048 uses three scheduling policies and four source pairs. These results test callback behavior conditional on the injected event. They measure neither hardware timing nor application data loss. See the [runner](../README.md#english) for offline and native commands.
