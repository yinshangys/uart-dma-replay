# README figures / 首页图表

[Banner](banner.svg) · [Logo](logo.svg) · [Architecture](architecture.svg) · [Wiring](wiring.svg) · [Throughput](throughput.svg) · [Replay](fifo.gif) · [Static replay / 静态对照](fifo.svg)

## Reading the charts / 读图

- **F407 / FreeRTOS** — The banner and animation align two [archived runs](../../bench/rtos/README.md) by RX interrupt number. Each received the same 1,027 B at 1 MBd with a load of 736 character times, repeat 1. Animation time is illustrative. Each cell covers 64 B except the final 3 B at IDLE.
- **512 与 1,024 槽** — 两次独立实测按接收中断序号对齐，纵向对照同一批输入。事件编号还包含启动和任务读取。512 槽在第 9 次接收中断首次拒收，即事件 10。事件 10、11、12、13、15 各拒收 64 B，最终交付 707 B。任务到事件 18 才读到首个不同字节，偏移 512，预期 `0x2D`，实际 `0x7A`。1,024 槽组峰值 896 槽，交付的 1,027 B 全部一致。
- **F103 / wiring** — [External RX on the F103](../../bench/f103/idle/README.md) uses ST-Link V2 over SWD (SWDIO ↔ PA13, SWCLK → PA14) to load SRAM. CH340 TXD at 3.3 V logic goes to PA10. Tie all grounds together. The diagram labels signals independently of connector positions. 断电后按板上信号名接线。保留开发板原有单一供电，CH340 的 RXD 和所有电源引脚均留空，PA9 无需连接。确认 PA10 没有第二个输出驱动。
- **F103 / architecture** — Solid arrows trace received data in the [IDLE experiment](../../bench/f103/idle/TRACE.md). Dashed arrows trace the observations read from SRAM. 实线表示串口数据流，虚线表示通过 SWD 读取的事件与快照。图中运行的是寄存器级固件，主循环负责解帧。
- **F103 / throughput** — The [CH340 → PA10 runs](../../bench/f103/external/README.md) use 8N1. Teal shows median wire bytes per second, including framing bytes. Orange marks the gapless reference of baud ÷ 10. 仅选取 6 轮 1 MiB 实测，按波特率从低到高分别为 1、1、1、3 轮。首个中断时已收 64 B，因此每轮速率为 (1,048,576 − 64) B 除以首末接收中断的间隔，按标称 64 MHz 换算。1 kB = 1,000 B。

## Rebuild offline / 离线重建

Run from the repository root. The [Python generator](../../tools/media.py) checks the archived data before drawing. No connected board is required.

```sh
python tools/media.py --check
python tools/media.py
python tools/media.py --gif
```

前两条只用 Python 标准库，分别检查、重绘 6 个 SVG。`--gif` 额外调用 [Node renderer](../../tools/media-gif.cjs)，需 Node.js 18+、Playwright、Chromium、中文字体及 FFmpeg 6+。可将 `CHANNEL` 设为 `msedge` 使用已安装的 Edge，将 `FFMPEG` 设为 FFmpeg 可执行文件的绝对路径。

`--check` compares SVG bytes only. GIF rendering depends on local fonts and browser versions.

## Workbench and video / 工作台与演示

```sh
python showcase.py
node tools/check_workbench.cjs build/lab/workbench.html
node tools/record_demo.cjs build/lab/workbench.html
```

The [browser check](../../tools/check_workbench.cjs) runs at 1366, 390 and 320 CSS pixels and checks the archive without external requests. The [recorder](../../tools/record_demo.cjs) assembles a captioned, silent MP4 from local browser captures. The default output is `build/demo/replay.mp4`. The same Playwright and browser setup applies. Use FFmpeg with libx264.

工作台内嵌所有数据。录制脚本实际操作页面，通过浏览器截取各步画面，按字幕时长合成无声视频。图表和视频均为实验记录的离线回放。
