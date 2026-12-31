# RT-Thread #6547 · 首包跨过环尾，驱动少报一圈

[原始 PR](https://github.com/RT-Thread/rt-thread/pull/6547) · [修复前](https://github.com/RT-Thread/rt-thread/blob/5f7d9b3e0e905b6d17629d7c452e0358d5c24127/bsp/stm32/libraries/HAL_Drivers/drv_usart.c#L171-L175) · [已合入的变更](https://github.com/RT-Thread/rt-thread/commit/9c6d8d96ce57ea1387a621e7245ad0a99be7c5ed) · [主机记录](result.json) · [逐步回放](../../incidents.html#rtthread)

2022 年合入的这项修复处理了 STM32 串口首次使用 DMA 接收时的计数问题。原报告指出首包长于缓冲区时会丢一整圈，并提到在 F405 上验证过修复。这里取容量 128 B、连发 160 B 作为可重复的主机输入。两项数值由本实验选定。

## 跟踪一次接收

驱动在配置时保存剩余计数。旧版置零，新版写入缓冲区容量。两个固定版本的这个源文件仅此一行不同。每次 DMA 写满一圈，计数器重载为 128。主机让 HT、TC 在各自边界立即得到处理。

| 到达字节数 | 事件 | DMA 剩余 | 修复前上报 | 修复后上报 |
| ---: | --- | ---: | ---: | ---: |
| 64 | HT | 64 | 0 | 64 |
| 128 | TC | 128 | 0 | 64 |
| 160 | IDLE | 96 | 32 | 32 |
| 合计 | | | 32 | 160 |

表中 0 表示这次没有调用 `rt_hw_serial_isr`。第一次 HT 要求剩余量小于先前保存值，旧版的 0 使条件无法满足。此后 TC 计算 128 + 0 − 128，仍未上报。等到 IDLE，只能看到当前一圈中的 32 B。

两个控制实验可区分故障条件。

- 先发 32 B，留一次空闲，再发 128 B。旧版在第一次 IDLE 就把保存值更新为 96，此后能累计上报 160 B。因此只试短包再试长包，可能漏掉首次启动问题。
- 将 TC 服务推迟 1 B。旧版上报 0、1、31 B，新版上报 64、65、31 B。故障在此调度下依然成立。

## 重跑与范围

在仓库根目录执行 `python -m incidents check` 离线核对。执行 `python -m incidents run` 获取固定源码并重编。已有完整缓存时可加 `--offline`。本例也可单独运行。

```sh
python -m incidents run --case rtthread
```

[模块](./__init__.py) 对两个源文件校验 SHA-256 后抽取首次配置分支、完整 `dma_recv_isr` 以及 HT 和 TC 回调。IDLE 直接进入相同的接收处理函数。[C 测试桩](probe.c) 模拟寄存器和串口层入口，记录驱动每次通知的长度。未运行完整 HAL、内核、应用任务或实板。

既有的 `engine.schedule` 为容量 N = 8、128、512 生成三种调度。单段长度 1 至 2N，分段总长度 N 至 2N，TC 延迟一字节时长度 N+1 至 2N。每次都重新从未打开的设备开始。每版 2,595 次，两版共 5,190 次。修复前有 1,299 次累计上报不足，修复后为 0。该统计只描述选定的输入组合。

独立检查从绝对到达位置推算各次通知，并逐项核对示例及整组事件摘要。旧版冷启动时，只有非零的空闲游标或延后的完成游标能首次对齐。对齐前整圈不可见，对齐后按绝对位置作差。每次测试都将中断顺序、通知长度和保存值纳入摘要。

## English

The merged RT-Thread fix initializes the saved DMA remainder to the buffer capacity. With a simulated 128-byte ring and a 160-byte first burst, the old driver reports only 32 bytes to the serial layer. The fixed one reports 64 + 64 + 32. Inserting an early IDLE at byte 32 hides the bug even on the old revision. This probe measures driver notifications, with synthetic DMA timing and no application reads.
