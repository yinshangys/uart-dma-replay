# ![UART DMA Replay](docs/media/banner.svg)

[中文](README.md) · [Offline workbench](workbench.html) · [Public cases](incidents.html) · [Integration guide](docs/API.md#english-guide) · [Diagnostic rules](docs/TRIAGE.md) · [Changelog](CHANGELOG.md)

**An STM32 receiver lost 320 bytes. Which interrupt dropped the first batch?** UART DMA Replay puts circular DMA interrupts, queue activity and task reads on one timeline. Replay board captures with Python or integrate the C11 receiver into your own firmware.

**160 B written, 160 B read, 32 B read twice.** Choose “HAL 实测 → 追踪重复字节” to inspect the first reread or run `python dma.py explain samples/09-hold.json`. The [replayable case](docs/BYTE_ORIGINS.md#english) uses the callback order recorded on an F103. Per-callback offsets are reconstructed.

## Close and reopen a Zephyr modem pipe

In the [offline experiment](modem-pipe.html) switch from reading 11 to 12 bytes out of 48. Reading one more byte frees a block for RX recovery. The same open result can otherwise hide an inactive receiver. Compare actual CLOSED callbacks when work runs between individual buffer releases and the final UART stop event.

Run `python -m incidents.zephyrpipe.lifecycle check` to check the saved results or `python -m incidents.zephyrpipe.lifecycle run --stress` to build the pinned C paths and exercise three additional 100,000-cycle runs. See the [test conditions](incidents/zephyrpipe/LIFECYCLE.md#english) for the local retry and data retention policies.

## Check upstream reports

Run `python -m incidents check` offline. The [case viewer](incidents.html) compares eight host experiments.

[STM32C5 #15](incidents/c5/README.md#english) restarts reception from a callback. A successful restart can be undone when the interrupt handler returns. The reporter's proposal recovers the next burst in the host test. [Zephyr #121235, section 7](incidents/zephyrpipe/README.md#english) delivers LDNEW after closing and reopening a modem pipe. A local candidate releases both pending and partially read events before the next allocation. See the [test matrix](incidents/VALIDATION-2.8.md) for controls and scope.

Try [RT-Thread #6547](incidents.html#rtthread) first. A continuous 160-byte first burst yields just 32 bytes of notifications on the old driver. Pausing after 32 bytes hides the bug. [Zephyr #68313](incidents/zephyr/README.md) checks the first seven bytes after the shell runs out of RX buffers. [Betaflight #15912](incidents/betaflight/README.md) replays a DMA handoff in the TX free-space query. Two schedules produce 0 or 1,011 free bytes instead of 1,013.

[H7 #120](incidents/h7/README.md) reports a full 2,048-byte buffer for 500 bytes under an injected DMA preemption. [F4 #34](incidents/f4/README.md) misses an end-of-burst callback. [MaJerle #2](incidents/majerle/README.md) calls the consumer with an empty span. The latter two pass a byte-only check.

See the [replay guide](incidents/README.md#english) to compile the pinned C paths, inspect the assumptions and check your own RX restarts, IDLE boundaries or TX free-space reports. Limit a check or native run to one case with `--case zephyr`, for example.

## Replay a failure in five minutes

1. Download and extract the repository. Open **[workbench.html](workbench.html)** in a local browser. No board, server or network connection is required.
2. In **逐事件诊断** (event diagnostics), choose the F407 **512-slot** run. The queue first rejects 64 B at event **10**. Select **字节首差** (first byte mismatch) to jump to event **18**. Only then does the task read `0x7A` instead of `0x2D` at offset 512.
3. Switch to **1,024 slots**. With the same 1,027 B input and task load, peak occupancy reaches 896 slots and every byte matches. Open **HAL 实测** (HAL measurements) to compare the frame sequences delivered by two receivers.

![The F407 queue rejects five 64-byte batches at 512 slots. At 1,024 slots it accepts all 1,027 bytes.](docs/media/fifo.gif)

[Static comparison](docs/media/fifo.svg) · [F407 captures](bench/rtos/README.md) · The animation slows down two independent runs and aligns them by RX interrupt number. RX interrupt 9 is event 10 because event numbers also count startup and task reads.

### Recheck the archives

Run from the repository root. Use Python 3.10 or later. We recommend 3.12. These commands use the standard library and never open a device.

```sh
python lab.py check cube
python lab.py check idle
python lab.py check endurance
python triage.py --all --out build/triage
```

Open `build/triage/index.html` to inspect seven F407 and 32 F103 IDLE captures event by event. The HAL comparison has its own check. Fault injection tests pass when the intended faults are detected. Keep `traces.json` to replay the same inputs. For your own captures, see the [recorder](firmware/trace_recorder.h) and [input format](docs/TRIAGE.md).

## How can a duplicate frame pass CRC?

The [STM32F103C8T6 HAL and FreeRTOS experiment](bench/f103/cube/README.md) uses the same FIFO and parser for both strategies. The `cursor` path computes a circular delta from the HAL callback’s `Size`. The `checked` path also checks the DMA remaining count and pending boundary flags.

**Controlled overwrite.** The sender transmits eight frames numbered 0 through 7. Interrupt service is delayed until DMA writes 160 B into the 128 B ring, overwriting the first 32 B. When service resumes, HT, IDLE and TC callbacks report `Size` values of 64, 32 and 128 in that order. All 12 runs across two baud rates reproduced the sequences below.

| Strategy | Frame numbers delivered to the application | Observation |
| --- | --- | --- |
| `cursor` | `4 1 2 3 4 1 2 3 4 5 6 7` | 12 deliveries. Even the duplicates passed CRC. |
| `checked` | `6 7` | Two rejections, one gap report. Delivery resumed after resynchronization. |

**Cost of checking.** A separate set of 56 board runs covers 30 B tails, half and full ring boundaries, split writes, damaged frames and streaming. The table uses only the 32 KiB streams, with medians over three runs per strategy at each rate.

| Baud rate | Cursor | Checked | Cursor cycles/B | Checked cycles/B |
| ---: | ---: | ---: | ---: | ---: |
| 115,200 Bd | 2.81% | 2.87% | 155.47 | 159.04 |
| 1,000,000 Bd | 22.01% | 22.52% | 155.71 | 159.31 |

At 1 MBd the extra checks increased the measured share by **0.51 percentage points**. Each percentage is the sum of DWT cycles inside the instrumented RX interrupt and task handlers divided by elapsed cycles in the observation window. In this build, the receiver object including its task stack occupies **3,168 B**. See the [memory breakdown](docs/CUBE_FOOTPRINT.md).

## Integrate the receiver

![In the F103 register-level IDLE experiment, the ISR feeds a FIFO, the main loop decodes frames and the host reads SRAM for offline analysis.](docs/media/architecture.svg)

The diagram shows the [register-level F103 IDLE experiment](bench/f103/idle/TRACE.md). Solid arrows carry incoming data. Dashed arrows trace captured events. In the HAL example a statically allocated FreeRTOS task handles decoding and recovery.

- **C11 core.** Start with [udr_port.h](firmware/udr_port.h) and the [minimal examples](firmware/examples/README.md). DMA and UART interrupts form one serialized producer with a single consumer.
- **STM32Cube.** Follow the [integration guide](docs/API.md#english-guide) to configure USART1, circular DMA and IRQ priorities. Add the [HAL adapter](firmware/integration/cube_rx.c) and [receiver task](firmware/integration/receiver.c). The HAL results above come from the F103. The F407 queue experiment uses register-level firmware.

## F103 wiring and throughput

![ST-Link V2 uses PA13 and PA14 for SWD. CH340 TXD at 3.3 V logic connects to PA10. All three share ground.](docs/media/wiring.svg)

Power down before wiring by signal name. Keep the board’s existing single supply. Leave CH340 RXD, its power pins and PA9 open. Check that no other output drives PA10. ST-Link loads the test image into SRAM over SWD. Capture resets the target. See the [hardware procedure](bench/f103/cube/README.md).

![Six 1 MiB runs from CH340 to F103. Median throughput at 1 MBd was 90.336 kB/s.](docs/media/throughput.svg)

The [throughput test](bench/f103/external/README.md) measures the interval from the first to the last DMA interrupt, including protocol bytes and sender gaps. At 1 MBd, gapless 8N1 would carry 100 kB/s. Pin measurements showed about 11 bit times between most adjacent start bits.

A [separate 160 MiB endurance test](bench/f103/endurance/README.md) used fixed-frame firmware and one serial session. Over 1,859.03 seconds on the board, it checked 5,242,880 frames and observed 79 wraps of the 16-bit sequence number. It recorded no sequence, payload, CRC, UART or DMA errors.

## Development and contributions

```sh
python -m unittest discover -s tests -v
python showcase.py
python tools/media.py --check
```

The full suite needs a C11 compiler. The workbench rebuilds to `build/lab/workbench.html`. ARM cross-builds use Zig 0.13.0. See the [CI workflow](.github/workflows/ci.yml) and the [figure sources and calculations](docs/media/README.md).

[Earlier experiments](HISTORY.md) · [Contributing](CONTRIBUTING.md) · [Security](SECURITY.md) · [MIT license](LICENSE) · [Third-party notices](THIRD_PARTY_NOTICES.md)
