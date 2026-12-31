# STM32F103C8T6 连续串口接收

[离线结果页](../../../continuous.html) · [29 轮原始记录](data/) · [板端代码](continuous.c) · [独立解析器](check.py)

v1.6 验证了接收缺口后的恢复位置。这里去掉每字节之间的软件停顿，测量持续接收时的逐帧交付、队列占用和中断间隔。给出的 29 轮均为板内同源时钟测试。独立时钟和外部线路的结果见 [v1.8 CH340 实测](../external/README.md)。

## 测量结果

| 接收设置 | 发送每位的定时器周期数 | 每轮字节数 | 通过轮数 |
| --- | --- | ---: | ---: |
| 115200、250000、500000、1000000 Bd | 556、256、128、64 | 32,768 | 各 3，共 12 |
| 115200 Bd，接收 BRR 固定为 556 | 545、567 | 32,768 | 各 3，共 6 |
| 1000000 Bd，接收 BRR 固定为 64 | 63、65 | 32,768 | 各 3，共 6 |
| 115200 Bd | 556 | 1,048,576 | 1 |
| 1000000 Bd | 64 | 1,048,576 | 3 |
| 1000000 Bd | 64 | 10,747,904 | 1 |

合计 **15,728,640 B，491,520 帧**。各轮 DMA 半传输和完成次数相符，队列峰值为 64/512 槽。板端未记录串口错误、DMA 传输错误、缺口、FIFO 拒收、帧格式或校验错误、序号或载荷不符。

[最长一轮](data/local-1000000-10747904-64-r1/) 接收 335,872 帧，共发生 167,936 次半环中断。第一次中断已收到 64 B，至最后一次中断又收到 10,747,840 B。两者相隔 6,878,617,600 个 CPU 周期，按标称 64 MHz 折算为 107.4784 s。由计时区间内的字节数得到约 100,000 B/s，其中每 32 B 包含 24 B 应用载荷，约合 75,000 B/s。运行时间不包括主机下载和复位。

## 板内信号和测量边界

- HSI 除以 2 后经 PLL 倍频至标称 64 MHz。APB2 和 TIM2 均按 64 MHz 计算。TIM2 更新事件触发 DMA1 通道 2，将 1,280 个 32 位字循环写入 GPIOA BSRR，改变 PA10 输入的弱上拉或弱下拉。每字节 1 个起始位、8 个数据位和 1 个停止位，无额外空闲位。PA9 不参与。
- USART1 RX 触发 DMA1 通道 5，环形缓冲区为 128 B。HT 和 TC 每 64 B 交替触发。中断调用 [udr_port_irq](../../../firmware/udr_port.h)，主循环取出数据、解码 COBS、校验 CRC-16 并核对每帧序号和 24 B 载荷。板内序号循环为 0、1、2、3。相同的四帧重复出现，单凭序号无法识别整组重复或消失，需结合中断次数、DMA 标志和总周期数核对。
- 发送相对接收的分频偏差为 `BRR / ticks - 1`。115200 档约为 +2.018% 和 −1.940%，1 MBd 档约为 +1.587% 和 −1.538%。这四个点只说明所测配置的表现。时钟仍然同源，外部链路另见 v1.8。本实验未测定最大容许误差。
- DWT 逐次计算相邻中断的无符号 32 位差，累计至 64 位，覆盖计数器回卷。首个中断单独记录。DWT 与发生器同源，时间按标称频率折算。IDLE 只在 DMA 中断中采样状态位，不作为空闲事件计数或本轮接收条件。

## 无硬件复核

在仓库根目录执行。前三条命令只用 Python 标准库。第三条在 `build/lab/continuous.html` 生成可离线打开的页面。

~~~sh
python lab.py check continuous
python -m bench.f103.stream.check
python -m bench.f103.stream.page
python -m unittest discover -s tests -v
~~~

每轮保留固件 `firmware.bin`、SRAM 回读 `readback.bin`、32 B 配置 `config.bin`、OpenOCD 记录 `run.log` 和 384 B 结果 `report.bin`。解析器按固定的 29 轮清单核对映像摘要、回读、配置、日志内存转储、寄存器、计数与时间，并独立生成最后 4 帧核对接收环尾部。归档保存的是板端统计和末尾 128 B，没有保存整段 15 MiB 的逐字节副本。

## 在板上复现

使用 Zig 0.13.0、OpenOCD 与 ST-Link SWD。在测试板上执行会打断当前应用并重用 SRAM。程序加载到 0x20000000，升频时只调整 Flash 等待周期，不擦写 Flash。采集正常结束后复位运行原程序。工具会核对芯片 ID、容量、启动映射和已验证的映像摘要。

~~~sh
python -m bench.f103.stream.build --zig zig
python -m bench.f103.stream.build --zig zig --soak
python -m bench.f103.stream.build --zig zig --external
python -m bench.f103.stream.capture local --baud 1000000 --nbytes 10747904
python -m bench.f103.stream.capture external --baud 115200 --nbytes 32768
~~~

上面最后两条仅预览指令，不访问设备。板内普通、板内长测和外接纯接收使用三份不同映像。仅在已确认板型、PA10 无外接信号且允许复位时才执行以下板内命令。使用 `--ticks 63` 等设置会改变发送周期，接收 BRR 保持不变。

~~~sh
python -m bench.f103.stream.capture local --baud 1000000 --nbytes 10747904 --execute --f103c8 --pa10-free
python -m bench.f103.stream.capture local --baud 1000000 --nbytes 32768 --ticks 63 --execute --f103c8 --pa10-free
~~~

### 外接独立时钟复测

断电接线，使用已确认的 **3.3 V TTL** 模块。模块 TXD 接 PA10，GND 接 GND，VCC 和 RXD 留空。保留原有板端供电和 ST-Link。模块接入时只用 external 模式。以下示例中的 COM5 需换成实际核对过的 USB 转串口端口。

~~~sh
python -m bench.f103.stream.capture external --baud 115200 --nbytes 32768 --port COM5 --f103c8 --execute --out build/external-runs
python -m bench.f103.stream.check --case build/external-runs/external-115200-32768-0-r1
~~~

外接映像将 PA10 设为浮空输入，编译时去掉板内波形发生器。接收端就绪后，主机才打开端口并发送从 0 递增的 1,024 帧。工具同时核对 [发送端回执](../external/README.md) 和板端报告。主机写入成功本身不能证明接收成功。USB 侧可能在字节间停顿，首末中断间的实测速率会反映这些停顿。外接记录与板内矩阵分目录保存。同一配置再测请加 `--run 2` 等参数，避免覆盖已有记录。
