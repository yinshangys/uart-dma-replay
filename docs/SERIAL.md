# 外部 USB-TTL 发流与离线核对

[serial_link.py](../serial_link.py) 每次生成一条固定流。只有 `send` 会打开指定端口。生成、审核和测试只用 Python 标准库，均可离线运行。

## 先用文件复核

在项目根目录运行。生成命令只新建文件，重跑时请换用新文件名。

```sh
python serial_link.py generate clean.bin
python serial_link.py audit clean.bin
python serial_link.py generate bad-crc.bin --fault crc --frame 12
python serial_link.py audit bad-crc.bin
python serial_link.py generate joined.bin --fault delimiter --frame 12
python serial_link.py audit joined.bin
```

| 文件 | 字节数 | 有效帧 | 审核结果 |
| --- | ---: | ---: | --- |
| clean.bin | 1066 | 26 | 0 到 25 连续，退出码 0 |
| bad-crc.bin | 1066 | 25 | 序号 12 的 CRC 最低位翻转，从 13 恢复，退出码 1 |
| joined.bin | 1065 | 24 | 去掉序号 12 后的分隔符，12 与 13 合并，14 起恢复，退出码 1 |

`audit` 始终以干净流为基准。即使故障是刻意注入的，也会报错。序号和偏移均从 0 开始。可选故障位置为 0 到 25，默认 12。去掉最后一帧的分隔符只会留下一个未结束的包。

### 与板端 UDR3 实验对照

主机和板端的干净流逐字节相同。故障注入刻意覆盖两种变体。主机 `crc` 翻转 CRC 低字节的最低位，`delimiter` 删除终止零字节。[板端固件](../bench/rtos/recovery.c) 翻转 CRC 高字节的最低位，或将分隔符从 `00` 改成 `01`，每轮均保持 1066 字节。两者的故障流不能直接逐字节互换。

运行 `python bench/rtos/recovery_audit.py` 可独立核对六份 UDR3 原始采集。也可在命令后给出单个 UDR3 文件路径。该工具会核对寄存器、任务记录、接收字节和上层交付帧。上面的 `serial_link.py audit` 只处理一条裸字节流。

## 发送一条流

需要实际发送时，在当前 Python 环境安装 `pyserial`。先确认外部 USB-TTL 适配器的端口、接收固件的波特率和接收就绪状态。下面两项占位符都需替换，工具不会枚举或猜测端口。

```sh
python -m pip install pyserial
python serial_link.py send --port PORT_NAME --baud BAUD_RATE
```

串口参数为 8N1，关闭软件和硬件流控。可在命令后加 `--fault crc --frame 12` 或 `--fault delimiter --frame 12`。每次只发一条流，遇到短写会续写剩余字节。USB 调度可能在字节间产生间隙。

- `host_written_bytes` 记录主机串口写入并执行 `flush()` 后的字节数。脚本不读回设备，`receiver_verified` 固定为 `false`。
- 要核对接收端，请单独保存同一次实验中接收端实际交付的完整二进制流，保留所有零分隔符，运行 `python serial_link.py audit captured.bin`。输入不能混入日志文本、容器头或其他轮次的数据。
- `sequences` 按出现顺序列出有效帧，`missing` 列出未通过校验或缺失的序号。重复和乱序也会令 `ok` 为 `false`，即使 `missing` 和 `errors` 都为空。`errors` 只记录坏包，含起始字节偏移及不含分隔符的长度。
- 参数、依赖或 I/O 错误返回 2。串口写入中断时可能已发出一部分字节，重新实验前请重新划定接收记录的范围。

## 帧格式

每条流含 26 帧，序号从 0 到 25。原始帧长 39 字节。

| 原始偏移 | 长度 | 内容 |
| --- | ---: | --- |
| 0 | 1 | 固定 `0xA5` |
| 1 | 2 | 小端无符号序号 `seq` |
| 3 | 1 | 载荷长度 33 |
| 4 | 33 | 第 `j` 个字节为 `(19 + 73*j + 31*seq + 7*(seq >> 8)) & 255`，`j` 从 0 到 32 |
| 37 | 2 | 小端 CRC-16/CCITT-FALSE，覆盖偏移 0 至 36，初值 `0xFFFF`，多项式 `0x1021`，不反射，结果不异或 |

