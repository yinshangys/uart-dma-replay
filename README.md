# ![UART DMA Replay](docs/media/banner.svg)

[English](README.en.md) · [离线工作台](workbench.html) · [公开案例](incidents.html) · [接入指南](docs/API.md) · [诊断规则](docs/TRIAGE.md) · [更新记录](CHANGELOG.md)

**STM32 串口丢了 320 字节，能找到第一次出错的中断吗？** UART DMA Replay 把循环 DMA 的中断、队列和任务读取记录放在同一条时间线上。你可以用 Python 复算实板记录，也可以把 C11 接收组件接入自己的工程。

**收发各 160 B，也可能有 32 B 被读了两次。** 打开工作台的「HAL 实测 → 追踪重复字节」，查看同一段发送数据先后出现在哪两次回调中。也可以运行 `python dma.py explain samples/09-hold.json`。这条[可回放用例](docs/BYTE_ORIGINS.md)使用 F103 实板记录的回调顺序，逐次偏移由模型重建。

## 关掉再打开，返回成功就够了吗？

打开 [Zephyr 关停实验](modem-pipe.html)，先选 11 B，再选 12 B。首轮发送相同的 48 B，第一种情况返回打开成功却没有启动接收。第二种情况可以收，但原版在 NEW 前还交付了 36 B 旧数据。

同一页可以切换到「停收事件迟到」，观察应用究竟收到几次关闭通知。运行 `python -m incidents.zephyrpipe.lifecycle check` 可离线核对结果。要编译固定版本的驱动并运行压力测试，见[执行步骤与边界](incidents/zephyrpipe/LIFECYCLE.md)。

## 用公开问题检查驱动行为

