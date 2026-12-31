# 早期实验与接入指南

返回 [项目首页](README.md)。

## 连续发送时，多久不处理中断会少收一圈？

打开 [v0.10 连续收发回放](stress.html)，选 **1,000,000 Bd**，点 **比较 15 B**。固件用两路 DMA 同时收发，CPU 暂时屏蔽首个接收中断。半满后再等 15 个字节的传输时间，再次读取 DMA 位置时，20 字节环已经绕过起点，40 和 80 字节环仍有空位。

| 环长 | 首次采样时已写入 | 首次复制 | 最终交付 / 发送 |
|---|---:|---:|---:|
| 20 B | 25 B | 5 B | 223 / 243 B |
| 40 B | 35 B | 35 B | 243 / 243 B |
| 80 B | 55 B | 55 B | 243 / 243 B |

在 20 B 行点 **9** 和 **10** 对比临界点。首次采样时写入 19 B，接收器取到全部 19 B。写入正好 20 B 时，NDTR 重载，写指针和上次相同，接收器取到 0 B。此时完整一圈仍在内存里，继续写入才会覆盖旧数据。

- **连续对照**　6 档标称波特率各 3 次，每次 TX DMA 连续发送 16,383 B，使用 20 B 接收环，不额外延迟。累计 294,894 B，逐字节一致。
- **中断延迟**　6 档 × 3 种环长 × 11 档延迟，198 个不同工况各跑 3 次。首次采样未写满一圈的 90 组全部正确，恰好一圈的 18 组及超过一圈的 90 组全部漏交。这里故意覆盖失效边界，108/198 不能当成现场故障率。
- **适用范围**　PB6 单线自收，共用 16 MHz HSI。只延迟第一次半满中断。试验没有覆盖外部异步时钟、长时间运行或操作系统调度。v0.9 中按实时 NDTR 取数能消除过期位置引起的重复交付，前提是相邻采样间新增数据少于整圈且未读数据在复制期间仍有效。

### 不接开发板也能复核

以下命令从项目根目录运行，只需 Python 3.9+ 标准库。第一条按清单核对 18 份原始回读、固件和日志，导出 HTML 及三张 CSV。第二条用独立实现从两路 DMA 计数核对进度与每次交付。第三条按最坏响应与复制时间估算环长。

```sh
python stress.py check
python bench/stream_audit.py
python stress.py budget --baud 115200 --latency-us 1000 --ring 40
```

[上板和测量方法](bench/STREAM.md) · [固件](bench/stream.c) · [实测清单](bench/stream_data/sessions.csv) · [接收算法](bench/cursor.c) · [回归测试](tests/test_stream.py)

## v0.9 · 乱序回调与重复交付

**串口发了 11 字节，为什么应用拿到 30 字节？** 打开 [实机回放](kw407a.html)，选 **11 B、IDLE 优先、Size**。20 字节环形缓冲区写到第 10 字节时触发半满中断，但处理被延迟。第 11 字节后线路空闲，IDLE 先通知位置 11，应用已取走 11 字节。随后到达的半满通知仍报位置 10。应用误以为 DMA 又绕了一圈，于是多交付 19 字节。

改选 **31 B** 可以看到 9 个上一圈的旧字节和 10 个重复字节。切到 **NDTR**，两次处理时读取的 DMA 剩余计数相同，第二次不再交付数据。两种接收器的输出都从板上原样读回。页面中的环形缓冲区视图按发送记录重建。

## KW407A 实测

[板端 C 固件](bench/f4.c) 在 STM32F407 的 SRAM 中运行。USART1 通过 PB6 单线自收，DMA2 循环写入，同一中断内依次执行[两种接收算法](bench/cursor.c)。统计单位是**实际交付字节流与发送流不同的工况数**。

| 最后一对中断的处理顺序 | 按回调位置 Size | 按实时计数 NDTR |
|---|---:|---:|
| DMA 半满或全满优先 | 0 / 40 | 0 / 40 |
| 串口空闲 IDLE 优先 | 30 / 40 | 0 / 40 |
| 合计 | 30 / 80 | 0 / 80 |

