# Changelog

## v2.9 · Closing and reopening the same HWFC pipe

- Track the difference between a successful open and an active receive buffer after exhaustion.
- Pause a reader or recovery at known checkpoints. Deliver buffer releases separately from UART_RX_DISABLED and count CLOSED callbacks.
- Compare five policies over 3,850 repeated-open sequences. Recheck the local close policy against 4,110 previous two-burst inputs and optionally run 300,000 more cycles.
- Explore the [standalone viewer](modem-pipe.html) or the workbench. The [reproduction notes](incidents/zephyrpipe/LIFECYCLE.md) cover assumptions and the caller's retry requirement.

## v2.8 · RX restarts and stale bytes after reopen

- Replay [STM32C5 #15](incidents/c5/README.md) across two HAL revisions, both callback paths and three receive events. Compare the reporter's proposed change and inspect ARM instruction order with an optional compile-only check.
- Trace [Zephyr #121235 section 7](incidents/zephyrpipe/README.md) through the modem pipe and the HWFC UART backend. Track partial reads, queued data, failed opens and outstanding references separately.
- Diagnose an in-callback receive restart with `python -m incidents rearm`. Export examples with `python -m incidents check --case c5 --out build/example`.
- Add both local comparisons to the [eight-case viewer](incidents.html) and workbench. [Validation](incidents/VALIDATION-2.8.md) describes the host experiments.

## v2.7 · First RX, recovery and TX space

- Reproduce three upstream fixes in [RT-Thread](incidents/rtthread/README.md), [Zephyr](incidents/zephyr/README.md) and [Betaflight](incidents/betaflight/README.md). The host probes execute pinned C paths with controlled inputs and compare results with independent expectations.
- Check a single case with `python -m incidents check --case rtthread`. The same selector works with native builds and offline HTML exports.
- Run `python -m incidents tx` on two consistent snapshots of a single DMA handoff. The checker separates false-full reports from smaller counting errors.
- Navigate all six cases in the standalone viewer or embedded workbench. Only the optional native run needs a compiler and verified upstream sources.

## v2.6 · Public UART regressions

- Replay [three public reports](incidents/README.md) with eight source files pinned by revision and SHA-256. Reuse the existing HAL branch extractor, LL port and v1 trace reader.
- Split H7 UART and DMA revisions in a controlled host experiment. Check the IDLE size and count the ordinary completion callbacks during a nested DMA interrupt.
- Check end-of-burst notifications even when payloads match. Preserve empty consumer calls separately from empty event outputs.
- Embed the case viewer in the workbench and run offline checks and native comparisons in CI.

## v2.5 · Byte origins

- Follow writes to ring slots across callbacks. Use `dma.py explain` to identify the first reread and export its shortest original callback prefix for the existing v1 replay engine.
- Reconstruct the controlled F103 overwrite from board summaries. Run both the cursor and the checked C adapter on the host. Keep modeled progress separate from the packed order, delivery count and byte fingerprints recorded on the device.
- Reuse the KW407A decoder and independent audit to test the same logic against 80 paired trials after deduplicating identical captures. Add the [step-by-step walkthrough](docs/BYTE_ORIGINS.md).

## v2.4 · Offline walkthrough

- Add a five-minute replay to the Chinese and English home pages, with a queue animation, signal-level wiring, architecture and measured throughput.
- Inspect both F103 HAL paths at either baud rate in the [offline workbench](workbench.html). Separate the 68 HAL summaries from the 39 event-level diagnoses. Fix the missing first frame number in the delayed interrupt view.
- Rebuild figures from captures and add browser smoke tests and a six-chapter video recorder. Build against an isolated set of verified SDK inputs.

## v2.3 · F103 HAL on hardware

- Run the real F1 HAL UART and DMA drivers and a static FreeRTOS receive task from SRAM. Verify the SDK inputs, SWD readback, captured payloads, event order and DWT counters.
- Compare HAL Size and the checked receiver on 56 runs. Reproduce silent duplicate delivery and explicit loss signaling on 12 additional controlled overwrites. Keep the fault image separate from timing measurements.
- Add a [reproduction guide](bench/f103/cube/README.md) and [ARM memory accounting](docs/CUBE_FOOTPRINT.md).

## v2.2 · Open-source packaging

- License project-owned materials under MIT. Preserve upstream notices and document the source of bundled firmware and third-party components.
- Define how to share minimal synthetic traces, propose changes and report sensitive issues privately.
- Pin CI actions and Python. Add Windows and macOS replay checks to the Linux build and host tests. CI never arms a board.
- Add offline tests for attribution, SDK header isolation and the checksums of the bundled FreeRTOS source subset.

## v2.1 · HAL integration and workbench

The C11 receiver gained an STM32Cube adapter, a static FreeRTOS consumer task, API documentation and native tests. The QEMU exercise runs the real M4 kernel against simulated peripherals. The portable viewer combines F103 and F407 evidence.

## v2.0 · Offline diagnosis

Locate the first fault, compare the first differing byte and review queue depth and timing on 39 captured sessions. Reports and inputs can be exported separately.

## v1.9 · Variable-length receive and endurance

Added 32 F103 hardware captures at two baud rates and a 160 MiB fixed-frame run over one open serial port. The two experiments use separate firmware images.

## v1.0 through v1.8

See [the historical notes](HISTORY.md) for the early reproducers, receiver variants, timing gates, parser recovery and archived F407 and F103 experiments.
