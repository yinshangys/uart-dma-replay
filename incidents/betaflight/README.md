# Betaflight #15912 · 串口发送空间的两次误判

[原帖](https://github.com/betaflight/betaflight/issues/15912) · [已合入的修复 #15927](https://github.com/betaflight/betaflight/pull/15927) · [逐步回放](../../incidents.html#betaflight) · [结果](result.json)

报告者发现串口记录偶尔跳过数据，怀疑软件两次读取尾指针之间发生了 DMA 中断。原帖给出的指针示例是头 8、尾 1022。我们取 1024 槽的环，预留一槽区分满和空，固定发送端没有继续入队。上一段 DMA 已完成，计数归零，下一段由待处理的中断启动。观察的是串口驱动返回的空间。

## 为什么只移动 2 字节

[STM32 LL 启动函数](https://github.com/betaflight/betaflight/blob/5fbd06144d75998d9c1a94d5ae8b7afb188c6669/src/platform/STM32/serial_uart_ll.c)每次交给 DMA 一段物理连续的内存。本次只移交环尾的 2 字节，尾指针从 1022 变成 0。前端还有 8 字节排队。此时停止模拟时钟，DMA 尚未继续发送。移交前后都占 10 字节，可用空间始终为 1013 字节。

| 注入一次启动的时点 | 旧版可用空间 | 修复后 | 旧版发生了什么 |
| --- | ---: | ---: | --- |
| 不启动，或查询前启动 | 1013 | 1013 | 各字段一致 |
| 已经比较头尾，还没做减法 | 0 | 1013 | 选择了跨圈公式，却用回绕后的尾指针做减法 |
| 已经算出排队长度，正要读取 DMA 计数 | 1011 | 1013 | 软件队列仍算 10 字节，DMA 又算了 2 字节 |
| 已读到旧 DMA 计数，再返回给调用者 | 1013 | 1013 | 旧快照仍然有效 |

[旧版计数函数](https://github.com/betaflight/betaflight/blob/5fbd06144d75998d9c1a94d5ae8b7afb188c6669/src/main/drivers/serial_uart.c)和原帖引用的提交使用相同源文件。[修复后的函数](https://github.com/betaflight/betaflight/blob/bd42aa4c26f2c515c7cfe45af401194272bf9552/src/main/drivers/serial_uart.c)读完 DMA 计数后复查尾指针，变化时从头取样。两个版本共用同一份 LL 代码。测试在完整 C 表达式之间插入一次启动调用，用桩记录长度和位置。新版先读两个指针，再读取计数，表中间两种时点在新版中效果相同。

每版运行五种调度，每种枚举 4、8、16、32、64 槽全部头尾组合，并追加 1024 槽的六组边界输入。共 54,620 次主机调用。旧版在两种抢占时点分别有 2,550 和 5,212 次余量错误，修复版均为 0。每次比较返回值、尾指针、DMA 余量、计数器读取次数和拟传输起点。主机不模拟并行总线或发送速率，不推断日志丢失量。

## 检查自己的发送记录

在项目根目录执行。第一次导出时使用不存在的目录。

```sh
python -m incidents check --case betaflight --out build/tx-example
python -m incidents tx build/tx-example/tx-before.json
python -m incidents tx build/tx-example/tx-after.json
```

后两条命令的预期退出码为 1 和 0。直接检查下列输入时，预期可用空间为 1013，返回值为 0，输出含 `"false_full":true`。

```json
{
  "schema": "uart-dma/tx-space/v1",
  "capacity": 1024,
  "before": {"head": 8, "tail": 1022, "remaining": 0},
  "after": {"head": 8, "tail": 0, "remaining": 2},
  "reported": 0
}
```

- 在查询前后各保存一份一致的快照，并单独记录查询返回值。容量含预留槽。头指针指向下次入队位置。尾指针在 DMA 启动时就越过已交接的数据。remaining 只计活动段中还未发送的字节。
- 在受控测试中确保没有并行入队、实际发送或取消。在两份快照间允许零次或一次连续段交接。多个事件可能碰巧抵消，快照本身无法证明没有其他活动。不满足上述条件的现场采样应改用事件级跟踪。
- 正确余量为 `capacity - 1 - ((head - tail) % capacity) - remaining`。退出码 0 表示一致，1 表示报告值错误，2 表示格式错误或状态不适用于该模型。测试集中的旧版应当触发错误。
- 运行 `python -m incidents run --case betaflight` 可重编三个固定源文件。使用已有缓存时可加 `--offline`。Betaflight 代码按需获取，源文件、生成的函数片段和主机库都保留在本机 build 目录。

## English

The host runs two revisions of the UART free-space function and the same STM32 LL DMA starter. One handoff moves the final two contiguous bytes of a 1024-slot queue into DMA. Eight more bytes remain queued, so the answer must stay at 1013. Depending on the interruption point, the old code returns 0 or 1011. The merged change retries an inconsistent sample. The counts describe the chosen input grid, without any estimate of device timing or lost logs.

For your own records, use one reserved slot and a tail that advances at DMA submission. Hold enqueue and wire progress fixed, allowing at most one contiguous handoff. Compare the reported space with two coherent snapshots using the commands above. Exit codes are 0 for a match, 1 for a wrong result and 2 for an invalid or unsupported observation.
