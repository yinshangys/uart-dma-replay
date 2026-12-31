# 在同一条管道上重复打开，哪些状态必须一起看

[交互回放](../../modem-pipe.html) · [原帖第 7 节](https://github.com/zephyrproject-rtos/zephyr/issues/121235) · [v2.8 双轮对照](README.md) · [原始观测](lifecycle.json) · [English](#english)

v2.8 比较的是正常关闭后第一次重开。这里把同一实例留在内存中，反复打开、收、读、关。再让接收器耗尽所有缓冲块，或在读取期间插入一次关闭。第 7 节描述了关停后重新读到旧字节。本页的耗尽、关停时机和连续重开是为验证候选方案增加的实验。

## 一字节的差别

四块内存每块 16 B，去掉引用计数后各容纳 12 B。首轮发送四个整块，一共 48 B。最后一个块没有后继块，按 [UART 异步接口的事件顺序](https://docs.zephyrproject.org/latest/doxygen/html/group__uart__async.html)交还缓冲区，再发出 UART_RX_DISABLED。主机在相同实例上调用同步关闭，运行可执行的关闭工作，并在固定等待窗口内检查结果。

| 首轮读走 | 原版关闭结果 | 紧接着调用 open | 有活跃接收缓冲块 | 再发 NEW |
| --- | --- | --- | --- | --- |
| 0 至 11 B | -EAGAIN | 返回 0 | 否 | 不发送 |
| 12 B | 成功 | 返回 0 | 是 | 先读到旧的 36 B，再读到 NEW |
| 48 B | 成功 | 返回 0 | 是 | 只读到 NEW |

首块读完前，读者还占着四块内存，恢复时没有空块。此时 [接收停用分支](https://github.com/zephyrproject-rtos/zephyr/blob/07b01d988b3305130c107e677edb4671d2c52e7a/subsys/modem/backends/modem_backend_uart_async_hwfc.c#L194-L217)已经设置恢复标记。[关闭函数](https://github.com/zephyrproject-rtos/zephyr/blob/07b01d988b3305130c107e677edb4671d2c52e7a/subsys/modem/backends/modem_backend_uart_async_hwfc.c#L375-L402)清除恢复标记后跳过停收请求。没有后续 UART 事件，关闭工作也就没有进入队列。此时 [管道仍保有 OPENED 位](https://github.com/zephyrproject-rtos/zephyr/blob/07b01d988b3305130c107e677edb4671d2c52e7a/subsys/modem/modem_pipe.c)，所以 open 可直接返回 0。v2.8 的清理逻辑位于后端 open，根本没有机会执行。

这里只在测试中用超时后的立即打开来观察状态。实际应用应明确处理关闭失败。[Modem Pipe API](https://docs.zephyrproject.org/latest/doxygen/html/group__modem__pipe.html) 规定关闭时读取返回 0，对重开是否保留上轮数据没有给出明确约定。本地选择每次打开只交付本轮数据。

## 关闭时机

| 固定调度 | 每种策略的组合数 | 比较结果 |
| --- | ---: | --- |
| 按顺序关闭 | 126 | 原版与 v2.8 均有 12 组在关闭后仍保有 OPENED，接收器已停 |
| 事件出队后、复制前暂停读者 | 66 | 原版与 v2.8 均可在读者返回前发出 CLOSED |
| 暂停恢复过程，再请求关闭 | 37 | 原版与 v2.8 先等到超时。恢复继续后才执行关闭工作 |

插入点通过 [C 测试桩](lifecycle.c)显式调用，模拟两个调用者的确定性执行顺序。三个版本各 229 组，共 687 组。读者恢复之前只记录通知状态，等本次读取结束才真正重开。释放首个缓冲块时还会检查关闭工作是否已排队，排队与实际发出 CLOSED 分开统计。计时由测试桩控制，-EAGAIN 表示当前窗口没有等到事件。

新候选在读取或恢复过程中返回 -EBUSY，103 组均由调用方在读取退出后重试一次。每次关闭完成都在确认 UART 停收后清理排队和半读事件，再通知 CLOSED。该策略改变了调用方对重试的要求。并发是通过可重放的插入点覆盖的，未进行多核调度、活跃 TX、真实 PM、异常线路或板上时序验证。

另外对新候选完整重跑 v2.8 的 4,110 组双轮输入，包括同一块先后提交两段数据的情况。检查首轮关闭时当前事件、队列和引用均已归零，重开后只读到 NEW，再次关闭后全部缓冲被归还。报告中的 split 字段保存这组结果的摘要。

## 最后一次停收事件迟到

调用异步关闭后，让 UART 先后交还当前块和备用块，再单独发送 UART_RX_DISABLED。发送 OLD，可一次或分两次上报。读走 0 至 3 B。两次归还之后各选择立即执行已排队工作或延迟执行，得到每版 32 组。这里通过管道回调实数 CLOSED 次数。

- 如果工作一直等到停收完成才执行，多次提交合并为一次。三个版本各有 8 组这样的对照。
- 原版和 v2.8 其余各 24 组在最后的停收事件前就有通知。两个间隔都执行工作时，一次异步关闭可以先后收到三次 CLOSED。
- v2.9 在 32 组中都只在最终停收后通知一次。测试桩允许工作在 UART 事件之间执行。若驱动在一个不可打断的回调序列中发出所有事件，则不会出现这里的穿插。

在 [delayed.c](delayed.c) 中，mask 的低两位依次控制两次交还后的工作执行。after_first、after_second 和 total 为三个检查点累计的实际通知数。早先 229 组中的 before_disabled 只在第一块交还后观察工作是否排队。

## 最长 1,024 轮

每轮发 1 至 11 B，固定读走 0 至本轮发送长度，最后一轮全部读出。每个块只有一次通知。标记随轮次变化，比较每个读出的字节和本轮标记。旧数据仍然持有有效引用与引用已经不可达分别统计。同一序列第一次无法分配就终止。前两行较早中止，避免按总旧字节数给策略排名。

| 策略 | 序列 | 打开尝试 | 发生打开失败 | 曾读出旧字节 | 最终有不可达引用 |
| --- | ---: | ---: | ---: | ---: | ---: |
| 主线 | 770 | 19,102 | 319 | 528 | 0 |
| 直接清队列 | 770 | 19,102 | 319 | 495 | 485 |
| 逐项释放队列 | 770 | 106,491 | 0 | 495 | 0 |
| v2.8 打开前清理 | 770 | 106,491 | 0 | 0 | 0 |
| v2.9 关闭完成前清理 | 770 | 106,491 | 0 | 0 | 0 |

后三列按序列统计，可以重叠。3,850 条序列中共有 357,677 次打开尝试，包含每条序列第一次打开。两版候选在这张表里表现相同，差异体现在中间状态。每轮发 3 B 读 1 B，首次关闭后 v2.8 仍持有一个引用，v2.9 已归零。前者依赖下一次打开才归还它。

## 十万轮稳定性检查

额外运行 `python -m incidents.zephyrpipe.lifecycle run --offline --stress`。在上述扫描以外，给新候选依次设置每轮发送与读取为 1/0、11/5、11/11 B，每项从同一实例连续开关 100,000 轮，末轮读空。逐轮检查输出内容、当前事件、队列项、占用块和引用。三组都跑至终点，读出内容正确，关闭后全部归零。这些轮次单独统计。

## 复核

在项目根目录运行。第一条离线计算预期值并检查内置归档，第二条编译上游 C 路径，第三条仅用已核验的缓存重编。最后一条重建离线交互页。

```sh
python -m incidents.zephyrpipe.lifecycle check
python -m incidents.zephyrpipe.lifecycle run
python -m incidents.zephyrpipe.lifecycle run --offline
python -m incidents.zephyrpipe.viewer
```

固定的四份源文件、驱动提取范围与 [v2.8](README.md)相同。原始源码保留不动。新实验差异由 [guard.py](guard.py) 在本地生成到 `build/incidents/zephyrpipe/guarded.patch`。运行 `--out report.json` 可另存到新文件。

[输入和统计代码](lifecycle.py) 与 [独立预期](predict.py) 分离。重复实验按首轮长度、读取上限、轮数和当前轮次排序。对每次尝试依次将这四个输入和 REPEAT 所列观测量写为小端 uint32，再拼接实际输出字节，更新该策略的 SHA-256。关闭实验按输入长度、已读长度和插入点索引排序，依次拼接三个输入、CLOSE 所列观测量和实际输出。close_result 的 0、1、2 分别表示正常返回、等待超时和忙后重试。样本 bytes 使用十六进制，空字符串表示没有读出字节。

## English

Fill four 12-byte payload blocks on the same HWFC pipe. Reading 11 bytes frees no block, while reading 12 allows RX recovery. In the first case the old backend clears recovery at close and waits for an event that never arrives in this schedule. A diagnostic open then returns success from the retained OPENED flag even though no RX buffer is active.

The host fixture checks 229 close schedules and 32 delayed-stop schedules per version, plus 770 repeated-open sequences per policy. The optional --stress run checks three further 100,000-cycle sequences. When work executes between the two releases and the final DISABLED event, the original backend can notify CLOSED three times. The local variant notifies once. There is no real-time timeout measurement. The two inserted close checkpoints pause a reader after dequeue or during recovery. The local variant rejects close while a reader is active. The application must retry after the reader returns. Cleanup discards unread data before announcing CLOSED. Work submission, callback delivery, a running UART and reference counts are observed separately. This is a local experiment with simulated driver events and no active TX. It does not reproduce the separate NXP hardware observations.
