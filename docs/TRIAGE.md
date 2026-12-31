# UART 接收故障回放

在仓库根目录执行一条命令，打开 `build/triage/index.html`。仅用 Python 标准库读取仓库中的实测档案，无需接板、编译或访问网络。

```sh
python triage.py
```

先看默认的 **512 槽队列**。页面停在第 10 个事件，队列已满，本批 64 B 被拒收。点击“字节首差”跳到第 18 个事件，任务交付到偏移 512 时首次偏离发送流。切换到同负载的 **1024 槽队列**，峰值为 896 槽，1027 B 全部一致。用这个对照能区分中断拒收和下游第一次看到错误的时刻。

页面可点击事件点、单步、播放或拖动时间线。横轴按记录顺序排列，详情显示相对首条记录的时间。事件号从 1 开始，字节偏移从 0 开始。队列折线只连接有深度采样的事件。单次合并 IRQ 保留多个标志，同条记录没有可靠的硬件先后顺序。

## 数据都对，却少了一次通知

如果发送端已知有两段 128 B 的独立输入，可用 `python -m incidents idle trace.json --bursts 128,128` 同时检查数据内容和两次停顿。需要 v1 回调记录且每次空闲在下一批写入前处理。见[公开案例与限制](../incidents/README.md)。

## 字节来源

有原始发送流和每次回调的累计写入量时，可用 [dma.py explain](BYTE_ORIGINS.md) 检查每个字节是否已经读取过。在覆盖实验里，第 2 次回调就有重读，第 3 次回调才出现读取总数超过写入总数。

## 输入与输出

```sh
python triage.py samples/04-rescue.json --out build/rescue
python triage.py samples/unknown.csv --ring 128 --baud 1000000 --tick-hz 16000000 --out build/irq
python triage.py --all --out build/both
python triage.py --idle bench/f103/idle/data/damaged-1000000-r1 --out build/reject
python triage.py --idle-all --out build/idle
python triage.py build/triage/traces.json --out build/replay
```

- 默认读 7 组 KW407A 档案。`--all` 加入 F103 的全部 32 组记录，共 39 组，前 6 组 F103 记录是 1 MBd 下的故障与对照。`--idle` 选择一轮，`--idle-all` 只读取完整 F103 IDLE 矩阵。批量命令 `--all` 和 `--idle-all` 允许用 `--idle-root PATH` 指定完整的 IDLE 档案目录。原始记录先由各自的归档校验器检查。
- 支持 [v1 轨迹](../samples/04-rescue.json)、[记录器 CSV](../samples/unknown.csv) 和下文的 JSON。CSV 必须带 `--ring`，沿用原记录器 8 至 512 B 的偶数环长。示例中的波特率和时钟是演示参数，请按采集条件填写。可省略不确定的参数，已记载的值不允许冲突覆盖。
- `index.html` 可单文件离线打开，`report.json` 保存所有诊断，页面“导出本条 JSON”只保存当前诊断。要重复计算请用 `traces.json`，其中保留输入记录与补充参数。重读该文件不会重新验证原板端档案。来源描述按输入显示，交叉核验请保留原档案。
- 同一输出目录的三个文件会被更新。F103 报告应输出到原始档案目录之外。文件可能包含原始通信字节，外发前应检查。
- 成功生成报告默认退出 0。输入或输出错误退出 2。加 `--strict` 后，存在任何已证异常退出 1，没有已证异常但有待核对或证据不足的记录退出 3，全部 `match` 退出 0。故障注入实验即使通过归档校验，也应在诊断里看到对应故障。

## 如何读结论

`report.json` 的 `records` 按输入顺序排列。`first_fault` 给出第一条可证实的异常，同一事件的其余发现保存在 `findings`。`events[].signals` 是指向该列表的零基下标。状态按下列优先级确定。

| 状态 | 判据 |
| --- | --- |
| `fault` | 观测到明确错误、覆盖或字节差异 |
| `incomplete` | 没有已证异常，缺少完整的发送与交付对照 |
| `check` | 字节一致，仍有游标、同挂标志或进度疑点 |
| `match` | 记录内字节一致，未发现其他线索 |

同一统计窗口内，若累计交付已经超过可核对的累计写入，`EARLY` 会标记首次超出的记录，即使最终字节一致。首差按**交付流**定位。只缺末尾字节时，`SHORT` 放在最后一条事件，实际丢失时刻未知。没有原始字节时仍可定位明确的错误标志。主机重放的字节只说明适配器在该输入下的行为。若 v1 文件保留了原采集交付，`DRIFT` 会标记主机重放与原记录首次偏离的事件。遇到记录器丢行，会保留可见的硬件与协议错误，停用完整字节流比较。

| 证据 | 能得出的结论 | 可复核的对照 |
| --- | --- | --- |
| UART SR 的 ORE 位 | 串口发生过载。丢失多少字节应另查字节流 | KW407A UDRL 轮次 47 记录两次 ORE，轮次 0 字节一致 |
| 同时采到累计写入 `at` 与本次搬运前已移出 `read` | `at - read > N` 才能据此判定覆盖。等于 N 时游标重合。进度与 NDTR 矛盾则先核对采样 | KW407A UDR2 相位 0 的第 18 轮首个未读窗口为 144 B，128 B 环至少覆盖 16 B。第 14 轮刚好 128 B，只标记满环和同挂，稍后才观察到字节差异 |
| 仅有 HT 与 TC 同挂 | `MERGED` 保留为线索。组件主动拒收另记 `DMA_GAP` | F103 `delayed` 的首圈拒收由已知输入计划和板端记录共同确认。后续任务读到缺口标记只计一次事故，重新同步后从帧 #5 交付 |
| 队列拒收字节数 | `FIFO_DROP`，无需把队列满归因于 DMA 环覆盖 | KW407A UDR1 的 1 MBd、负载 736、第 1 轮，512 槽共拒收 320 B |
| 解码器拒包与已核对的输入向量 | `CRC` 或 `FORMAT`，只说明该帧未通过检查 | F103 `damaged` 的发送基准预置帧 #2 校验错误和帧 #5 编码损坏。`clean` 可作对照 |
| 关闭 IDLE 后，30 B 仍在 DMA 环内 | `TAIL` 定位到观察窗口结束时，尾段未交付 | F103 `blind30` 观察至少 20 ms，对比 `tail30` |

