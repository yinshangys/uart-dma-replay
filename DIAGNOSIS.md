# UART DMA 离线诊断

[diagnose.py](diagnose.py) 比较发送流与应用实际交付流，指出从哪个偏移开始不同，再根据回调顺序和累计写入量给出可核查的线索。工具使用 Python 标准库，只读取本地文件。JSON 里的适配器名仅作为数据，不会编译或执行。

## 三分钟复现

在项目根目录执行以下命令。发现差异时返回 1，这是样例预期的退出码。

```sh
python diagnose.py samples/03-overwrite.json
python diagnose.py samples/04-rescue.json
python diagnose.py ports/results/comparison.json --case cube-0-idle-first
python board.py results
python diagnose.py build/board/19200-r1/traces/11-idle-first-size.json
python diagnose.py build/board/19200-r1/traces/11-idle-first-ndtr.json --json
python dma.py replay build/board/19200-r1/traces/11-idle-first-ndtr.json --expect-same --save build/recomputed.json
python diagnose.py build/recomputed.json --json
```

第一条记录中，发送了 193 B，应用只交付 65 B。偏移 64 开始出现差异，删去发送流中的连续 128 B 即可重新对齐。环长是 128 B，最后一次交付前累计写入比已交付多 129 B。如果接收器仅靠 DMA 环保存未读数据，至少 1 B 已经超出容量。第二条记录也有位置偏差，但后续 IDLE 补齐了数据，最终判为通过。

开发板的两条记录具有相同的中断顺序。IDLE 先交付 11 B，随后 HT 上报位置 10。Size 分支在写入进度不变时额外交付 19 B，已知槽位的字节也符合环形读取结果。NDTR 分支在这一时刻交付 0 B，最后与发送流一致。单独观察到 IDLE 先执行或位置不同，都不足以认定回调顺序引起了字节错误。

最后两条命令用本机 C 编译器运行默认接收器，再诊断另存的记录。两份 NDTR 记录都应显示第二次回调有位置偏差，且均通过字节比对。打开 [viewer.html](viewer.html) 导入任一文件，点“关键回调”可查看上报位置、取数位置与剩余计数。

## 采集输入与主机输出

| 字段 | 含义 |
|---|---|
| `capture`、`timing` | UDR8 或 UDR9 是输入格式，`observed` 表示使用原记录的事件时序。UDR8 也用于 ARM 模拟。 |
| `at`、`ndtr` | 独立的累计写入量、采样时的剩余计数。两者之和必须是环长的整数倍。整圈边界可记录 0 或重载值。 |
| `reported_size`、`pos` | UDR 回调原始 Size 与接收器实际使用的位置。实时 NDTR 分支允许两者不同。CSV 用 `pos` 表示上报值。 |
| `adapter`、`events[].out`、`result` | 当前接收器、逐次交付和整段字节比对结果。主机重算会替换这三项，并在使用采集事件时写入 `output_origin=host-replay`。 |
| `capture_adapter`、`events[].captured_out`、`captured_result` | 另存 UDR 回放时保留的原始接收器、逐次交付和字节比对。对同一文件多次重算仍保留第一次输入的原记录。 |

诊断 JSON 的 `output_origin` 为 `capture` 时，比较的是 UDR 原始交付。`host-replay` 表示主机按发送流重建 DMA 环后得到的交付，`trace` 表示其余模型或历史样例。主机回放假设每个发送字节都正确到达 DMA。`captured_drift` 给出主机输出与最初 UDR 交付首次不同的事件编号，一致时为 null。`dma.py replay --expect-same` 只核对本次重算与输入文件当前 `out` 的逐次一致性，即使两者重现同一错误也可以返回 0。

回放、诊断和查看器均检查 UDR 计数、事件顺序和输出长度。将样例第二条事件的 NDTR 从 9 改为 8，三个入口都会拒绝。CSV 有独立发送流和可靠进度时，导入会保留 `tick`、`ndtr` 和 `dropped`。若在 Size 之后读取 NDTR，DMA 可能继续前进。NDTR 与 `at` 不相容时只报告事件信息。旧 CSV 的 JSON 若未保存计数，仍可读取，缺失的计数不会补造。

