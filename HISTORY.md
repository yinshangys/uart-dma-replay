# UART DMA Replay · v1.0 – v1.8

[返回项目首页](README.md) · 下文保留各版本当时的测试条件。v1.9 新增的串口空闲中断实验见 [IDLE 数据](bench/f103/idle/README.md)。

**为什么串口的 17 次中断都到了，应用却少收了 256 字节？**

UART DMA Replay 是一套 STM32 环形 DMA 接收故障复现与离线分析工具。它把中断、任务读取和实际交付的字节放在同一条时间线上，帮助定位从哪里开始出错。随包提供 STM32F407 和 STM32F103 实机记录，无需开发板即可复核。

*Replay UART DMA failures, compare five FreeRTOS receive paths and test a portable C11 receiver. Open [overview.html](overview.html) offline or run `python lab.py check`.*

## v1.8 · 串口设为 1 MBd，为什么每秒只收到 90 kB？

[切换四档实测](external.html) · [复现方法](bench/f103/external/README.md) · [18 轮接收记录](bench/f103/external/data/) · [12 轮引脚计时](bench/f103/external/edges/)

Windows 主机通过 CH340 向 STM32F103C8T6 的 PA10 发送递增序号帧。USART1 RX 和 DMA1 通道 5 将数据交给 C11 接收组件。四档共核对 **6,684,672 B、208,896 帧**，未记录缺口、串口错误、DMA 错误或帧校验失败。用 `python lab.py check external` 可离线复核。

1 MBd 下，三轮 1 MiB 的接收速率中位数为 **90,335.7 B/s**。单独将同一引脚接入 TIM1 输入捕获，发现 180 个相邻起始位间隔中，174 个约为 11 位时间。8N1 无间隔连发每字节占 10 位。多出的时间在引脚上就能观测到，足以解释大部分速率差距。计时实验与接收实验分开运行，采样窗口仅覆盖每轮开头。

## v1.7 · 字节间不留软件停顿，F103 能连续接收多久？

[打开长测与分频偏差对照](continuous.html) · [原始记录与复现步骤](bench/f103/stream/README.md)

在 STM32F103C8T6 上，TIM2 和 DMA 连续切换 PA10 输入偏置，USART1 以 8N1 接收，另一条 DMA 通道将数据交给同一套 C11 组件。**1 MBd 单轮连续接收 10.25 MiB，共 335,872 帧**。首末两个半环中断相隔约 107.48 秒，队列峰值为 64/512 槽。

四档速率、四组分频偏差和长测合计 29 轮，逐帧核对了 491,520 帧。未记录 UART 或 DMA 错误、协议校验失败或数据缺口。用 `python lab.py check continuous` 可离线复核。板内发生器循环发送 4 帧，与接收端共用时钟源。外部独立时钟的对照结果见 v1.8。

## v1.6 · 换到 Cortex-M3 后，缺口从哪一帧恢复？

[打开交互对照](f103.html) · [实测设计和复现步骤](bench/f103/README.md) · [九轮原始记录](bench/f103/data/)

STM32F103C8T6 上复用了同一套 C11 接收组件。用 64 B 环形缓冲接收 32 B 帧。正常时，每轮按序交付 512 帧。延迟中断服务整整一圈后，两个 DMA 标志同时挂起，组件拒收 64 B。解析器用下一帧的结束符重新对齐，从 **#259** 恢复，共交付 509 帧。帧号从 0 起算。

| 实机路径 | 轮数 | 每轮观测 |
| --- | ---: | --- |
| M3 组件自测，软件提供事件 | 3 | 混合事件流 130,782 B，4,096 帧，0 缺口 |
| TIM2 直接触发 DMA1 通道 5 | 3 | 正常和延迟两组共 32,768 B，逐字节相符 |
| PA10 弱上下拉产生串行位流，USART1 接收后触发 DMA | 3 | 每轮 32,768 B，未记录 UART 错误，均从 #259 恢复 |

