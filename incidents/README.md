# 公开问题回放

[工作台](../workbench.html) → 公开案例 · [直接查看](../incidents.html) · [本轮验证记录](VALIDATION-2.8.md) · [v2.7](VALIDATION.md) · [English](#english)

用 Python 3.10+ 在仓库根目录运行。无需串口、开发板或网络即可使用已保存的结果。先看 F4 案例。两份数据的内容都正确，但旧版只报告了一次线路空闲。

```sh
python -m incidents check --out build/cases
python dma.py explain build/cases/f4-before.json --strict
python -m incidents idle build/cases/f4-before.json --bursts 128,128
python -m incidents idle build/cases/f4-after.json --bursts 128,128
```

四条命令应依次返回 0、0、1、0。第三条命令预期会报告 `missing=[256]`。最后一条用同一组发送边界检查修复版本。每次导出选择一个新目录。只想核对内置样例时可省略 `--out`。

## 反复关闭同一条 Zephyr 管道

[独立实验](zephyrpipe/LIFECYCLE.md)另测耗尽、重开、读者尚未退出和停收通知延迟。运行 `python -m incidents.zephyrpipe.lifecycle check` 核对归档，或在工作台选择「关停实验」。它单独计入扩展测试，仍属于原有八例中的 Zephyr #121235。

## 单独复查一个项目

```sh
python -m incidents check --case rtthread --out build/first-burst
python -m incidents check --case zephyr
python -m incidents check --case betaflight --out build/space
python -m incidents tx build/space/tx-before.json
python -m incidents tx build/space/tx-after.json
```

最后两条命令应分别返回 1 和 0。发送余量检查适用于预留一个槽、启动 DMA 时就移动尾指针的队列。在两次取样之间禁止新增入队或实际发送进度。详见[记录格式与输入限制](betaflight/README.md)。上面还可选 `h7`、`f4` 和 `majerle`。`--case` 也可用于 `run`，此时只需所选项目的源文件。

## 回调中重启与关停后重开

```sh
python -m incidents check --case c5 --out build/rearm
python -m incidents rearm build/rearm/rearm-reset.json
python -m incidents rearm build/rearm/rearm-busy.json
python -m incidents rearm build/rearm/rearm-proposal.json
python -m incidents check --case zephyrpipe
```

三条 `rearm` 的预期退出码依次为 1、1、0。检查器区分重启被拒绝、重启后立即失效、中断退出时状态被改回空闲以及次帧长度不符。输入限制见 [C5 记录说明](c5/README.md)。`zephyrpipe` 对照同一 Modem Pipe 的两次打开，`zephyr` 对照异步 Shell 补交缓冲后的恢复。两者可以分别选择。

## 八个观察点

| 问题 | 原帖提供的证据 | 主机控制的条件 | 验收时还要检查什么 |
| --- | --- | --- | --- |
| [STM32C5 #15](c5/README.md) | 回调中成功重启接收，随后丢掉新字节 | 中断接收，首帧是否填满、重启时机、三种结束事件 | 重启返回码、中断退出状态、次帧内容 |
| [Zephyr #121235 第 7 节](zephyrpipe/README.md) | 重开时读到旧数据 | 首轮未读、半读、读完，同一缓冲块多次上报 | 旧字节、再次分配结果、最终持有的引用 |
| [RT-Thread #6547](rtthread/README.md) | 首包长于缓冲区时少一圈 | 128 B 环，连续发送或在 32 B 处停顿 | 串口层每次收到的长度 |
| [Zephyr #68313](zephyr/README.md) | 异步 Shell 补交缓冲后没有响应 | 四块各 8 B，提前读或耗尽后再读 | 重启次数和下一短包实际读出量 |
| [Betaflight #15912](betaflight/README.md) | 发送队列接近空却报满 | 1024 槽，头 8、尾 1022，移交 2 B | 抢占发生在两次读指针之间还是读取 DMA 计数前 |
| [H7 #120](h7/README.md) | 约 500 字节、容量 2,048、嵌套调用栈 | 普通 DMA，停止时注入传输完成，比较处理顺序 | 回调上报长度、是否另触发普通完成回调 |
| [F4 #34](f4/README.md) | 256 字节循环缓冲区、两次各 128 字节、第二次没有 IDLE 回调 | 合成载荷，边界先处理 DMA | 每次停顿对应的 IDLE 通知 |
| [MaJerle #2](majerle/README.md) | 消费函数收到零长度调用、回绕位置为 0 | 构造半环、整环、跨过边界 1 字节的计数 | 每次调用的起点与长度，包括没有输出的调用 |

报告、数据和假设分别保存在八个案例目录。通过表示程序能重建已知问题和相应对照。各个案例使用了不同的驱动和输入，不能用出现异常的次数比较设备可靠性。

## 重跑上游代码

```sh
python -m incidents run --out build/rebuilt
python -m incidents run --offline
```

需要主机 C11 编译器，可设置环境变量 `CC`。默认用 `cc`。首次运行从固定的 GitHub 提交下载 26 个文件并比对 SHA-256。只编译选定的驱动、缓冲管理、Shell 和回调路径。外设由主机程序模拟。缓存放在 `build/incidents`，不进入发布包。网络不可用时，`run --offline` 需要已有缓存，缺文件或文件不符都会退出。离线 `check` 只读内置结果，独立构造预期并核对，不编译源代码。

完整导出的八份案例 JSON 保存输入、版本及观测。另有三份 C5 重启观测、两份 Betaflight 发送余量快照和两个独立的 F4 v1 记录，可用 [回放器](../dma.py) 或 [逐事件诊断](../docs/TRIAGE.md)。H7 的普通 DMA 只观察回调参数，MaJerle 还记录消费函数调用，不将二者强行转换为循环 DMA 字节流。

## 检查自己的记录

```sh
python -m incidents idle trace.json --bursts 128,128
```

使用完整的 [uart-dma/v1](../docs/BYTE_ORIGINS.md) 记录。把发送端独立知道的各段长度传给 `--bursts`，最后一段也要有停顿。仅适用于约定每段一次 IDLE、每次空闲回调都在下一批数据到达前处理的接收器。程序按回调的累计写入量 `at` 比对边界。若中断延迟到下一段，报告的是观察位置偏差，仅凭该数据无法判断触发时点。

- `missing` 和 `extra` 是缺失和多出的累计写入位置。相同位置的重复通知逐次计数。
- `bytes` 比对整条字节流。要区分重复内容的来源，另运行 `python dma.py explain trace.json`。
- 退出码 0 表示内容和边界均匹配，1 表示有差异，2 表示输入或运行错误。主机重放与存档交付不符时优先返回 3，并在 `capture_drift` 中标出首个不一致的回调。

## English

Use Python 3.10+ from the project root. The first command block checks the saved results and exports to a fresh folder. Exit codes are 0, 0, 1 and 0. Both F4 traces pass a byte check. The old one misses the second IDLE at offset 256. The viewer embeds all eight results and runs offline. Links open the original reports on request.

The single-case block selects one project at a time and tests the TX snapshots. A valid comparison returns 0, a counting error returns 1 and an unsupported observation returns 2.

The next block checks an in-callback restart with `--case c5`. The three rearm checks return 1, 1 and 0. Select `--case zephyrpipe` to replay an HWFC modem pipe reopening. Both candidates are local experiments. A native run writes the two patch files under the corresponding build directories. The optional [Cortex-M33 compile check](c5/README.md#english) takes separate local header trees.

The native run uses 26 SHA-256 pinned inputs across the eight cases using a host C11 compiler selected by `CC`. A first build needs network access. Subsequent offline builds verify every cached file. The host runs selected upstream C paths with synthetic peripheral state. It does not measure board timing. Pinned sources and generated binaries stay under the ignored build folder.

For your own v1 trace, supply independently known burst lengths and require one IDLE per burst, including the final stop. Use this check when each callback runs before the next burst. It compares the absolute write count at service time against the expected boundaries. If service is delayed, the position alone cannot tell whether an interrupt was lost. The check also compares TX and RX bytes. Exit codes are 0 for a match, 1 for a mismatch, 2 for invalid input or execution errors, and 3 for replay drift from a stored capture. No code is loaded from a trace.