- 5 档标称波特率（9,600、19,200、38,400、57,600、115,200）× 8 种发送长度（10、11、12、20、21、22、31、41 B）× 2 种处理顺序。每档重新加载固件运行 3 轮，三份回读逐字节一致。重复轮次不增加工况数。
- 240 次试验共记录 720 次中断。累计发送 5,040 B，Size 交付 6,720 B，NDTR 交付 5,040 B，逐次比对内容全部一致。数据见 [15 次采集清单](bench/kw407a/sessions.csv)。
- 这是受控时序试验。固件让两路中断同时等待，再按设置的优先级放行。处理期间发送暂停。板端按 F4 回调语义构造 Size，没有链接完整 HAL。结果只覆盖这块板和上述条件，不能换算为现场故障率或持续吞吐量，也不能据此认定上游默认配置存在缺陷。
- NDTR 方案要求消费操作串行、两次采样间新增数据严格少于一圈、复制结束前未读数据不被覆盖。指针相同也可能已写完一整圈，见 [边界测试](bench/test_cursor.c)。

## 离线复查

在项目根目录执行。前三条只用 Python 标准库，无需开发板。默认回放对应 19,200 的第 1 轮，结果输出到 `build/board/19200-r1/`。最后一条运行全套测试，需要本机 C11 编译器。

```sh
python board.py results
python board.py results --baud 115200 --repeat 2
python bench/kw407a/audit.py
python -m unittest discover -s tests -v
```

[独立复算脚本](bench/kw407a/audit.py) 直接解析二进制，检查输入、外设寄存器、实际中断顺序和每次交付内容。[清单测试](tests/test_kw407a.py) 另行核对 15 份采集文件、日志和 5 份固件载荷的 SHA-256。实机接线和自行编译见 [上板指南](bench/README.md)，预览命令不会访问设备。

```sh
python board.py capture --target f407 --baud 19200 --preview
```

## 主机对照与 ARM 功能模拟

- `python crosscheck.py` 对照固定版本的 STM32CubeF4 回调。首次需要联网和 C 编译器，此后可用 `--offline`。420 种旧位置与 Size 组合以及 33,909 次逐回调对照一致。原序 7,814 组两者均无差异。IDLE 优先的 15 组中，Size 有 10 组异常，NDTR 为 0 组。
- [模拟回放](replay.html) 使用单独的 UDR8 固件和脚本外设模型，16 组中 Size 有 6 组异常，NDTR 为 0 组。下面依次检查存档、安装模拟依赖、用 Unicorn 重新运行 Cortex-M4 程序。实机报告和模拟报告分开存放。

```sh
python board.py check
python -m pip install -r bench/requirements.txt
python board.py simulate
```

## v0.7 开源项目对照

下表按项目固定提交的环长和接收逻辑测试。主测试在同一写入进度先处理 DMA，再处理串口空闲事件。右侧单独比较两路中断都在等待、两次处理之间数据不再变化时，先处理 IDLE 会发生什么。

| 上游实现与适配说明 | 环长 | 取位置方式 | 主测试差异 / 次数 | 改为 IDLE 先处理 | 首个差异，发送 → 交付 |
|---|---:|---|---:|---:|---|
| [STM32CubeF4 · F446RE](ports/cube/notes.md) | 20 B | HAL Size | 0 / 7,814 | 10 / 15 | 11 → 30 B |
| [Karl Yamashita · G071RB](ports/g071/notes.md) | 16 B | HAL Size | 0 / 5,145 | 10 / 15 | 9 → 24 B |
| [MaJerle · F4 LL](ports/majerle/notes.md) | 64 B | DMA 剩余计数 | 0 / 75,133 | 0 / 15 | 无 |

以 F446RE 为例，半满事件 HT 在第 10 字节产生，处理被延迟。第 11 字节写完，线路转为空闲。若此时两个中断均待处理，先处理 HT 再处理 IDLE，应用依次取走 10 和 1 字节。若先收到 IDLE 位置 11，随后又收到 HT 位置 10，应用会把位置后退当成发生回绕，又取走 19 字节。首圈多出的内容由 9 个未写槽位和 10 个重复字节组成。先发满一圈，31 字节变成 50 字节，其中 9 个来自上一圈。

