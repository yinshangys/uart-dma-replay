# USART1 的尾包、跨界与故障恢复

STM32F103C8T6，128 B 循环 DMA。对 115200 和 1000000 两档请求波特率各运行 16 个场景。每个场景单独启动 SRAM 镜像。精确输入、写入分组和等待条件以 [vectors.py](vectors.py) 为准。事件字段、输出地址和超时见 [TRACE.md](TRACE.md)。

## 离线复查

```sh
python lab.py check idle
python triage.py --idle-all --out build/idle
python -m unittest discover -s tests -p 'test_idle*.py' -v
```

先检查固件摘要、主机记录和 OpenOCD 读回，再从原始轨迹逐条重建提交、取数、解帧和恢复过程。轨迹记录的是事件和摘要。缺少独立的完整 RX 字节流时，诊断报告会提示逐字节证据不完整。这个结论与通过预期行为检查可以同时成立。

## 这次采集的结果

两档合计发出 7,982 B，记录 242 次有效中断服务，其中 130 次带 IDLE 标志。7,666 B 进入 FIFO，共交付 240 帧。入队差额 316 B 可逐组核对。两次关闭 IDLE 对照各有 30 B 留在环内，两次延迟服务各拒收首圈 128 B。其余场景全部入队。

两档均在损坏的 255 B 输入中拒收 #2 和 #5，记录一次 CRC 错误与一次格式错误。延迟组的两档首字节观测到解除屏蔽分别为 11,003.42 µs 和 1,404.67 µs，首个恢复帧都是 #5。时间根据记录的板端周期按 64 MHz 换算。

## 场景

| 场景 | 目的 |
| --- | --- |
| blind30 / tail30 | 观察相同短帧在关闭与开启 IDLE 时的交付差异。未到达半环阈值时不交付，仍能在 DMA 写入位置看到进度 |
| edge63 / 64 / 65 / 127 / 128 / 129 | 对照半环和整环前后的三个长度，检查重复通知和尾部交付 |
| control / delayed | 延迟首次服务，使 HT、TC 同时挂起。拒收 128 B 后跳过一个同步区间，随后继续接收 |
| clean / damaged | 帧号从 0 开始。对第 2 号翻转数据位，在第 5 号删除一个字节，对照第 3、6 号的恢复交付 |
| split / random17 / random43 / random89 | 主机在帧内拆写、合并多帧、用固定种子改变帧长和切分点 |

HT 与 TC 同时挂起提示历史不唯一。不能把主动拒收的 128 B 直接计作硬件覆盖量。USB 调度会改变 IDLE 的出现次数，所以校验以实际记录的事件和帧边界为准。

## 另采一组

在仓库根目录运行。构建采用 Zig 0.13.0，采集使用 Windows PowerShell、OpenOCD 和 ST-Link。CH340 的 3.3 V 逻辑 TXD 接板上 PA10，地线共地。确认没有其他输出驱动该引脚。此测试只用单向 RX，保留原板供电，串口模块不额外供电。

```sh
python -m bench.f103.stream.build --idle --zig zig
python -m bench.f103.idle.capture tail30 --baud 115200
```

先核对默认打印的计划。下例会暂停目标、覆盖测试所用 SRAM 并在结束时复位，运行中的应用状态将丢失。替换串口和 OpenOCD 路径，使用独立输出目录，保留原始记录。

```sh
python -m bench.f103.idle.capture tail30 --baud 115200 --f103c8 --execute --port COM6 --openocd openocd.exe --out build/new-idle
```