## 诊断自己的记录

- **原始二进制**　用 `python diagnose.py --tx send.bin --rx delivered.bin --ring 128`。两个文件应来自相同的时间窗，使用相同的起始边界。接收文件应按应用实际交付顺序拼接，避免直接使用 DMA 环的末态。未知环长可以省略 `--ring`。输入是二进制字节，文本形式的十六进制数字会当作字符本身。
- **用户适配器**　运行 `python dma.py search --adapter examples/bad_idle.c --save build/fail.json`，找到失败样例后再执行 `python diagnose.py build/fail.json`。第一步需要本机 C 编译器，只传入信任的源码。第二步可以在另一台没有编译器的电脑上运行。
- **事件记录**　用 `python diagnose.py --csv samples/unknown.csv --ring 128` 检查 [记录器](firmware/README.md) 的六列 CSV。该格式没有实际交付字节，输出事件统计和证据不足提示。它与 `stress.py` 导出的事件表格式不同。
- **自动化**　追加 `--json` 获取机器可读结果。退出码 0 表示逐字节一致且未发现提前交付，1 表示字节差异或提前交付，2 表示输入或参数有误，3 表示缺少比对证据。命令行重定向使用 UTF-8。JSON 或原始文件各自上限 16 MiB，`uart-dma/v1` 的环长、长度及事件约束沿用 [engine.py](engine.py)。

## 如何解读

| kind | 观测结果 |
|---|---|
| pass | 非空发送基准与交付内容逐字节一致，未发现提前交付 |
| early_delivery | 最终字节一致，但某次事件后累计交付量已超过当时累计写入量 |
| loss | 从发送流删除一个连续片段即可对齐 |
| duplicate | 从交付流删除一个紧邻重复片段即可对齐 |
| extra | 从交付流删除一个连续片段即可对齐，未识别为紧邻重复 |
| changed | 长度相同，存在内容差异，等量插入和删除也能出现此现象 |
| mixed | 长度不同，任何一次连续删除都无法对齐 |
| callback_order | 首差发生在 IDLE 已交齐、写入进度不变、后续 HT 或 TC 按过期位置额外交付的事件，长度与已写槽位内容均吻合 |
| insufficient | 发送基准为空，或只记录了事件 |

`first_diff` 是从 0 起算的首差偏移，流相同时为 -1，事件表没有字节可比时为 null。`span_start_range` 给出单段删除可对齐的所有起点，范围两端均包含。发送 AAA、交付 AA 时，首差在偏移 2，但三个字节中任何一个被删除都能解释结果，因此起点范围是 [0, 2]。

`missing_laps` 表示单段漏交的长度相当于多少个完整环，仅在差额恰好是整圈数时给出非零值。仅凭长度无法区分整圈不可见、应用丢弃和文件截断。事件诊断额外返回 `byte_kind` 以及 `signals`，后者记录各线索首次出现的事件编号，从 1 起算。位置偏差、整圈积压、在相同进度处补交等线索可与 `pass` 同时存在。

例如发送 `41 00` 时，第一条事件只写入 1 B 就交付了 2 B，第二条事件写完后未再交付。最终内容恰好一致，`byte_kind=pass`、`first_diff=-1`，但 `signals.early_delivery=1`，总体诊断为 `early_delivery`。若字节流同时有误，保留原有差异类别并加上该线索。运行 `python -m unittest discover -s tests -p test_trace_integrity.py -v` 可复验这些反例。安装 Node.js 后还会直接执行查看器的导入校验代码。

在 Python 中可直接使用 `from diagnose import diagnose_bytes, diagnose_trace`。前者接受两个 bytes 与可选环长，后者接受单条已解析的 `uart-dma/v1` 字典。两个入口均返回包含 `kind`、`summary`、`first_diff`、`evidence` 和 `next` 的字典。
