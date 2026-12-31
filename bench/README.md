# 在 KW407A 上复现 UART DMA 回调乱序

## 先看实测数据

[kw407a](kw407a/) 保存了 5 档标称波特率各 3 份 SRAM 报告、对应的 OpenOCD 日志和每档的 ELF。文件名中的 `r1`、`r2`、`r3` 表示分别加载运行的三轮。同一档的三份报告完全一致，分析结果按 80 种不同工况计数。每轮 16 次收发、48 次中断，两个接收器各输出一组记录。全部命令从仓库根目录执行。

```sh
python board.py results --baud 19200 --repeat 1
python bench/kw407a/audit.py
python -m unittest discover -s tests -p test_kw407a.py
```

第一条会生成 `build/board/19200-r1/replay.html`，与 [预生成页](../kw407a.html) 一致。第二条独立计算每次回调应该交付的字节，汇总时包括重复轮次。第三条按 [清单](kw407a/sessions.csv) 对照所有文件。清单中的时间是采集文件的 UTC 时间，固件摘要是 ELF 提取出的载荷及板上回读通过比对后的共同值。日志做了本地路径清理。

## 上板操作

实测设备为 KW407A、STM32F407、ST-Link V2 和 OpenOCD 0.12.0。目标板复位使用 16 MHz HSI。测试会复位芯片、占用 SRAM，需要原应用允许中断运行。命令中没有 Flash 编程和擦除。请只加载可信的 ELF 文件。

1. 断电核对板型和引脚。**PB6 保持空闲，无需跳线**，断开占用它的摄像头、OLED 或外部信号源。PB7 保持复位配置。按板卡与调试器说明连接 SWD 和供电，只连接一个目标。调试器使用 SWDIO、SWCLK、GND，按型号接目标电压参考和 NRST。
2. 确认能运行 OpenOCD，或用 `--openocd` 指定可执行文件。预览不会访问设备。第二条才会复位并运行板上测试。可选波特率为 9600、19200、38400、57600、115200。**请保留 --baud 参数**，省略该参数会选择双引脚跳线固件。
3. 采集成功后自动执行 `reset run` 恢复正常启动。如果调试意外中断，检查日志后可手动复位。设备 ID 仅用于识别芯片系列。

```sh
python board.py capture --target f407 --baud 19200 --preview
python board.py capture --target f407 --baud 19200
```

板端程序从 `0x20000000` 启动。OpenOCD 载入目标配置前设置 `WORKAREASIZE 0`，避免校验程序占用起始向量表。实测日志中可能出现工作区不足 52 字节的警告，随后会走回读校验。工具还会把载荷独立读回并逐字节比对。程序运行 1.5 秒后调试器暂停目标，从 `0x20008000` 读回 8,256 字节。报告包括 64 字节头和 16 条各 512 字节的试验记录。

默认使用随包固件。重新构建需要 Arm GNU Toolchain 或 Zig，通过 PATH 或环境变量 `ARM_CC` 选择编译器。第二条在连接好目标后才运行。

```sh
python board.py build --baud 19200
python board.py capture --target f407 --baud 19200 --elf build/board/pb6-19200.elf
```

## 采集原理与限制

- **单线自收**　PB6 配置为 AF7、开漏、内部上拉。固件先检查线路空闲电平。USART1 采用 8N1，设置 HDSEL、DMAR、TE、RE。实测记录的 CR1 为 `0x201c`，CR3 为 `0x48`。接收端使用 DMA2 Stream 2 Channel 4，20 字节循环区。每写一个字节都等待 NDTR 更新并检查 DMA 刚写入的槽位。
- **中断顺序**　先前的半圈边界及时处理。到最后一个边界时用 PRIMASK 暂缓执行，等实际 HT 或 TC 与 IDLE 同时挂起。记录 ISPR1 中两位的掩码 `0x04000020`、DMA 标志、串口状态和 NDTR。交换两个中断的子优先级（0x10、0x20），解除屏蔽后由 NVIC 仲裁。ISR 串行执行。两路中断由外设产生。
- **结果边界**　这是带暂停的自收测试，两种算法共用同一时刻的 DMA 数据。未测连续外部发送、嵌套抢占或复制时数据被覆盖。五档是根据 16 MHz 和 BRR 设置的标称值。没有通过示波器测量位宽。
- **周期记录**　使用 DWT 记录事件及调用周期。先调用 Size，再调用包含读取 NDTR 的接收器，保留读取开销。两种方法可能复制不同数量的字节，周期数只用于检查具体事件。

## 导出与判定

每次采集新建 `build/board/型号-时间/`，包含原始转储、固件回读、日志与分析结果。可以用 `python board.py analyze capture.bin --out results` 单独解码。解码与核验仅使用 Python 标准库。

- `trials.csv` 包含发送长度、优先级、挂起状态、交付总数及首差偏移。`events.csv` 保存中断顺序、NDTR 和原始周期。`report.json` 记录摘要及统计。`traces/` 下的 32 份 JSON 均可导入 [viewer.html](../viewer.html)。
- 返回 0 表示逐次交付与预期一致，包括预期会多交付的 Size 反例。返回 1 表示有效报告与预期不同，保留结果供检查。返回 2 表示编译、设备或记录检查失败。固件错误 4 对应接收超时，7 或 8 对应中断等待超时，14 对应 PB6 未处于空闲高电平。

## 可选的双引脚模式和模拟

UDR8 是原有 PB6 到 PB7 跳线模式，19,200 波特率。该模式已在 [Unicorn 外设模型](model.py) 中验证，未在本次实机矩阵内测试。模拟使用 `0xFEED` 标记并禁用周期统计。脚本提供寄存器、DMA 写入和中断调用时点，未模拟异常压栈、尾链或总线时延。

```sh
python board.py build
python -m pip install -r bench/requirements.txt
python board.py simulate --elf build/board/f4.elf
python board.py capture --target f407 --preview
```

若选用该模式，在断电状态下确认两脚空闲后短接 PB6 和 PB7，再上电运行最后一条并去掉 `--preview`。F446RE 可改用 `--target f446`。双引脚模式成功采集后目标保持 `reset halt`，先断电移除跳线再正常上电。

## 参考资料

- [KW407A 原理图 v1.4](https://gitee.com/KevinWWW/Take_you_read_STM32Cube_efficient_development_tutorial/blob/master/KW407A%E5%8E%9F%E7%90%86%E5%9B%BE_v1.4.pdf) · [RM0090 单线半双工模式](https://www.st.com/resource/en/reference_manual/DM00031020.pdf#page=999)
- [F407 复用表](https://www.st.com/resource/en/datasheet/stm32f407ve.pdf#page=65) · [RM0090 DMA2 请求映射](https://www.st.com/resource/en/reference_manual/DM00031020.pdf#page=311)
- [F446 复用表](https://www.st.com/resource/en/datasheet/stm32f446re.pdf#page=59) · [RM0390 DMA2 请求映射](https://www.st.com/resource/en/reference_manual/dm00135183.pdf#page=204) · [NUCLEO 引脚图](https://www.st.com/resource/en/user_manual/um1724-.pdf#page=59)
- [Cortex-M4 中断优先级](https://www.st.com/resource/en/programming_manual/DM00046982-.pdf#page=229) · [OpenOCD 内存及映像命令](https://openocd.org/doc/html/General-Commands.html)