KW407A 队列记录把每段字节关联到任务取数入口。UDRL 记录按每次关闭 DMA 前累计接纳的字节分段，成功帧使用板端交付时间。F103 [板端轨迹](../bench/f103/idle/TRACE.md) 保存逐事件计数、接收摘要与最终物理环。页面用校验过的进度高亮发送基准偏移，不补造完整 RX 流。即使每帧都通过归档检查，没有逐字节交付流时仍显示 `incomplete`。

## 缓冲区建议

令 `R = baud / bits`，单位 B/s，8N1 默认每字节 10 位。连续满速接收时，半环预算为 `N / (2R)` 秒。若从半环边界到对应数据取完的最长实测耗时为 `T` 秒，保守条件为 `N / 2 > R × T`。最小偶数环长为 `2 × (floor(R × T) + 1)`，另给出按 `1.1T` 计算的 10% 余量值。原环足够时保留，否则向上取 2 的幂，最大 65,534 B。超出该上限时，应先缩短服务时间。

第 18 轮的 13,294 个周期在 16 MHz 下为 830.875 µs，按 1 MBd、8N1 推算下界 168 B，加余量为 184 B，建议复测 256 B。计时起点为检测到边界，观测可能晚于实际边界。更换环长也会改变复制开销，应在新配置和最坏负载下重测。相邻 IRQ 的间隔、首字节至解除屏蔽的时长、单独的 ISR 执行时间均不替代上述测量。

队列建议用同一次推送结束的占用量加拒收量，取各次最大值，再向上选 2 的幂。512 槽示例对应单次至少 576 槽，建议复测 1024 槽。连续阻塞可带来更多积压，长期消费速率低于输入速率时，有限缓冲只能推迟溢出。

## 接入自己的记录

将下面的示例另存为 `trace.json`，执行 `python triage.py trace.json --out build/custom`。这是构造的最小输入，展示同一次 IRQ 上的进度和任务交付。

```json
{
  "schema": "uart-dma/triage-v1",
  "name": "短帧示例",
  "ring": 128,
  "baud": 1000000,
  "tick_hz": 16000000,
  "tx": "a50100",
  "events": [
    {"event":"UART", "tick":100, "flags":["IDLE"], "ndtr":125, "at":3, "read":0, "accepted":3, "queue":3},
    {"event":"TASK", "tick":180, "queue":0, "count":3, "out":"a50100"}
  ]
}
```

顶层必填 `schema`、`name`、`ring`、`events`。可选 `source`、`baud`、`bits`、`tick_hz`、`fifo`、`tx`、`dropped`。`dropped` 表示记录器丢行总数，默认 0。`ring` 是 2 至 65,534 的偶数。文件上限 16 MiB，每条记录最多 65,535 个事件，单向原始字节上限 1 MiB。时间、计数与位置使用整数。

| 事件字段 | 含义 |
| --- | --- |
| `event` | 必填。`START HT TC IDLE DMA UART TASK MARK FRAME ERROR GATE OPEN STOP END` 之一 |
| `flags` | 多标志数组，可用 `HT TC IDLE ORE PE FE NE DMA_ERROR DMA_GAP FIFO_DROP CRC FORMAT DECODE SEQ TAIL STOPPED`。保留原始同挂关系。`ERROR` 表示解码拒包 |
| `tick` | 全部事件都提供或全部省略。无符号 32 位，支持回绕，相邻间隔须小于半个计数周期 |
| `at read ndtr pos` | 独立累计写入量、同一窗口中当前搬运前的累计移出量、硬件剩余计数、回调上报位置。计数从本轮 0 开始，须在导出前展开回绕。不能从同一个 NDTR 猜测独立写入量 |
| `uart_sr` | STM32F1/F4 的 UART SR 快照，低四位依次解码为 PE、FE、NE、ORE |
| `queue accepted rejected count` | 当前队列深度、本次入队量、本次拒收量、任务本批取数。每槽对应一个字节 |
| `out` | 本事件交付的十六进制字节，和 `tx` 均不带空格。只要一行提供 `out`，其他未填行就算交付 0 B。无法提供完整交付流时，所有行都省略 `out`。确知交付总量为零时可用空串 |
| `seq tx_offset note` | 帧号、当前事件所对应的发送基准偏移、简短说明。基准偏移只用于定位查看 |
| `latency_ticks` | 从边界到取完对应字节的实测周期数。可多次记录，报告取最大值 |

批量输入可参照 `traces.json`，`schema` 为 `uart-dma/triage-set-v1`，`records` 包含 1 至 256 条输入。可选 `defaults` 仅接受 `baud` 和 `tick_hz`。

运行 `python -m unittest discover -s tests -p "test_triage*.py"` 可离线检查实测对照、构造的标志组合、时间回绕、证据缺失、输入校验及报告重放。39 组批量导入测试用独立解码器推导的参考决策覆盖 32 个 F103 输入，真实采集的一致性另由 `python -m bench.f103.idle.check` 复核。
