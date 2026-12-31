# CH340 发送，STM32F103 接收

[离线对照页](../../../external.html) · [18 轮串口接收](data/) · [12 轮引脚计时](edges/) · [接收固件](../stream/continuous.c) · [计时固件](timing.c)

## 1 MBd 档的字节去了哪里？

电脑通过 CH340（COM6）发出 8N1 字节流。STM32F103C8T6 从 PA10 经 USART1 RX、DMA1 通道 5 和 128 B 循环缓冲区接收。每 64 B 触发一次半传输或完成中断。主循环用项目的 [C11 组件](../../../firmware/udr_port.h) 解码并逐帧核对。发送和接收各有独立时钟。外接固件编译时已去掉板内信号发生器。

| 设置（Bd） | 32 KiB 轮数 | 1 MiB 轮数 | 1 MiB 接收速率（B/s） | 1 MiB 首末中断间隔（s） |
| ---: | ---: | ---: | ---: | ---: |
| 115,200 | 3 | 1 | 11,545.1 | 90.8190 |
| 250,000 | 3 | 1 | 25,012.1 | 41.9202 |
| 500,000 | 3 | 1 | 49,743.7 | 21.0783 |
| 1,000,000 | 3 | 3 | 90,335.7 | 11.6068 |

同档多轮取中位数。共核对 6,684,672 B（6.375 MiB），208,896 帧，104,448 次 DMA 中断，队列占用峰值 64/512 槽。未记录 UART 或 DMA 错误、FIFO 拒收、缺口、协议校验失败或内容差异。每轮帧号从 0 开始，1 MiB 末帧为 32,767。每帧在线路上占 32 B，载荷 24 B，故 1 MBd 长测的有效载荷速率约为 67,752 B/s。

计时按标称 64 MHz 折算，取首个与末个半环中断的时间差。首个 64 B 已收到，速率的分子为总字节数减 64。每次用无符号 32 位差累加为 64 位，覆盖 115200 长测期间的计数器回卷。主机启动和打开串口所花时间不在分母内。实测值可以因时钟偏差和分频取整而略超理论值。

### 量一下起始位之间的距离

1 MBd、8N1 无额外间隔时，每字节占 10 位，参考值为 100,000 B/s。三轮长测的最快一次 64 B 间隔也用了 705.375 µs，长于参考值 640 µs。仅靠偶发长停顿解释不了这种普遍差距。

保持两根线不动，改用独立的 TIM1_CH3 输入捕获实验。每档各测 3 轮，主机每轮发 4096 B 相同参考流，定时器锁存开头 144 个下降沿。脚本按已知 COBS 序列推导起始位及数据位的下降沿，用字节内的间隔估算位宽，用相邻起始位间隔估算字节周期。每轮包含 60 个完整起始位间隔。DWT 首末时间差用于排除相邻捕获间遗漏整圈计数的情况。[分析代码](timing.py) 同时检查过捕获标志、寄存器、日志和回读。

| 设置（Bd） | 每位周期数 | 相邻起始位间的周期数 | 额外间隔（位时间） |
| ---: | ---: | ---: | ---: |
| 115,200 | 554.328 | 5,543.25 | 约 0 |
| 250,000 | 255.872 | 2,558.53 | 约 0 |
| 500,000 | 127.924 | 1,283.60 | 0.033 |
| 1,000,000 | 63.972 | 704.62 | 1.015 |

各列为三轮中位数。额外间隔按每轮平均字节周期除以位宽再减 10 得出，微小负值来自测量分辨率等误差。最高档 **174/180 个起始位间隔处在 11±0.1 位时间内**。短窗按 64 MHz 折合约 90,830 B/s，与 1 MiB 长测中位数相差约 0.55%。大部分吞吐差距在 PA10 信号上已经可见。

这 12 轮只测开头的边沿，未计入上面的接收量。边沿时间无法区分延长停止位和额外空闲，也无法定位到应用、驱动、USB 调度或转换芯片中的某一环节。结论限于本次接线与配置。IDLE 状态位的采样次数不等同于空闲事件数。

## 离线复核和复现

