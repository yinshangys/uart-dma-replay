# v2.8 主机回归记录

[离线案例页](../incidents.html#c5) · [复现命令](README.md) · [v2.7 历史对照](VALIDATION.md)

本轮选取了两个公开报告中可单独验证的接收问题。原始版本、主线快照、局部对照和本地候选分别保存。以下次数统计选定的输入与调度组合，不能用来估计设备上的发生概率。两个候选均在本地验证。

## STM32C5 连续两帧

[原帖与实验细节](c5/README.md) · [原始观测摘要](c5/result.json) · [ARM 指令](c5/arm/instruction-order.json)

| 驱动 | 主机输入对数 | 未交付第二帧 | 其中重启被拒绝 | 其中重启返回成功 |
| --- | ---: | ---: | ---: | ---: |
| 报告版本 2.1.0，7bbce49 | 31,104 | 14,928 | 7,464 | 7,464 |
| 主线快照 2.2.0，f048b29 | 31,104 | 14,928 | 7,464 | 7,464 |
| 2.2.0 采用报告者建议 | 31,104 | 0 | 0 | 0 |

- 失败集中在首帧未填满且在完成回调中立即重启的路径。首帧填满、在中断退出后再重启两个对照均通过。
- 启用状态检查可以看到 HAL_BUSY。默认配置则要观察整个中断返回时的状态，单看重启返回值会漏掉问题。
- 16 组 Cortex-M33 交叉编译分别比对了完整 UART 源文件的回调和状态写入顺序。主机实验以串行外设事件执行非 DMA 接收路径。交叉编译只核对生成的代码。

## Zephyr Modem Pipe 关闭再打开

[原帖第 7 节与实验细节](zephyrpipe/README.md) · [原始观测摘要](zephyrpipe/result.json)

| 主线 07b01d9 上的处理方式 | 输入组合 | 再次打开失败 | 读到旧字节 | 重开成功后最终仍持有引用 |
| --- | ---: | ---: | ---: | ---: |
| 原样 | 4,110 | 396 | 3,522 | 0 |
| 直接清空队列 | 4,110 | 396 | 3,075 | 2,712 |
| 逐项释放排队事件 | 4,110 | 0 | 3,438 | 0 |
| 同时释放半读与排队事件 | 4,110 | 0 | 0 | 0 |

- 最后两列可以重叠。重开失败单列，只有重开成功的组合才会继续读完并关闭、清点引用。
- 上一轮只读走 OLD 的 O 时，后端队列已空，LD 保存在尚未读完的事件里。整个队列释放后，下一轮仍能读到 LDNEW。
- 本地候选采用每次成功打开只应交付本轮数据的约定，清理位置在重新申请缓冲区之前。如果后续打开失败，旧数据已经舍弃。是否保留旧数据需由接口使用者和维护者确认。并发关停、硬件故障与该报告其他章节不在这里验证。

## 如何复核

1. `python -m incidents check --out build/public` 离线重算八个案例的预期，核对保存的观测与输入摘要，导出 HTML 和记录。使用新的输出目录。
2. `python -m incidents run --out build/native` 校验 26 份固定源文件，编译并执行选定 C 路径。已有缓存时可加 `--offline`。每个新增案例都要同时匹配独立预期和归档结果。
3. `python -m unittest discover -s tests` 检查回归用例，包括报告被改写、缺少缓存、输入格式异常以及对照组。可选的 [ARM 编译命令](c5/README.md) 使用独立的本地源文件树。
4. 两份差异会在对应案例的原生运行后生成。分别在固定版本的干净源树中用 `git apply --check` 检查。以下摘要指应用差异后对应 C 文件的 SHA-256，使用原始换行。

| 差异文件 | 应用后源文件 | SHA-256 |
| --- | --- | --- |
| `build/incidents/c5/issue15-local.patch` | `hal/stm32c5xx_hal_uart.c` | `deb7e0e4328292944e54fa98f341cfcf525e4b3c303bd8c2004e1ba13e633bfe` |
| `build/incidents/zephyrpipe/candidate.patch` | `subsys/modem/backends/modem_backend_uart_async_hwfc.c` | `fe59c20c72886c72cee5b539bea4ec19427c4b3380b0a6d929395cebc3911882` |

## English

The C5 matrix covers 93,312 two-burst schedules. Each stock revision fails on 14,928 schedules. Half report success at restart, the other half reject it. The reporter's local proposal delivers the second burst in all 31,104 tests. The Zephyr matrix covers 16,440 schedules. The stock backend fails 396 reopen attempts and delivers stale bytes on 3,522 successful opens. Releasing both kinds of event references removes both outcomes in the serial test. The two rightmost Zephyr columns can overlap. The local policy discards previous data even when a subsequent open fails.

The tests use pinned upstream C paths and simulated peripherals. Hardware execution and concurrent close/read races remain outside this run.
