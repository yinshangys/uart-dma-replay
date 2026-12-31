# STM32F4 #34 · 256 字节全部收到，最后一次空闲通知去哪了？

[原报告](https://github.com/STMicroelectronics/stm32f4xx-hal-driver/issues/34) 使用 CubeF4 1.28.0 和 256 字节的循环 DMA，先发 128 字节，停顿，再发 128 字节，停顿。第二次停顿触发了 UART 中断，应用却没有收到对应的 IDLE 回调。下面比较 [ST 修复的直接父提交](https://github.com/STMicroelectronics/stm32f4xx-hal-driver/commit/5319671fc6a52a3b58bf6895b602e7332f396c0a) 和 [修复提交](https://github.com/STMicroelectronics/stm32f4xx-hal-driver/commit/d680610c28f1347003f56cc3eaa625c563cdbda0)。

| 累计写入 | 中断输入 | 模拟 NDTR | 修复前回调 | 修复后回调 | 两版新增字节 |
| ---: | --- | ---: | --- | --- | ---: |
| 128 | HT | 128 | HT(128) | HT(128) | 128 |
| 128 | IDLE | 128 | IDLE(128) | IDLE(128) | 0 |
| 256 | TC | 256 | TC(256) | TC(256) | 128 |
| 256 | IDLE | 256 | 无 | IDLE(256) | 0 |

DMA 完成一圈后，NDTR 已重载为 256。修复后的 HAL 在这个条件下补发 IDLE，回调携带的位置仍是 256。应用此时可以确认停顿，无需再拷贝上一段数据。若应用仅按收发字节验收，两版都会通过。

把第二段长度改为 127 或 129，两版都报告了两次停顿。再从初始状态分别发送 1 至 512 字节的单段数据，旧版仅在 256 和 512 字节时遗漏 IDLE。新版全部正常。两版扫描都没有字节差异。

[结果](result.json)保留每组的完整回调和逐次交付字节。报告给出了环长、两段长度和回调顺序。主机测试使用合成载荷，假设中断及时服务，DMA 在边界停顿时先于 IDLE 处理。它执行了两个版本的 HAL 接收分支与本项目的 [C 接收器](../../receiver.c)。外设寄存器由主机模拟，没有测量原板中断时序。

## Reproduce

Run from the project root. The first command checks all six archived traces and both sweep summaries without a compiler or network. The second runs the pinned C branches with a C11 compiler. It downloads two SHA-256 checked files on the first run. Use `f4.run(offline=True)` with the populated build cache.

```sh
python -c "from incidents import f4; from engine import read_json; f4.check(read_json(f4.RESULT))"
python -c "from incidents import f4; print(f4.run()['sweep_1_to_512'])"
```

With a 256-byte circular DMA buffer and two 128-byte bursts, both revisions deliver all bytes. The parent revision misses the final IDLE callback after TC. The fix adds IDLE(256) with zero new bytes. Both neighbouring lengths pass. Across 512 separate single bursts, the parent misses IDLE only at 256 and 512 bytes. The fixed revision misses none. The host executes the actual HT, TC and DMA IDLE branches against synthetic payloads and counters. The report establishes the trigger and callback order. Precise board timings are unknown.