**如何判读**　改序是改变集成条件的实验。两个使用 Size 的工程将 DMA 与 USART 的中断设为同级。F4 在同优先级且同时挂起时，较小的异常编号优先，见 [ST PM0214 第 41 页](https://www.st.com/resource/en/programming_manual/DM00046982-.pdf#page=41)。表中是主机对照数据。开头的 KW407A 实验在 F407 上复现了同类处理顺序。主测试中有 9,958 次出现回调位置与当前写入位置不同，最后的字节流全部正确。单看两个位置是否相等会产生误报。

## 复现实验

在解压后的项目根目录运行。第一条只核对快照结构、统计约束及 18 条演示的逐事件内容。第二条需要 C11 编译器，首次从 GitHub 取回固定版本文件，核对 SHA-256 后编译选取的接收函数与 HAL 分支。第三条使用已有缓存重新编译、重算。运行结果写入 `build/port-results/` 并与随包记录对照。

```sh
python portcheck.py check
python portcheck.py run
python portcheck.py run --offline
```

默认编译器为 `cc`。Linux 可设置 `export CC=gcc`，Windows PowerShell 可设置 `$env:CC='zig cc'`，相应工具需已加入 PATH。无需安装 Python 第三方依赖。Windows 上首次使用 Zig 建立工具链缓存可能需要几分钟。上游文件保留在本地 `build/` 中，各自适用上游许可。

只复现一条输入可以使用下面三条命令。按顺序应返回 0、1、0。第二条检出多交付，JSON 可导入 [viewer.html](viewer.html)。将 `11` 换成 `31` 可复现第二圈。第三条用模拟器提供的实时写入位置替换位置参数，检验位置来源的影响。它假设计数稳定，无法解决已经覆盖一整圈的情况。

```sh
python portcheck.py probe cube --bursts 11 --ht-delay 1
python portcheck.py probe cube --bursts 11 --ht-delay 1 --policy idle-first --save build/case.json
python portcheck.py probe cube --bursts 11 --ht-delay 1 --policy live-counter
```

### 统计口径

- 主测试沿用 v0.5 的事件生成器。环长为 N，单段长度 1 至 3N，半满和全满延迟各取 0、1、2 字节。再按种子 407 生成 256 组多段输入并去重。第二批使用递增字节，枚举总长 2 至 2N 的全部两段划分及九种延迟组合。
- 共运行 88,092 次。延迟在每段末尾截断，不同参数可以得到相同的回调。按实现、发送字节及完整事件序列（累计写入量、类型、位置）去重得到 70,435 种输入。用独立的发送字节流核对交付内容和长度。
- 顺序对照取前五个半圈边界，各向后偏移 0、1、2 字节，形成每份实现 15 组。DMA 先处理和模拟实时计数两组对照均逐字节一致。这里的比例只描述指定用例。跨系列注入历史 L4 HAL 事件另计，两份 Size 接收器合计由修复前 181 / 1,475 组差异降为修复后 0 / 1,475。
- 每次回调内冻结 DMA 快照。未模拟新字节在搬运中到达、嵌套抢占、软件环积压、总线竞争和串口回显耗时。主机侧检查到应用取得数据为止。参考 [CSV 汇总](ports/results/matrix.csv)、[结果与首例](ports/results/matrix.json) 和 [18 份回调记录](ports/results/comparison.json)。

## 使用通用回放器定位故障

双击 **viewer.html**，无须联网或安装软件。第一个案例发送了 192 字节，应用只交付 64 字节。点右侧第二条回调，DMA 已经写满一圈，回调仍上报位置 64。切换到第二个案例，对照修复后的同一时刻。页面还可以导入自己生成的单条 JSON。

命令行在项目根目录运行。以下三条命令依次搜索反例、确认旧错误可以重现、用正确的接收代码回放同一组事件。第一条找到错误后按设计返回 1，接下来的两条均应返回 0。

```sh
python dma.py search --adapter examples/bad_tc.c --save build/fail.json
python dma.py replay build/fail.json --adapter examples/bad_tc.c --expect-same
python dma.py replay build/fail.json
```

在这个例子里，环长 128，连续发 129 字节。DMA 完成一整圈后又写了 1 字节，才执行全满回调。错误接收器只交付到环末尾，却把读指针直接移到了下一个字节之后。参考接收器在第二次回调交付 65 字节，最终收全 129 字节。

## 接入自己的代码

1. 复制 `receiver.c`，按 `rx.h` 实现初始化和接收两个接口。把实际接收算法放进适配器，硬件相关调用留在板端。每次回调只能向输出区写入最多一个环长的数据。
2. 运行 `python dma.py search --adapter my_rx.c --save build/fail.json`。只编译你信任的代码。回放文件中的适配器名仅供显示，程序不会自动执行其中的路径。
3. 用 `python dma.py replay build/fail.json --adapter my_rx.c` 检查修改是否恢复逐字节一致。加上 `--expect-same` 会改为检查每次交付的字节是否与原记录相同，适合固定历史反例。

| 需要验证的问题 | 命令 |
|---|---|
| 两段输入间有空闲，第二段是否重复交付 | `python dma.py probe --bursts 1,1 --adapter examples/bad_idle.c` |
| 更换缓冲区长度，分别延迟 HT、TC | `python dma.py probe --ring 32 --bursts 17,18,40 --ht-delay 1 --delay 2` |
| 在真实历史 HAL 代码中搜索失败输入 | `python dma.py search --hal before --save build/old.json` |
| 在修复版本重复搜索 | `python dma.py search --hal after` |
| 离线跑测试和应用反例 | `python -m unittest discover -s tests -v` 和 `python verify.py` |
| 核对八条样例并重建完整矩阵 | `python verify.py --upstream` |

默认 `model` 取回调执行时的真实模拟写位置。`before` 和 `after` 分别调用 ST 修复前后的代码片段，首次使用需要联网。同一时刻先执行 DMA 回调，再执行 IDLE。延迟按新到达的字节数计算，在本段末尾截断。HT 和 TC 各自的延迟均须小于半圈，本模型不处理多次中断合并、抢占或任务调度。

返回码 0 表示通过所选检查，1 表示检出差异，2 表示参数、输入文件或运行环境出错，3 表示 CSV 只够检查事件。搜索没有发现故障时不会写文件，旧的同名文件仍会保留。

## 参考接收器与四种故障示例

默认环长 128。单段测试覆盖长度 1 至 384，HT 和 TC 各有 0、1、2 字节三档延迟，共 3,456 组。另用种子 407 生成 256 次多段输入，去重后 255 组。每行都使用同一批输入。以下为主机复现结果，分母是测试用例数。

| 事件来源与接收器 | 单段失败 | 多段失败 | 发现的短反例 |
|---|---:|---:|---|
| 理想位置与参考接收器 | 0 | 0 | 无 |
| ST 修复前与参考接收器 | 576 | 10 | 连发 192 字节 |
| ST 修复后与参考接收器 | 0 | 0 | 无 |
| 应用把位置当作长度 | 2,889 | 255 | 各发 1 字节，中间停顿 |
| 应用回绕时漏掉环末字节 | 2,313 | 179 | 连发 128 字节 |
| 应用把 TC 当作固定边界 | 1,536 | 121 | 连发 129 字节，TC 延迟 1 字节 |
| 应用遇到 IDLE 就重置读指针 | 0 | 255 | 各发 1 字节，中间停顿 |

使用 `--limit`、`--max-delay`、`--trials`、`--seed` 调整范围。搜索优先保留发送更短的反例，再尝试删段、合并间隔、缩短突发和减小延迟，保持差异类型。最多做 5,000 次缩减检查。多段测试是抽样，缩减不保证全局最短。若某个输入要求特定内容，可用带已知发送流的 CSV 重放。

## 在板上记录事件

参考 [STM32F407 接入说明](firmware/README.md)。固件记录器使用调用方提供的静态内存。只在中断内记事件，冻结后再导出。下面两组均为合成样例。

```sh
python dma.py import-csv samples/delayed.csv --ring 8 --tx samples/sender.bin --save build/board.json
python dma.py import-csv samples/unknown.csv --ring 128
```

第一组可按独立的发送字节流重建缓冲区。该检查假设输入正确到达 DMA，仅评估主机接收逻辑。第二组缺少可核对的累计进度和发送数据，只显示事件信息并返回 3。如果记录器丢事件、计数器和写进度矛盾或发送长度对不上，也不会给出逐字节通过的判断。导出的 JSON 含完整数据，公开分享前请检查内容。

## 历史回归实验

Reproduce an STM32L4 UART regression on a host. Replay saved events against your own C receiver, or compile the affected parts of two pinned HAL revisions. No board is needed for this experiment.

**为什么发 128 字节能收全，发 192 字节却只拿到 64 字节？** 这个小实验把 STM32L4 的一例历史问题拆成两项独立检查。第一项看 HAL 向应用上报的写入位置，第二项用独立生成的发送数据逐字节核对应用实际交付的内容。两项结果有时不同。

### 运行 v0.1 兼容命令

在项目根目录使用 Python 3.9+ 和 C11 编译器。Python 只用标准库。默认命令为 `cc`，也可以用环境变量 `CC` 指定 GCC、Clang 或 Zig CC。Windows 下可在 PowerShell 设置 `$env:CC = 'zig cc'`，确保编译器和 Python 的主机架构一致。 

```sh
python run.py
python run.py --upstream
python run.py --upstream --bursts 20,20,20,20,20,20,20
```

- 第一条命令离线回放 11 种长度的两组事件。记录来自在电脑上运行的官方回调分支，见 `l4-events.json`。每一项依次为累计写入字节数、事件编号和 HAL 上报位置。1、2、3 依次表示半满 HT、全满 TC、线路空闲 IDLE。
- 第二条首次运行会下载两个固定提交的 ST 源文件，核验摘要，缓存到 `build/`，分别编译两版 HT、TC 函数及 UART 空闲中断的 DMA 处理分支。扫过长度 1 到 384，并核对保存的事件。运行结果写入 `build/observed.json` 的是 11 组基准长度的回调记录。
- 第三条把每个逗号视为一次空闲间隔，连续使用同一缓冲区。可替换为自己的突发长度列表，累计最多 65535 字节。附加记录写在 `build/custom-before.json` 和 `build/custom-after.json`。

## 如何读结果

默认接收器按上次与本次写入位置的差遍历环形缓冲区。每组测试独立初始化，单个突发结束时产生一次 IDLE。环长固定为 128 字节，按 8 位数据计数。半满中断在第 64 字节及其整圈之后触发。第一组时序下，DMA 刚写满时计数器已重载为 128，随即执行 TC 回调。同位置的 DMA 回调排在 IDLE 前面。

| 发送字节数 | 修复前交付 | 修复后交付 | 修复前现象 |
|---:|---:|---:|---|
| 128 | 128 | 128 | TC 位置过期，紧随的 IDLE 补交后半段 |
| 191 | 191 | 191 | 末尾 IDLE 仍能取出未读的 127 字节 |
| 192 | 64 | 192 | 位置回到 64，剩下整圈数据尚在，应用没有交付 |
| 193 | 65 | 193 | 第 193 字节覆盖第 65 字节，首次内容差异在偏移 64 |

192 字节时，旧版依次上报 HT(64)、TC(64)、HT(64)、IDLE(64)。修复后 TC 上报 128，应用可以及时读走后半段。旧版在计数器恰好重载时沿用了上次的剩余计数。修复提交会先将该计数清零。

| TC 读取计数器的时机 | 修复前有差异的突发数 | 修复后有差异的突发数 |
|---|---:|---:|
| 计数器刚重载 | 193 / 384 | 0 / 384 |
| 同一突发还有数据时，推迟一个字节 | 0 / 384 | 0 / 384 |

这些数字是指定输入和时序下的穷举计数。第二组说明时序会遮蔽故障，不能据此估算现场丢包概率或建议延迟中断。七次各发 20 字节的附加用例中，两版均交付 140 字节，旧版上报位置出现 120、120、12，与 ST 社区报告中的片段吻合。仅有这个片段无法确定报告者使用的具体代码版本。

## 接入其他接收器

实现 `rx.h` 的两个函数，参考 `receiver.c`。每个流开始时调用 `rx_reset`。每次回调将本次实际交付的字节写进 `out` 并返回长度，上限为一个环。仅使用可信的本地 C 代码，测试进程将直接加载它。下面的反例把写入位置当作新增长度，执行后应打印 FAIL 并返回 1。

```sh
python run.py --adapter examples/bad_length.c
```

自定义接收器以修复版输出是否逐字节匹配为验收标准，旧版用于比较。内置接收器还核对旧版是否如预期暴露历史故障。首次差异按 0 起算，也可能表示其中一侧已提前结束。

## 实验范围和出处

本节 STM32L4 历史回归在主机上执行。外设寄存器、触发时间和发送数据均由测试程序提供，未运行完整 HAL、NVIC、RTOS 调度或板上串口。只靠位置无法识别所有整圈覆盖，板测时需要带序号的已知发送流。F407 板测与这个 L4 历史回归分别统计。

- [ST 的原始问题 #26](https://github.com/STMicroelectronics/stm32l4xx-hal-driver/issues/26) 与 [官方修复差异](https://github.com/STMicroelectronics/stm32l4xx-hal-driver/commit/f8e66b7f8db10809f91a4360c154b6304fab06ba)。对照提交为 [493a7ed](https://github.com/STMicroelectronics/stm32l4xx-hal-driver/commit/493a7ed8bbb7d85b03475030fee61263aab2f0b8)。
- [ST 社区的 20 字节突发记录](https://community.st.com/stm32-mcus-embedded-software-32/stm32l451-uart-circular-dma-receptions-not-generating-a-full-buffer-tc-interrrupt-167658)。
- ST 源码由用户在本地选择下载，适用[上游许可](https://github.com/STMicroelectronics/stm32l4xx-hal-driver/blob/f8e66b7f8db10809f91a4360c154b6304fab06ba/LICENSE.md)。发布本项目时应排除整个 `build/` 目录。
