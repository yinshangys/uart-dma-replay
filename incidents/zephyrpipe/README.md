# Zephyr #121235 第 7 节 · 关掉再打开，为什么还会读到上一轮的字节

[问题原帖](https://github.com/zephyrproject-rtos/zephyr/issues/121235) · [交互回放](../../incidents.html#zephyrpipe) · [主机结果](result.json) · [测试桩](probe.c)

原帖第 7 节报告了一个独立现象。异步串口硬件流控后端在 Modem Pipe 关闭后保留旧的接收队列。重新打开同一条管道，应用可能先读到上次未读的数据。这里仅复现这一现象。原帖关于 NXP LPUART 窗口位置、FIFO 与线路错误的内容不在实验范围内。

后续验证见 [v2.9 关停实验](LIFECYCLE.md) 和 [交互对照](../../modem-pipe.html)。本页的候选保留 v2.8 实现。若接收因四个块全满而自动停止，打开前的清理可能根本没有机会执行。

## 三个字节即可区分两种残留

主机先送入 `OLD`，应用决定读走几个字节。等正常关闭完成，验证关闭时读取返回 0，再打开同一实例并只送入 `NEW`。这些字符串是测试输入。下表列出重新打开后读到的完整字节流。

| 关闭前读走 | 主线 | 直接清队列 | 取出队列并逐项释放 | 本地候选 |
| --- | --- | --- | --- | --- |
| 0 B | OLDNEW | NEW¹ | NEW | NEW |
| 1 B，即 O | LDNEW | LDNEW | LDNEW | NEW |
| 3 B，即 OLD | NEW | NEW | NEW | NEW |

¹ 只清队列后，这个例子有一块缓冲区在第二次读完并关闭后仍未归还。接收事件持有引用，直接移除描述符会丢掉释放引用的机会。

当应用先读走 O，[读取函数](https://github.com/zephyrproject-rtos/zephyr/blob/07b01d988b3305130c107e677edb4671d2c52e7a/subsys/modem/backends/modem_backend_uart_async_hwfc.c#L325-L373)已经把描述符从队列取到了 `async.rx_event`。这时队列空了，当前事件仍有 2 字节可读。只处理队列就会留下 LD。再把同一块上的两段接收分开上报，可以让当前事件和排队事件同时引用一块内存，释放时必须按事件计数。

## 正常关闭和再次打开

- [接收事件](https://github.com/zephyrproject-rtos/zephyr/blob/07b01d988b3305130c107e677edb4671d2c52e7a/subsys/modem/backends/modem_backend_uart_async_hwfc.c#L171-L190)到达时，后端给对应的缓冲区增加一次引用，然后把数据区间加入队列。驱动交还缓冲区只释放驱动持有的引用。
- [关闭函数](https://github.com/zephyrproject-rtos/zephyr/blob/07b01d988b3305130c107e677edb4671d2c52e7a/subsys/modem/backends/modem_backend_uart_async_hwfc.c#L375-L402)会停止接收。[再次打开](https://github.com/zephyrproject-rtos/zephyr/blob/07b01d988b3305130c107e677edb4671d2c52e7a/subsys/modem/backends/modem_backend_uart_async_hwfc.c#L219-L257)时直接申请新缓冲区。若四块都还有未读事件，例如首轮送入 47 B、应用尚未读走任何字节，重新打开时申请失败，返回 `-ENOMEM`。
- 本地候选在重新申请前，先释放半读事件持有的引用并清空当前事件，再逐条取出队列事件、释放各自的引用。主线原样、直接清队列、只逐项释放队列三个对照都在同一处构造。后三种改动仅用于本地实验。

[Modem Pipe API](https://docs.zephyrproject.org/latest/doxygen/html/group__modem__pipe.html) 和[固定版本头文件](https://github.com/zephyrproject-rtos/zephyr/blob/07b01d988b3305130c107e677edb4671d2c52e7a/include/zephyr/modem/pipe.h#L202-L238)规定管道关闭时读取应返回 0，没有明确要求跨次打开如何处理旧数据。实验采用原帖提出的目标，即新一轮只交付这一轮的字节。[不启用硬件流控的相邻后端](https://github.com/zephyrproject-rtos/zephyr/blob/07b01d988b3305130c107e677edb4671d2c52e7a/subsys/modem/backends/modem_backend_uart_async.c#L163-L170)在打开时清空接收环，也采用这种行为。

## 复算条件

在项目根目录运行 `python -m incidents check` 重算归档。运行 `python -m incidents run` 校验并编译固定提交的四份上游输入。有完整缓存后可加 `--offline`。原始代码和生成的差异文件只保存在本地构建目录。详见[运行说明](../README.md)。

[提取器](__init__.py)执行 Zephyr 的管道打开、关闭、通知、读取逻辑以及硬件流控后端的 RX 事件、队列消费、缓冲区引用计数和恢复路径。跳过发送和统计路径。为兼容 C11，在一个后接声明的 case 标签后插入空语句。主机模拟内存块分配、队列、工作调度和 UART 回调。全部调用串行化，驱动先交还所有缓冲区，再执行关闭通知，应用随后才重新打开。未运行完整 RTOS 或硬件。

使用四块各 16 B 的内存，每块引用计数占 4 B、载荷占 12 B。首轮长度为 1 至 47 B，排除 12 的整数倍，使末块始终未满，避免引入自动停收。关闭前读取长度遍历 0 至首轮长度。对不超过两块且末块至少含 2 B 的输入，另测末块分成两次通知的情况。重开后每次最多读取 1、4 或 64 B，直至读空。

| 实现 | 总组数 | 重开失败 | 成功重开后读到旧字节 | 成功重开、读空再关闭后仍有引用 |
| --- | ---: | ---: | ---: | ---: |
| 主线 07b01d9 | 4,110 | 396 | 3,522 | 0 |
| 直接清队列 | 4,110 | 396 | 3,075 | 2,712 |
| 逐项释放队列 | 4,110 | 0 | 3,438 | 0 |
| 本地候选 | 4,110 | 0 | 0 | 0 |

表中最后两列可能重叠。各组独立初始化，数字反映选定输入组合的覆盖范围。独立预期根据字节区间和所属缓冲块重建。按首轮长度、首轮读走字节数、是否拆分通知、读取上限的升序，为每组拼接这四个输入和 `FIELDS` 所列八个观测量，均为小端 uint32，再附当次输出原始字节，逐项更新 SHA-256。

## 本地候选的边界

运行主机对照会在 `build/incidents/zephyrpipe/candidate.patch` 生成最小候选差异。清理发生在打开时，若硬件初始化随后失败，上一轮未读数据已舍弃。若应用希望关闭后继续保留数据，需要先决定 API 语义。并发读写、关闭后迟到的回调、连续重试以及真实设备电源切换仍需另行验证。

## English

This case tests section 7 of [Zephyr issue #121235](https://github.com/zephyrproject-rtos/zephyr/issues/121235). Send OLD, read O, close normally, reopen the same pipe, and send NEW. The pinned HWFC backend returns LDNEW. Its queue can already be empty because a partially consumed event is tracked separately. Discarding queued entries without releasing their references can also prevent reuse of a buffer.

The local candidate releases both sources of references before allocating a new buffer. It follows a fresh-session policy. The public API does not specify how unread data should survive reopening. All callbacks and work run in a deterministic serial order. This experiment does not address the separate NXP DMA observations in the issue.