逐帧 COBS 编码为 40 字节，末尾再加一个 `0x00`。干净流 SHA-256 为 `67e6ab8cb3f61483802eec9d69bd30934b534b57bbb1b32cca565c18f7897e5a`。

Python 可直接调用 `make_stream()`、`audit_stream(data)`。单帧检查用 `decode_frame(encoded)`，输入去掉末尾分隔符的编码帧，返回 `(seq, payload)`。编码、帧头、CRC 或已知载荷不符时抛出 `ValueError`。连续性由整条流审核。

```sh
python -m unittest discover -s tests -p test_serial_link.py -v
```

以上测试使用模拟串口，覆盖短写续传、写入无进展、刷新失败及端口参数缺失。

## 可选实验：只旁听 UDR3 的 16 轮发送

[witness.py](../witness.py) 只从指定的 USB-TTL 适配器读取原始字节。板端仍运行同一份自收实验。这个流程尚未进行外接适配器实测，现有归档来自板内记录。模拟串口测试不计作外部观测。

开始前请确认信号电平、引脚复用及总线占用情况，避免适配器的 TX 或控制线与板上的输出冲突。监听模式只需要接收能力。不要同时运行上面的 `serial_link.py send`。打开适配器时脚本请求关闭 DTR、RTS，具体电平变化还取决于驱动和适配器。

1. 在终端 A 运行以下命令，把 `PORT_NAME` 换成实际的旁听端口。需要 pyserial。输出路径必须是新文件。

   ```sh
   python witness.py listen --port PORT_NAME --baud 1000000 --out tap.bin --timeout 60 --quiet 0.5
   ```

2. 等终端 A 输出 `READY`。确认可以复位目标板后，在终端 B 单独启动一次采集。此命令会访问硬件、复位开发板并运行 SRAM 实验。

   ```sh
   python recovery.py capture --target f407 --baud 1000000
   ```

3. 两个进程都完成后，把 `SESSION` 换成终端 B 输出的本次实验目录名。用同一轮生成的报告核对原始流。

   ```sh
   python witness.py compare tap.bin --report build/recovery/SESSION/capture.bin
   ```

板端 `capture --baud` 选择标称档位，适配器 `listen --baud` 应尽量匹配实际线速。以报告中的 16 MHz 配置和整数 BRR 计算，标称 921600 Bd 对应约 941176 Bd（16 MHz / 17）。不支持该速率的适配器可优先从 500000 或 1000000 Bd 档开始。时钟误差和驱动取整会影响实际值。

### 监听结果与超时

`listen` 从 `READY` 起计时，一直保存串口返回的原始字节。达到 17056 B（16 × 1066 B）后，继续等待至少 `--quiet` 秒的静默期。默认总时限 60 秒，静默期 0.5 秒。静默期结束后出现的流量不在本次观测内。可重定向标准输出保存 JSON 摘要，`READY` 在标准错误上显示。

| 状态 | 退出码 | 含义 |
| --- | ---: | --- |
| `length_only` | 0 | 字节数符合且已观察完整静默期，还需执行 `compare` |
| `empty_timeout`、`partial_timeout` | 1 | 等待超时，无字节或仅收到一部分 |
| `tail_timeout` | 1 | 字节数符合，剩余时间不足以确认尾部静默 |
| `extra_bytes` | 1 | 超过 17056 B，多余字节也写入文件 |
| `interrupted`、`io_error` | 2 | 中断或 I/O 失败，已写入的部分保留在原路径 |

### 离线比对

`compare` 不访问串口，先独立审核 UDR3 报告，再依次拼接 16 个 TX 区，包括所有刻意注入的错误。逐字节比对从偏移 0 开始，不裁掉前缀或尾巴。完全一致退出 0，有差异退出 1，报告无效、参数或文件错误退出 2。JSON 的 `first_difference` 给出从 0 起算的绝对偏移、轮号、帧号、帧内位置和双方字节值。超出参考流末尾时轮号和帧号为 `null`。

也可以与归档参考流比对。使用模拟数据时请加 `--simulated` 标明来源。

```sh
python witness.py compare tap.bin --archive 1000000
python witness.py compare mock.bin --archive 1000000 --simulated
python -m unittest discover -s tests -p test_witness.py -v
```

六档实验的发送内容相同。文件匹配只能说明字节相同。默认输入标记为 `unverified_file`，模拟输入标记为 `simulated`。保留同一轮的监听摘要、原始流和板端报告，才能追溯实测来源。
