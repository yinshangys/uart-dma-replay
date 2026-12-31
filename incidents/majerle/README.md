# MaJerle #2 · 数据一致，应用却多收到一次空调用

2019 年，用户在 Nucleo F413ZH 上移植 F4 示例，报告了一次长度为 0 的 `usart_process_data` 调用。见 [原报告](https://github.com/MaJerle/stm32-usart-uart-dma-rx-tx/issues/2)、[报告者复核](https://github.com/MaJerle/stm32-usart-uart-dma-rx-tx/issues/2#issuecomment-458301592)、[维护者确认](https://github.com/MaJerle/stm32-usart-uart-dma-rx-tx/issues/2#issuecomment-458311684)。我们比较了 F4 RTOS 示例的[父提交](https://github.com/MaJerle/stm32-usart-uart-dma-rx-tx/blob/6adc18f14f66972a961e25c2a5c80e1c1175b50b/projects/idle_line_irq_rtos_F4/Src/main.c#L115-L141)与[修复提交](https://github.com/MaJerle/stm32-usart-uart-dma-rx-tx/blob/e916a5971b269cfa321e71be98ba5032202857cc/projects/idle_line_irq_rtos_F4/Src/main.c#L115-L143)。

| 构造输入 | NDTR（按服务顺序） | 旧版调用长度 B | 修复后 B |
| --- | --- | --- | --- |
| 恰好一圈，HT → TC → IDLE | 32, 64, 64 | 32, 32, **0** | 32, 32 |
| TC 延后 1 字节，HT → TC → IDLE | 32, 63, 63 | 32, 32, 1 | 32, 32, 1 |
| 半圈后空闲，HT → IDLE | 32, 32 | 32 | 32 |

第一组在 TC 服务时，DMA 计数已重载，写位置由 32 回到 0。旧版处理完环尾后又提交了空的环头。随后的 IDLE 没有触发应用调用。两版发出的数据都与输入逐字节相同。测试同时验证每次服务对应的应用调用及其范围。

[记录](result.json)中的 `calls` 每项对应一次服务。空列表代表没有调用，`[0, 0]` 代表起点和长度都为 0 的一次调用。我们在主机执行两个固定版本的接收检查和发送函数，复用[现有外设替身](../../ports/majerle/shim.c)。输入数据与服务顺序是为隔离回绕条件构造的。原报告没有逐事件日志，本测试没有运行原板或 RTOS 调度器。

## Reproduce

Run from the project root with Python 3.10+. The first command validates the archived calls and bytes offline. The second requires a C11 compiler and fetches two SHA-256 pinned source files on the first run. Subsequent runs can use `m.run(offline=True)`. Upstream source stays in the local build cache.

```sh
python -c "import json; from incidents import majerle as m; m.check(json.loads(m.RESULT.read_text(encoding='utf-8')))"
python -c "import json; from incidents import majerle as m; print(json.dumps(m.run(), indent=2))"
```

The 64-byte example reads NDTR after DMA reload. The old code passes the tail and an empty head to the application during TC service. The fixed version omits only that empty call. Both echo identical bytes. Delaying TC by one byte and stopping at half transfer give two controls. In `calls`, each service has a list of `[offset, length]` pairs. An empty list means no call.

This host test observes and forwards calls to the original consumer. The IRQ schedule and payload are synthetic. It reproduces the reported symptom without inferring the reporter’s interrupt timings, hardware behavior or RTOS scheduling.