在项目根目录执行。第一条同时检查两套档案。主机的写入回执、固件与回读、32 B 配置、384 B 板端报告和 OpenOCD 日志均保留，接收报告只保存最后 128 B 原始数据，其余帧由板端在线核对。主机回执中的 `board_verified: false` 表示发送端只对本地写入负责，板端结果由独立脚本判定。

~~~sh
python lab.py check external
python -m bench.f103.external.audit
python -m bench.f103.external.timing
python -m bench.f103.external.page
~~~

实板使用 Zig 0.13.0、xPack OpenOCD 0.12.0 和 ST-Link SWD。断电后将 3.3 V TTL 模块的 TXD 接 PA10，GND 接 GND，保持板上供电方式，VCC 与 RXD 留空。外接期间只运行 external 和 edges 两种采集。以下命令只编译和预览，不接触设备。

~~~sh
python -m bench.f103.stream.build --external --zig zig
python -m bench.f103.stream.build --edges --zig zig
python -m bench.f103.stream.capture external --baud 1000000 --nbytes 1048576
python -m bench.f103.stream.capture edges --baud 1000000 --nbytes 4096
~~~

核对端口、芯片和接线后，用下面的方式采集。COM6 是本次端口，复测时请替换。脚本会复位并使用 SRAM，板端就绪后才发送，正常结束后重新运行原程序。它核对固件摘要和板型，拒绝覆盖同一轮记录。重复时指定 `--run 2` 或 `--run 3`。接收和计时分目录，均可用上面的审计脚本加目录参数检查整组，单轮用如下指令。

~~~sh
python -m bench.f103.stream.capture external --baud 1000000 --nbytes 1048576 --port COM6 --execute --f103c8 --out build/rx
python -m bench.f103.stream.capture edges --baud 1000000 --nbytes 4096 --port COM6 --execute --f103c8 --out build/timing
python -m bench.f103.stream.check --case build/rx/external-1000000-1048576-0-r1
python -m bench.f103.external.timing --case build/timing/edges-1000000-4096-0-r1
~~~

## 单独使用主机发送器

发送端可独立使用。接收端需另行就绪，先让板端启用 USART1 RX 和环形 DMA，再开始发送。板内 PA10 偏置发生器测试时应断开外部信号。

## 离线检查

从项目根目录运行以下命令。两条命令均不访问实体串口。

~~~sh
python -m bench.f103.external.stream reference --nbytes 32768
python -m unittest discover -s tests -p test_f103_external.py -v
~~~

默认参考流为 32,768 B，共 1,024 帧，SHA-256 为 `26cc2c18a5cf5604926a73f295fef9f23a7151d04ca9096de5cc3e92b2e4ba81`。每帧 32 B，序号从 0 递增。帧头为 0xA5、小端 16 位序号和载荷长度 24，随后是 24 B 载荷及小端 CRC-16/CCITT-FALSE，整体经过 COBS 编码并以零收尾。载荷中第 j 个字节为 `(seq × 19 + j × 73) % 11`。

## 显式发送

以下示例会打开指定端口。请把 COM5 替换为已核对的 USB 转串口端口，仅在板端准备好接收对应波特率和数据量后执行。

~~~sh
python -m bench.f103.external.stream send --port COM5 --baud 115200 --nbytes 32768
~~~

- 使用 8N1，无流控。支持 115200、250000、500000、1000000 Bd。数据量为 4,096 到 1,048,576 B 之间的 128 B 整数倍。
- 默认优先使用 pyserial。Windows 上未安装 pyserial 时使用系统 PowerShell 和 .NET SerialPort。可通过 `--backend pyserial` 或 `--backend powershell` 显式选择。
- 模块不扫描串口，不接受 COM1。一次发送失败后不切换端口或后端重发。超时和断连可能已写入部分数据，重试前应重新准备板端。
- 回执中 `host_complete` 表示主机写入返回且驱动输出队列已排空。`sha256` 标识主机参考字节。`elapsed_ms` 包括打开端口和后端启动等开销。这里只发送数据，`board_verified` 始终为 false。实际接收数量和错误需由板端记录复核。

## Python 调用

~~~python
from bench.f103.external.stream import make_stream, reference, send

payload = make_stream(32768)
expected = reference(32768)
# 仅在外部端口、波特率和接收端就绪状态已确认后调用。
# receipt = send("COM5", 115200, 32768, backend="auto")
~~~
