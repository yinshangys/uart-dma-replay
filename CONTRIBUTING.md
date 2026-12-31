# Contributing · 参与开发

中文或英文均可。一次改动集中解决一个可复现的问题。最有用的材料是最小输入、期望结果和实际结果。涉及产品数据或设备风险时，请先读 [SECURITY.md](SECURITY.md)。

Issues and pull requests are welcome in Chinese or English. A small input that reproduces a failure is especially useful. See [SECURITY.md](SECURITY.md) before posting logs or device information.

## Start offline · 先做离线复现

Use Python 3.12 from the repository root. These checks use the standard library and the saved measurements. No board is required.

```sh
python lab.py check idle
python lab.py check endurance
python triage.py --all --out build/triage
```

Open `build/triage/index.html` locally. When reporting a difference, name the capture, event number and byte offset. Event numbers start at 1. Byte offsets start at 0. Fault injection cases should show their intended faults. The archive check verifies the expected behavior independently.

报告问题时请注明采集编号、事件号与字节偏移。事件号从 1 开始，字节偏移从 0 开始。注入错误的场景应能检出相应错误。请区分“归档复核通过”和“发送流与交付流逐字节一致”。

## Tests · 运行测试

A C11 compiler is required for host models. Set `CC` in the current shell if `cc` is unavailable. For example, use `export CC=clang` on macOS, `export CC=gcc` on Linux or `$env:CC='zig cc'` in Windows PowerShell with Zig on PATH.

```sh
python -m unittest discover -s tests -p "test_triage.py" -v
python -m unittest discover -s tests -p "test_integration_cube.py" -v
python -m unittest discover -s tests -v
```

Add a small regression test that fails before the fix. If changing a generated page, modify its generator, rebuild it and compare the checked-in copy. For example, `python showcase.py` produces `build/lab/workbench.html`. The [workflow](.github/workflows/ci.yml) lists the other generators. ARM builds use Zig 0.13.0. Header downloads and upstream comparisons are separate from offline replay.

修复时尽量提供一个修复前会失败的测试。页面改动请同时提交生成器和重建后的页面。交叉编译和上游源码下载见 [接入指南](docs/API.md)。自定义 C 适配器会在主机执行，请先审查其来源。

## New evidence · 新增实验记录

- Keep original captures intact. Use a fresh output directory for each run. The [F103 IDLE](bench/f103/idle/README.md) and [F407 RTOS](bench/rtos/README.md) notes describe different setups.
- Separate measurements from simulated or generated inputs. Include the firmware identity, board, clock, serial settings, wiring, stimulus and the command that checks the evidence. Keep failed trials identifiable.
- A regression test should reject a damaged copy of a capture. Mutate a temporary copy only.
- Check logs, screenshots and generated HTML for private data. Do not include credential files, SDK caches, the `build/` directory or unreviewed firmware dumps.

保留原始记录。新实验分目录采集，注明硬件、时钟、连接、发送条件、固件摘要和复核命令。模拟与实测分开存放。破坏性反例只改临时副本。公开前检查日志与网页内嵌的原始字节。

## Sending a change · 提交改动

Include the exact commands run and note any checks you could not run. Identify third-party code and its source in [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md). Submit only work you can contribute under the applicable terms. Project contributions use the [MIT license](LICENSE).

请说明实际执行的命令与未覆盖的环境。新增外部组件须注明来源、版本、许可与分发范围。项目自有贡献采用 MIT 许可。
