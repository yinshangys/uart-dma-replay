# 收发都是 160 B，为什么有一帧读了两遍？

[English](#english) · [HAL 实验](../bench/f103/cube/README.md) · [逐事件诊断](TRIAGE.md)

从 [工作台](../workbench.html) 进入 **HAL 实测 → 追踪重复字节**。先看第 2 次回调，再退回第 1 次。两个页面都出现了 `TX[128:160]`，即发送流中偏移 128 至 159 的第 4 号帧。第 1 次回调把它读到接收流开头，第 2 次又把它读到了接收流末尾。

## 先跑通一个例子

从项目根目录运行，使用 Python 3.10+。前两条只需标准库。输出路径应当是新文件。第三条使用本机 C11 编译器重新执行 [receiver.c](../receiver.c)。

```sh
python dma.py explain samples/09-hold.json
python dma.py explain samples/09-hold.json --save build/repeat.json
python dma.py replay build/repeat.json --expect-same
```

`repeat.json` 保留原顺序、从初始状态开始，到第一次重读为止。它是本条流中包含首次重读的最短完整回调前缀。它没有重排回调或寻找其他载荷。回放时 `bytes=MISMATCH` 是预期现象，`--expect-same` 检验每次交付能否重现。要看这段记录的逐字节差异，可再运行 `python triage.py build/repeat.json --out build/repeat-view`。

| 回调 | 累计写入 B | 位置 | 本次读取 B | 其中重读 B | 累计读取 B |
| --- | ---: | ---: | ---: | ---: | ---: |
| 1 HT | 160 | 64 | 64 | 0 | 64 |
| 2 IDLE | 160 | 32 | 96 | 32 | 160 |
| 3 TC | 160 | 128 | 96 | 96 | 256 |
| 4 HT | 192 | 64 | 64 | 32 | 320 |
| 5 TC | 256 | 128 | 64 | 0 | 384 |
| 6 IDLE | 256 | 128 | 0 | 0 | 384 |

第 1 次回调之前，前 32 B 已被覆盖。第 2 次回调完成后，漏读与重读在总量上刚好抵消。第 3 次才出现累计读取超过写入。完整接收流中 224 B 来自不同的发送位置，160 B 是重读，发送端最早的 32 B 没被读到。对实际帧数据做内容比较时，第 1 次回调已可发现首字节不同。对全零载荷做同样的两次回调时，连内容比较都能通过，来源检查仍能定位重读。

## 用自己的记录

输入采用 [uart-dma/v1](../samples/09-hold.json)，需要从接收开始的发送字节、环长、每次回调时的绝对累计写入量 `at`、实际使用的位置 `pos` 以及当次输出 `out`。记录中只有 NDTR 时，无法区分相隔整圈的两个相同位置。别用猜测的圈数补齐 `at`。缺少这些信息时可以先用 [triage.py](../triage.py) 分析已有证据。

- `python dma.py explain trace.json --json` 输出每次回调的来源区间。区间左闭右开，字节从 0、回调从 1 开始。重复读取时，`previous_event` 指上一次读取该范围的回调。`tx: null` 表示本轮尚未写过该槽位。模型采用零初始化和瞬时快照。
- `missing` 表示到记录结束仍未读到的发送位置。有些字节可能仍在缓冲区等待处理。不要把该计数直接当成物理丢包量。
- 只按 `pos` 模拟参考游标，若数据来自 NDTR 适配器，保留其实际使用的位置。程序不会根据文件里的适配器名字加载代码。即使每次输出都匹配，模型也只给出与记录相符的解释。
- 默认退出 0 表示解释完成。加 `--strict` 后，重读、未交付、读取未写槽或字节不符使程序退出 1。输入或导出错误为 2。逐次输出与模型不一致时，常规分析退出 3，`divergence_event` 指明首次分歧。若已有主机回放与原采集输出，另用 `captured_drift` 标注两者的首次分歧。这两类分歧均返回 3 并跳过前缀导出。已有文件不会被覆盖。
- 导出的前缀与 JSON 报告含原始通信内容。对外分享前先脱敏。

## 如何复核

```sh
python -m bench.f103.cube.replay --native --out build/hold
python board.py origins
```

第一条需要 C11 编译器及新目录。它核对 [F103 实板归档](../bench/f103/cube/data/)，读取 12 份受控覆盖报告的回调顺序、帧序号、计数及字节指纹。回调顺序来自板端打包字段。每次的写入量、位置和字节来源按两段发送、解除屏蔽快照及后半段及时服务的假设重建。原始报告没有逐回调的时间和缓冲区快照。不要把表格当成示波器测量。

`--native` 在主机运行参考游标和实际 [HAL 适配器](../firmware/integration/cube_rx.c)，后者使用项目已有的外设与任务通知模型。两条路径分别核对板端交付量、拒收次数、缺口、帧序号及 FNV。FNV 只作一致性校验。省略 `--native` 时仅用 Python 重建游标并核对原始报告。目录内 `cursor.json` 和 `prefix.json` 可由原有回放器使用，`comparison.json` 保存各次板端记录摘要和推演结果。

第二条使用另一组有逐回调记录的 [KW407A 实验](../bench/kw407a/)。15 份文件有 5 份内容不同，按文件内容去重后，共 80 组配对工况。两条路径的每次输出都与各自的位置模型一致。Size 路径有 30 组重读，其中 10 组还读取了本轮未写的槽位。实时 NDTR 路径在这些工况中没有出现上述两种现象。实验有意触发边界条件，这些数量不适合用来估计现场发生率。

## English

Choose **HAL 实测 → 追踪重复字节** in the offline workbench. At callback 2 the receiver has read 160 B after 160 B of writes. It missed the first 32 B and read TX offsets 128 through 159 twice. The byte count first exceeds the write count at callback 3. A constant payload hides the error even from byte comparison. Tracking the most recent write to each DMA slot exposes it.

Use the first command block above for a minimal replay. The first two commands need only Python 3.10+. Use a fresh destination. The third uses a C11 compiler and succeeds when the original failure repeats. The exported prefix ends at the first reread and preserves all earlier callbacks and writes. It makes no global minimality claim.

`dma.py explain` accepts a complete v1 trace with absolute write counts, reference positions and per-callback outputs. It runs no code from the file. For `--json`, ranges are zero-based and half-open. Callback numbers start at 1. A null source marks a slot not written in this session. The model assumes zeroed slots and instantaneous snapshots. Unread bytes at the end may still be buffered. Only matching outputs allow prefix export. Exit codes are 0 for a completed check, 1 for anomalies under `--strict`, 2 for invalid input or failed export, and 3 for a divergent output in analysis mode. Reports can contain private payloads.

The second command block checks the F103 records and the independent F407 dataset. The F103 callback order, release snapshot and frame summaries were observed. Byte positions and write progress are reconstructed under the documented schedule. The optional native run exercises the C cursor and checked adapter with simulated peripherals. Of 15 F407 capture files, five are byte-distinct. Across 80 paired trials, the Size path reread source bytes in 30 and touched previously unwritten slots in 10 of those 30. The NDTR path had neither symptom in these trials.