测试程序只在 SRAM 中运行。v1.6 的串口测试用板内同一时钟逐字节生成信号，验证 USART 接收和 DMA 缺口处理。持续接收结果见 v1.7，独立时钟和外部线路见 v1.8。上述实验均未启用串口 IDLE 中断。用 `python lab.py check f103` 单独复核这九轮记录。

## v1.5 · 发送不停顿，接收能否自行恢复？

在 1 MBd 下让 RX DMA 短暂停止，TX DMA 继续发送。两次过载各少收 11 B，第一次只影响 #4，第二次跨越 #15 和 #16。看 [实板回放](overview.html) 的第 47 轮，点击两次过载记录，比较缺口位置与交付延迟。

![KW407A 持续发送下的两次过载与恢复首帧](docs/overrun.png)

- **硬件恢复** · 三档共 144 轮，真实触发 144 次 USART ORE。每个缺口后都恢复了有效帧。1 MBd 下，重启接收中位耗时 18.31 µs，首个后续有效帧交付中位耗时 1.255 ms。
- **组件性能** · 初版在首个周期发生 51 次 FIFO 拒收。精简默认解码路径后，队列仍为 512 槽，1 MBd 连续核对 10,747,904 B，峰值 65 槽，无额外漏收。[失败证据与长测口径](bench/rtos/LIVE.md)
- **移植** · [C11 接收接口](firmware/udr_port.h) 使用静态缓冲，支持自定义帧解析、故障重试和接收统计。使用时请保留配套头文件。见 [裸机、FreeRTOS 和 STM32F4 HAL 接入示例](firmware/examples/README.md)。

本板采用共享时钟的 USART1 PB6 单线自收。长测使用重复的固定向量，在协议层预设了 1,280 个应跳过的帧。板端使用寄存器配合 FreeRTOS。独立 USB-TTL 链路和 HAL 硬件接入留待后续验证。

### 离线复核

```sh
python lab.py check
python bench/port_compare.py
python overview.py
```

三条命令只读本地归档，使用 Python 标准库。第一条生成逐轮数据、故障和性能表，第二条核对初版失败及优化后长测，第三条从证据重建 `build/lab/overview.html`。每组实验独立统计。

## v1.4 · 性能、容量和长测

- [五种路径性能对照](bench/rtos/PERF.md) 采用同一条 1,066 B 流。两种编译配置下各运行 45 轮，含启动、调度和采集开销。
- [连续长测](bench/rtos/SOAK.md) 在 1 MBd 下循环发送同一测试向量，连续比对 10,747,904 B，验证 768 段协议错误后的恢复。
- [静态资源复算](docs/FOOTPRINT.md) 分开核算独立核心、完整实验镜像和采集区。运行 `python lab.py check` 复核新实验，`python footprint.py build --out build/footprint` 重建四个核心。

## v1.3 · 断流与外设错误

[故障恢复实验](bench/rtos/RESILIENCE.md) 覆盖 144 轮、162 个断流点，有 90 次 ORE 或 FE 寄存器置位记录。其余为静默窗口和软件注入。执行 `python lab.py check resilience` 可复核原始采集、镜像、日志和恢复时序。

## v1.2 · 断流后，从哪一帧恢复？

在 1 MBd 下连续注入两次中断延迟。第二次报警后仅过了 33 µs，应用就交付了 #13。这一帧的数据在断流前已经到达。真正跨过缺口的是 #18，距报警约 1.42 ms。

![两次中断延迟下的断流区间、帧序号与恢复时间](docs/recovery.png)

打开 [帧恢复回放](recovery.html)，选中 #13 和 #18 对照交付时刻。也可以切到场景 10，看队列满时怎样保住已经入队的好帧，再切到「缓冲区试算」调整容量。

- [接收端 C 代码](firmware/rx_recovery.h) 将断流标记和下一块数据一起入队。任务按顺序保留完整帧、跳过残片，用 COBS 分隔和 CRC-16 校验恢复同步。
- KW407A 实测 6 档速率 × 16 个场景。18 轮完整交付，78 轮异常中共出现 102 段缺帧，每段后都恢复了有效帧。共发送 2,496 帧，应用交付 2,144 帧，逐帧核对序号和载荷全部一致。
- [实测记录与重跑步骤](bench/rtos/RECOVERY.md) · [DMA 与 FIFO 试算](docs/SIZING.md) · [可选 USB-TTL 发流与旁听](docs/SERIAL.md)。这组 F407 结果采用 USART1 单线自收，外接 CH340 的 F103 结果见 v1.8。

