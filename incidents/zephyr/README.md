# Zephyr #68313 · 缓冲区还给驱动了，为什么 Shell 仍然没有响应

[问题记录](https://github.com/zephyrproject-rtos/zephyr/issues/68313) · [已合入的修复 #69038](https://github.com/zephyrproject-rtos/zephyr/pull/69038) · [交互回放](../../incidents.html#zephyr) · [主机结果](result.json)

报告者在 STM32 上运行 Zephyr 异步串口 Shell。高优先级任务让 Shell 来不及处理输入，接收缓冲区耗尽。Shell 后来归还了缓冲区，却再也收不到字符。问题记录给出了相关调用路径。下面的容量、载荷和消费时机由测试程序构造。

## 把接收停止和字节交付分开看

使用四块缓冲区，每块可装 8 字节。DMA 写满前三块，开始使用第四块，并向 Shell 请求下一块。Shell 暂时没有空闲缓冲区，记下一次未完成的请求。两个版本都能逐字节读对前 32 字节。

| 驱动与消费时机 | 首次补交结果 | RX 停止次数 | Shell 重启次数 | 后续 7 B 实际读出 |
| --- | --- | ---: | ---: | ---: |
| 修复前，第四块写满并停止后再读 | 0 | 1 | 0 | 0 B |
| 修复后，第四块写满并停止后再读 | −EACCES | 1 | 1 | 7 B |
| 修复前，第三块写满后立即读 | 0 | 0 | 0 | 7 B |
| 修复后，第三块写满后立即读 | 0 | 0 | 0 | 7 B |

延后读时，第四块写满后仍没有下一块。[DMA 接收完成回调](https://github.com/zephyrproject-rtos/zephyr/blob/2f04a8c91edc41d25d52a1d0f72c20ebd2c068a1/drivers/serial/uart_stm32.c#L1467-L1498)安排一个时钟节拍后执行超时处理。测试程序随即调度这个处理函数，驱动关闭 RX。Shell 开始读第二块时，[缓冲管理器](https://github.com/zephyrproject-rtos/zephyr/blob/2f04a8c91edc41d25d52a1d0f72c20ebd2c068a1/drivers/serial/uart_async_rx.c)回收已读完且已释放的第一块。这时才有缓冲区可以补交。

[旧驱动](https://github.com/zephyrproject-rtos/zephyr/blob/2f04a8c91edc41d25d52a1d0f72c20ebd2c068a1/drivers/serial/uart_stm32.c#L1683-L1693)把缓冲区挂在下一块的位置并返回成功。[Shell 的读取函数](https://github.com/zephyrproject-rtos/zephyr/blob/2f04a8c91edc41d25d52a1d0f72c20ebd2c068a1/subsys/shell/backends/shell_uart.c#L435-L482)只有收到 `-EACCES` 才会重启接收。[修复后的驱动](https://github.com/zephyrproject-rtos/zephyr/blob/4affeaab2098270522303da2f52f32836503e8ba/drivers/serial/uart_stm32.c#L1683-L1706)在 RX 关闭时返回这个错误，让原有 Shell 自行恢复。

## 如何复核

在项目根目录执行 `python -m incidents check` 重算归档预期。执行 `python -m incidents run` 获取固定源文件并编译对照，已有完整缓存时可以使用 `--offline`。详见[运行说明](../README.md)。

- [提取器](__init__.py)校验五个输入。对照两版 STM32 驱动，固定同一份 Shell 后端、异步缓冲管理器及其头文件。两份驱动去掉响应函数后必须完全相同。接收启动和切换缓冲区时，两处硬件地址转换扩宽到主机指针宽度，避免截断。驱动返回值和 Shell 恢复逻辑都来自上游。
- [测试桩](probe.c)在单线程内模拟设备、DMA 计数与工作调度，按驱动接收使能状态决定能否向活动缓冲区写入。每次读走的数据都和生成序列逐字节比较。没有运行完整 RTOS、串口硬件和真实系统负载。这里测量的是指定顺序下能否恢复，不估计实板触发频率。
- 两个版本各测 4 块和 8 块两种配置，每块有效容量从 2 到 252 字节，另有 3 字节管理信息。每种容量枚举所有非空未满的后续短包。每组 31,626 次，两种消费时机共 253,008 次。旧驱动延后读时，63,252 次均未交付后续短包。其他组合均交付完整。每行摘要按容量及后续长度升序，拼接九个小端 uint32 字段后计算 SHA-256。前两字段为容量、后续长度，随后七字段与 `sample` 顺序一致。
- 另做 502 次重复补交对照。已有下一块时再次补交较短的缓冲区，旧版 251 次均替换掉原缓冲区。新版均返回 `-EBUSY` 并保留原地址与长度。该对照独立于 Shell 故障复现。

## English

This host probe reproduces the delayed refill in [Zephyr issue #68313](https://github.com/zephyrproject-rtos/zephyr/issues/68313). Both drivers deliver the entire first burst. After the buffer pool runs dry, the old driver silently accepts a late buffer while RX is off. The merged change returns `-EACCES`, so the unchanged shell restarts reception and receives the next burst. If the shell drains the pool one buffer earlier, both versions continue receiving.

The test runs extracted driver functions, the asynchronous RX helper and the shell backend with simulated hardware and serialized scheduling. Buffer sizes and traffic are synthetic. The results establish control flow for this order of events, not board timing. A separate test checks whether a second response overwrites an already queued buffer.