**试试在完成回调里重启接收。** 打开 [STM32C5 回放](incidents.html#c5)，沿着中断执行顺序逐步看。重启返回 `HAL_OK` 后还有一行代码会改写状态。切到「本地验证 · 原帖建议」，看同样的第二帧能否送达。

打开[公开案例](incidents.html)，切换同一输入的两个版本或中断顺序。下表来自主机执行固定提交的 C 代码。外设计数与中断时机由程序设置。

| 公开记录 | 用什么判断 | 主机对照 |
| --- | --- | --- |
| [STM32C5 #15](incidents/c5/README.md) | 回调中重启后第二帧长度 | HAL 2.2.0 重启返回成功，下一帧交付 0 B。按原帖建议移动状态写入后交付 3 B |
| [Zephyr #121235 第 7 节](incidents/zephyrpipe/README.md) | Modem Pipe 重开后读到的内容 | 只发 NEW，却读到 LDNEW。本地候选同时释放排队和半读事件后只读到 NEW |
| [RT-Thread #6547](incidents/rtthread/README.md) | 首次 DMA 接收上报长度 | 连发 160 B，旧版上报 32 B，修复后上报 160 B |
| [Zephyr #68313](incidents/zephyr/README.md) | 缓冲耗尽后能否恢复 | 首批 32 B 都读对，旧版没有重启接收，修复后继续读出 7 B |
| [Betaflight #15912](incidents/betaflight/README.md) | 发送队列可用空间 | 同样只占 10 B，两种抢占分别误报 0 和 1,011 B，修复后均为 1,013 B |
| [STM32H7 #120](incidents/h7/README.md) | IDLE 上报长度 | 同样输入 500 B，抢占时报 2,048 B，延后处理报 500 B |
| [STM32F4 #34](incidents/f4/README.md) | 每段结束的 IDLE 回调 | 两段各 128 B，两个版本都收齐，修复前只报告第一次停顿 |
| [MaJerle #2](incidents/majerle/README.md) | 消费函数每次调用的长度 | 相同的 64 B，修复前调用长度为 32、32、0，修复后为 32、32 |

运行 `python -m incidents check` 即可离线核对。只跑一例可加 `--case c5` 或 `--case zephyrpipe`。要编译上游代码或接入自己的记录，见[复现步骤](incidents/README.md)。[v2.8 验证记录](incidents/VALIDATION-2.8.md)列出两处本地改动的适用条件和对照结果。

## 五分钟回放一次故障

1. 下载并解压完整仓库，用浏览器在本地打开 **[workbench.html](workbench.html)**。无需开发板、服务器或网络。
2. 进入 **逐事件诊断**，选 F407 的 **512 槽**。事件 **10** 中队列首次拒收 64 B。点 **字节首差** 跳到事件 **18**，任务此时才在偏移 512 读到 `0x7A`，预期为 `0x2D`。
3. 切换到 **1,024 槽**。同样的 1,027 B 输入和任务负载下，峰值为 896 槽，所有字节都一致。再打开 **HAL 实测**，对比两种接收策略交付的帧序号。

![F407 的 512 槽队列拒收 5 批，每批 64 B。1,024 槽队列接收全部 1,027 B。](docs/media/fifo.gif)

[静态对照](docs/media/fifo.svg) · [F407 实验记录](bench/rtos/README.md) · 两次独立实测按接收中断序号对齐。第 9 次接收中断对应事件 10，事件号还包括启动和任务读取。动画已放慢。

### 从原始记录复算

在仓库根目录运行。使用 Python 3.10 或更高版本，推荐 3.12。以下命令只用标准库，不访问设备。

```sh
python lab.py check cube
python lab.py check idle
python lab.py check endurance
python triage.py --all --out build/triage
```

打开 `build/triage/index.html`，可逐事件查看 7 组 F407 和 32 组 F103 IDLE 记录。HAL 对照单独复核。故障注入的通过条件包括检出预设故障。要复算同一批输入，使用 `traces.json`。要分析自己的数据，见[记录器](firmware/trace_recorder.h)和[输入格式](docs/TRIAGE.md)。

## CRC 正确，为什么帧会重复？

[STM32F103C8T6 上的 HAL 与 FreeRTOS 对照](bench/f103/cube/README.md)让两种接收策略共用 FIFO 和解码器。`cursor` 根据 HAL 回调的 `Size` 计算环形增量，`checked` 还核对 DMA 剩余计数和边界标志。

**受控覆盖**　发送 8 帧，序号从 0 到 7。延迟中断服务，让 DMA 向 128 B 环写入 160 B，覆盖前 32 B。恢复服务时，回调依次报告 HT、IDLE、TC，`Size` 分别为 64、32、128。两档波特率下的 12 次实测均复现了各自的结果。

| 策略 | 应用收到的帧序号 | 观察结果 |
| --- | --- | --- |
| `cursor` | `4 1 2 3 4 1 2 3 4 5 6 7` | 交付 12 帧，重复帧也通过了 CRC |
| `checked` | `6 7` | 拒收两次，报告一次缺口，重新同步后恢复交付 |

**检查成本**　独立的 56 次实板运行覆盖 30 B 短包、半环和整环边界、分段写入、坏帧与持续接收。下表只取其中每档每种策略 3 次 32 KiB 连续输入的中位数。

| 波特率 | 游标方案 | 检查方案 | 游标周期/B | 检查周期/B |
| ---: | ---: | ---: | ---: | ---: |
| 115,200 Bd | 2.81% | 2.87% | 155.47 | 159.04 |
| 1,000,000 Bd | 22.01% | 22.52% | 155.71 | 159.31 |

在 1 MBd 下，额外检查使接收处理占比增加约 **0.51 个百分点**。占比用 DWT 测得的接收中断和任务处理周期之和除以观测窗口总周期计算，仅覆盖插桩区间。该构建的接收器对象含任务栈共 **3,168 B**，详见[资源核算](docs/CUBE_FOOTPRINT.md)。

## 接入现有工程

![F103 的寄存器级 IDLE 实验。中断把 DMA 数据送入 FIFO，主循环解帧，主机读取 SRAM 记录后离线诊断。](docs/media/architecture.svg)

图中是 [F103 寄存器级 IDLE 实验](bench/f103/idle/TRACE.md)。实线表示接收数据，虚线表示采集的事件。在 HAL 示例中，静态 FreeRTOS 任务负责解帧和恢复。

- **从 C11 核心开始**　查看 [udr_port.h](firmware/udr_port.h) 和[最小示例](firmware/examples/README.md)。DMA 与 UART 中断共用一个串行化的生产端，消费端只设一个。
- **接入 STM32Cube**　按[接入指南](docs/API.md)配置 USART1、循环 DMA 和中断优先级，再接入 [HAL 适配器](firmware/integration/cube_rx.c)及[接收任务](firmware/integration/receiver.c)。上表的 HAL 数据来自 F103。F407 的队列实验使用寄存器级固件。

## F103 实板接线与吞吐

![ST-Link V2 通过 SWD 连接 PA13 和 PA14。CH340 的 3.3 V 逻辑 TXD 接 PA10，三方共地。](docs/media/wiring.svg)

断电后按信号名接线。开发板沿用原有单一供电，CH340 的 RXD 和电源引脚留空，PA9 无需连接。确认 PA10 没有其他输出驱动。ST-Link 通过 SWD 装载 SRAM 程序，采集会复位目标板。操作见[实板实验说明](bench/f103/cube/README.md)。

![CH340 到 F103 的 6 轮 1 MiB 接收实测，1 MBd 档中位数为 90.336 kB/s。](docs/media/throughput.svg)

[速率实验](bench/f103/external/README.md)按首末 DMA 中断计时，包含协议字节和发送间隙。1 MBd 档的 8N1 无间隙参考值为 100 kB/s，引脚采样显示相邻起始位通常相隔约 11 个位时间。

[160 MiB 长测](bench/f103/endurance/README.md)另用固定帧固件，一次打开串口，板端计时 1,859.03 秒。核对 5,242,880 帧，观察到 79 次 16 位序号回绕，未记录序号、载荷、CRC、UART 或 DMA 错误。

## 开发与贡献

```sh
python -m unittest discover -s tests -v
python showcase.py
python tools/media.py --check
```

完整测试需要 C11 编译器。工作台重建至 `build/lab/workbench.html`。ARM 交叉构建使用 Zig 0.13.0，见 [CI 配置](.github/workflows/ci.yml)。[图表来源与重绘](docs/media/README.md)列出了各组数据的计算方法。

[历史实验](HISTORY.md) · [如何参与](CONTRIBUTING.md) · [安全反馈](SECURITY.md) · [MIT 许可证](LICENSE) · [第三方声明](THIRD_PARTY_NOTICES.md)