```sh
python recovery.py check
python bench/rtos/recovery_audit.py
python sizing.py check --out build/sizing
```

三条命令可离线执行。第一条在 `build/recovery/check` 输出 HTML、JSON 和五张 CSV。第二条只用 Python 标准库复核六份 SRAM 原始报告。第三条整理早期任务负载与中断延迟实验，供选型对照。

## v1.1 · 中断延迟实验

打开 [首次中断回放](gate.html)，看相邻两档实测为何相差 128 B。1 MBd 下，两次读出的中断标志都只有 HT，后一次读取 NDTR 时写指针已回到起点。此时队列还有空位，位置差却把整圈算成了零。

![延迟扫描与相邻采样对比](docs/irq-delay.png)

- 延迟扫描共 162 次，重现 39 次整圈漏读。单看 HT 和 TC 是否合并会漏掉其中 5 次。
- 换三档速率，把 [C 判定器](firmware/rx_window.h) 放到中断中实测。54 次传输中 13 次报警，逐字节核对后 13 次确有丢失，另 41 次收齐。判定器用于发现风险，数据恢复由上层协议负责。
- 在根目录运行 `python gate.py check` 可生成离线页面和三张 CSV。完整数据、独立审计和上板步骤见 [中断延迟实验](bench/rtos/GATE.md)。

*Run `python gate.py check` to inspect 162 delayed-interrupt captures and 54 separate on-target monitor trials. The monitor detected all 13 observed losses on the second sweep. The diagnostic firmware continues receiving so each decision can be checked against the actual bytes.*

## 任务延迟实验

![FreeRTOS 实机回放。四种接收策略、IRQ 与任务时序、首差字节和分段长测](docs/kw407a.png)

## 两分钟看懂故障

解压后用浏览器打开 [index.html](index.html)。页面独立运行，不需要联网或启动服务器。

1. 保持默认的 **1,000,000 Bd、负载 224**。高优先级任务在首次半满中断后忙等约 2.24 ms。DMA 在这段时间里继续写入。
2. 点击 **仅通知**。接收任务被推迟，第一次运行时写指针已经绕过两圈。17 次通知全部送达，应用只拿到 771 / 1,027 B。通知保存了发生次数，缓冲区没有保留所有历史字节。
3. 点击 **128 B FIFO**。中断把数据搬入队列。第三次中断开始拒绝新块，最后少了 192 B，队列也报告丢弃 192 B。选择 **512 B** 或 **1024 B**，本例完整交付。
4. 把负载切至 **736**。512 B 队列少收 320 B。1,024 B 队列收齐，峰值为 896 B。这次测试的最大负载只在首个半满中断后施加一次。

## 实机结果

STM32F407 · FreeRTOS V11.2.0 · USART1 PB6 单线自收 · 128 B 环形 DMA · 8N1。测试 115,200、460,800、1,000,000 三档标称波特率，每档 6 个负载点、4 种策略，每个组合运行 3 次。以下统计去除追加实验中重复的控制组，保留三轮结果。

| 接收策略 | 逐字节一致 | 累计少交付 | FIFO 记录丢弃 |
|---|---:|---:|---:|
| 中断仅通知，任务读 NDTR | 18 / 54 | 14,976 B | 无 FIFO |
| 中断搬入 128 B FIFO | 24 / 54 | 11,136 B | 11,136 B |
| 中断搬入 512 B FIFO | 42 / 54 | 2,688 B | 2,688 B |
| 中断搬入 1,024 B FIFO | **54 / 54** | **0 B** | **0 B** |

这些负载是为触发故障而选取的，比例不用于估计现场故障率。容量扩大需要额外 SRAM。峰值随线速、任务阻塞时间、ISR 搬运时间和消费者进度变化。若平均消费速度长期低于到达速度，增大 FIFO 只能推迟溢出。

