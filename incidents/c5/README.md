# STM32C5 #15 · 重启成功，下一帧为什么收不到

[原帖](https://github.com/STMicroelectronics/stm32c5xx-drivers/issues/15) · [逐步回放](../../incidents.html#c5) · [主机结果](result.json) · [测试桩](probe.c) · [English](#english)

报告者 xiaoshuaijie 在 NUCLEO-C542RC 上报告了问题，给出了调整状态写入顺序的建议。这里复现原帖的非 DMA 中断接收路径，加入两个版本、不同的编译开关、满缓冲区和延迟重启对照。板上的观察来自原帖。本项目的数据来自主机实验和 ARM 交叉编译。

## 最短演示

开一个 16 B 接收区，发送 `AAA` 后触发 IDLE。在接收完成回调里立刻重新启动接收。等第一次中断完全返回，再送 `BBB`，再次触发 IDLE。

| 观测点 | HAL 2.2.0 默认配置 | 启用状态检查 | 原帖的单行调整，默认配置 |
| --- | --- | --- | --- |
| 第一次回调入口 | ACTIVE | ACTIVE | IDLE |
| 回调中重启 | HAL_OK | HAL_BUSY | HAL_OK |
| 重启调用刚返回 | ACTIVE | ACTIVE，沿用旧状态 | ACTIVE |
| 第一次中断退出 | IDLE | IDLE | ACTIVE |
| 第二帧 | 3 次清除请求 | 3 字节未进入接收中断处理 | 回调交付 3 字节 |

连续两次接收的交界处有两次写状态的机会。[旧接收的结束代码](https://github.com/STMicroelectronics/stm32c5xx-drivers/blob/f048b294b326c05be9ec46ed3f8e6f5fc0edf138/hal/stm32c5xx_hal_uart.c#L5867-L5874)在通知应用后写 IDLE。应用在回调里刚写入的 ACTIVE 就这样被覆盖了。启用状态检查时，旧接收尚在 ACTIVE，重启提前被拒绝。原帖建议将这次 IDLE 写入移到回调前。两种配置下，下一帧都能收到。

两个对照可快速排查。把第一帧加长到恰好填满缓冲区，驱动走正常完成分支。或者等中断退出后再重启，再送下一帧。原版在这两组对照中都能收齐。延后重启要求两帧之间确实留有空隙。

## 用自己的观测检查重启

在项目根目录执行。输出目录需为新目录。前三份观测分别演示状态被覆盖、重启被拒绝和原帖建议生效。

```sh
python -m incidents check --case c5 --out build/c5-example
python -m incidents rearm build/c5-example/rearm-reset.json
python -m incidents rearm build/c5-example/rearm-busy.json
python -m incidents rearm build/c5-example/rearm-proposal.json
```

将自己的观测按以下格式保存。限定在完成回调中只重启一次，其间无其他接收、取消或嵌套中断修改状态。下一帧在中断退出后才到达，发送长度独立已知。记录截止点应足以覆盖第二次完成通知。

```json
{
  "schema": "uart-dma/rearm/v1",
  "at_callback": "active",
  "restart": "ok",
  "after_restart": "active",
  "after_irq": "idle",
  "expected_next": 3,
  "reported_next": 0
}
```

三个状态取 `active` 或 `idle`，重启结果取 `ok` 或 `busy`。发送长度为 1 至 65535，回调长度为 0 至 65535，未收到第二次回调记为 0。入口状态供定位。检查器按顺序报出第一个异常。

| verdict | 记录说明 |
| --- | --- |
| restart-busy | 重启被拒绝 |
| restart-not-active | 返回成功，但当时已非接收状态 |
| reset-on-return | 重启成功，中断退出时状态被改回空闲 |
| next-length | 状态正常，下一帧交付长度不符 |
| ok | 重启和交付长度均符合预期 |

返回码 0 表示符合预期，1 表示检查点异常，2 表示格式或执行错误。此命令仅核对状态与长度。主机测试桩还逐字节核对内容并记录事件类型。

## 重编驱动

```sh
python -m incidents run --case c5
python -m incidents run --case c5 --offline
```

首次运行下载 [2.1.0](https://github.com/STMicroelectronics/stm32c5xx-drivers/tree/7bbce49b0a50f70b3ed705061d74bdbaf508d51b) 和 [2.2.0](https://github.com/STMicroelectronics/stm32c5xx-drivers/tree/f048b294b326c05be9ec46ed3f8e6f5fc0edf138) 的 UART 实现和 HAL 定义头文件。校验 SHA-256 后，在内存中生成建议版本，并写出 `build/incidents/c5/issue15-local.patch`，保留原始缓存文件。

主机编译三个公开启动入口、内部启动函数、8 位接收处理、IRQ 的接收分派和事件分支。使用原版状态检查宏，地址转换扩为主机指针宽度，排他写按无争用处理。串行注入 8 位字节，无校验、无 FIFO，无调试态断言。仅在第一或第二帧未满时，先处理完已有字节，再单独注入线路空闲、接收超时或字符匹配事件。字符匹配时末字节为 `|`。无错误中断、DMA 传输、同时置位或嵌套抢占。

每个版本按 4、16、32 B 三个容量遍历两帧各 1 至容量的长度，共 1,296 对。再组合三种事件、状态检查开关、回调注册开关和重启时机，得到每版 31,104 组。每行结果按容量、首帧、次帧的升序，将这三个值和 [FIELDS](__init__.py) 定义的十二个观测量按小端 uint32 拼接计算 SHA-256。

## 可选的 ARM 指令复核

此项单独运行。准备 Zig 0.13.0 和 [输入清单](arm/input-blobs.json)中 `refs` 所列的三棵本地源码树，保留 Git 原始换行。以下目录名可替换为本机路径。

```sh
python -m incidents.c5.armcheck --hal stm32c5xx-drivers --device stm32c5xx-dfp --cmsis CMSIS_6
```

脚本在临时目录校验 25 个头文件的 Git blob ID 和完整 UART 源文件的 SHA-256。从 HAL 配置模板保留 RCC 和 UART，令 `USE_HAL_DMA_MODULE` 与 `USE_HAL_UART_DMA` 同步切换，再组合状态检查和回调注册开关。两个版本各八组。

目标为 STM32C542xx，使用 `-DSTM32C542xx -DUSE_HAL_DRIVER -target thumb-freestanding-eabi -mcpu=cortex_m33 -O2`，分别生成可重定位目标和带 `-gline-tables-only -S` 的汇编。检查非 DMA 事件分支的状态写入与回调跳转顺序。启用 DMA 编译开关只改变编译配置。脚本比较[指令记录](arm/instruction-order.json)，[构建摘要](arm/summary.json)中的目标文件摘要用于追溯原始构建。未链接、烧录或运行 ARM 固件。

## English

The [reporter](https://github.com/STMicroelectronics/stm32c5xx-drivers/issues/15) suggested completing the old receive before invoking the callback. With 3 bytes in a 16-byte buffer, the stock interrupt handler can undo a successful restart after the callback returns. With process checks enabled it rejects the restart as busy. A full first frame and a deferred restart both isolate the partial receive path.

Run the first command block to export and inspect three observations. Expected exit codes are 0, 1, 1 and 0. Record a single in-callback restart, wait for IRQ return before sending a known second burst and exclude intervening state changes. The checker diagnoses the first failing checkpoint. It checks length only. The native fixture also checks payload and event type.

The native run compares two pinned HAL versions with the reporter's proposed change applied locally to 2.2.0. It executes selected interrupt paths with simulated peripherals. The optional ARM command uses local header trees and Zig 0.13.0 to check the order of the two instructions in 16 builds of the complete UART translation unit. No board is needed.