**分段长测另行统计**。使用 512 B FIFO、负载 224，在 1,000,000 Bd 下发送 512 段，每段 16,387 B。板上逐字节核对共 8,390,144 B，未检测到差异或队列丢弃。段内计时合计约 83.97 秒，段间有生成与比对开销。另有主测试 9 段对照，页面合计显示 521 段。每次运行保存所有段的计数和耗时，保留末段的原始收发流。单线自收的收发共用时钟，外部设备的时钟偏差与线路质量仍需单独测试。

## 复核与诊断

下列命令在项目根目录运行。存档复核和故障诊断只用 Python 标准库，建议使用 Python 3.11 或 3.12。

```sh
python rtos.py check
python bench/rtos/audit.py
python diagnose.py samples/04-rescue.json
```

第一条核对固件、日志和转储，生成 `build/rtos/check/` 中的网页和 CSV。第二条用独立实现重算中断进度、队列读写、交付内容以及计数。第三条演示一次位置异常后被及时补交的记录。

有自己的发送流与应用交付流时，可直接诊断两个二进制文件。诊断返回 0 表示一致，1 表示发现差异。详细说明见 [DIAGNOSIS.md](DIAGNOSIS.md)。

```sh
python diagnose.py --tx sent.bin --rx delivered.bin --ring 128 --json
```

## 从源码入手

| 目标 | 入口 |
|---|---|
| 在 KW407A 上复现、读懂统计口径 | [FreeRTOS 实验指南](bench/rtos/README.md) · [板端固件](bench/rtos/main.c) |
| 把 FIFO 移植到自己的工程 | [C11 单生产者单消费者 FIFO](firmware/rx_fifo.h) · [主机边界测试](firmware/test_rx_fifo.c) |
| 看懂 11 B 为何交付了 30 B | [乱序回调实机回放](kw407a.html) · [取数算法](bench/cursor.c) |
| 估算中断延迟和接收环的关系 | [连续收发回放与容量计算器](stress.html) · [双 DMA 实验](bench/STREAM.md) |
| 比较三个开源工程和历史 HAL 问题 | [实现对照](compare.html) · [实验与接入指南](EXPERIMENTS.md) |
| 给自有 C 接收器搜索反例 | [接口约定](rx.h) · [示例](examples/) · [回放查看器](viewer.html) |
| 从源码重建并核对 ARM 实测镜像 | `python rebuild.py`，使用 Zig 0.13.0，设置 `ARM_CC` 为 `zig cc` |
| 运行离线回归 | `python -m unittest discover -s tests -v`，主机测试需要 C11 编译器 |

主机编译器可用环境变量 `CC` 指定，例如 Linux 下的 `gcc`，或 Windows PowerShell 下的 `$env:CC = 'zig cc'`。用到上游源文件的扩展对照和 ARM 指令模拟另有依赖，详见 [实验指南](EXPERIMENTS.md)。

## 复现范围

v1.0.1 增加读取时序和长段计数校验、OpenOCD 日志配对、超时日志保存、原始事件字段保留与提前交付告警。旧对照实验的 [v0.5 引擎快照](ports/reference/engine-v0.5.txt) 保持原摘要，自动测试同时比较当前的事件生成、接收调用和字节判定逻辑。

v1.5 的 `python rebuild.py` 用 Zig 0.13.0 从源码重编 51 个实机镜像，逐项比较可加载的 SRAM 字节及 85 条归档回读摘要。其中包含一份专门保留的过载失败镜像。复编和离线检查均不连接开发板。

## 来源和授权

FreeRTOS-Kernel 的最小源码子集随包提供，保留 [上游 MIT 许可](vendor/FreeRTOS-Kernel/LICENSE.md) 和 [版本、校验记录](vendor/FreeRTOS-Kernel/UPSTREAM.md)。STM32Cube、MaJerle 等对照工程的实现及归属见 [ports](ports/)。移植前请核对各组件的授权和硬件配置。
