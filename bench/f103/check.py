"""Verify the STM32F103C8T6 archive offline, without an OpenOCD installation."""
import argparse
import binascii
import hashlib
from pathlib import Path
import re
import struct


DATA = Path(__file__).resolve().parent / "data"
CORE_FRAMES = 4096
# Payload lengths cycle through 0..48, with eight wire bytes of overhead.
CORE_BYTES = sum(8 + seq % 49 for seq in range(CORE_FRAMES))
CORE_WORDS = (0x50415353, 0, CORE_BYTES, CORE_FRAMES, 0)
IMAGE_BASE = 0x20000000
IMAGE_SIZE = 8192
IDENTITY = ("0xe000ed00: 411fc231", "0xe0042000: 20036410", "0x1ffff7e0: 0040")
FAULTS = "0xe000ed28: 00000000 00000000 00000000"
SHUTDOWN = "shutdown command invoked"
# Pin the bytes actually run. A matching pair of edited files is not a valid archive.
IMAGES = {
    "core": "c9c59c146560a4e5e2a6b36b48756f5986989666455e37b992e5b4ba4e6ebe51",
    "timer": "f2e6c3209845bbeee05eed73412432b110cf830c89a3206760e77ea389cfbcd7",
    "uart": "de8edbdc83416c8686b6bef1328d36ceac13f07939384fa03039580aabc70008",
}
CASES = tuple(f"{mode}-r{i}" for mode in IMAGES for i in range(1, 4))
DMA_CONFIG = {
    # source, USART_BRR, DMA_CCR5, DMA_CPAR5
    "timer": (1, 0, 0x1AF, 0x40000038),
    "uart": (2, 69, 0xAF, 0x40013804),
}


def _require(ok, why):
    if not ok:
        raise ValueError(why)


def _check_log(log, session, sp, address, capture):
    """Pair ordered transfers and every logged report word with the capture."""
    events, volts, transfers, offset = [], [], [], 0
    lines = [" ".join(line.lower().split()) for line in log.decode("utf-8-sig").splitlines()
             if line.strip()]
    for line in lines:
        _require(not re.search(r"^error\s*:|\b(failed|timeout|aborted)\b", line),
                 f"OpenOCD error: {line}")
        if "target voltage:" in line:
            volts.append(line.partition("target voltage:")[2].strip())
        elif "swd dpidr" in line or "processor detected" in line:
            events.append(line)
        elif line.startswith("msp (/32):") or line.startswith("xpsr (/32):"):
            events.append(line)
        elif line.startswith("xpsr:") and f"msp (/32): {sp:#x}" in events:
            pc = re.search(r"pc: 0x([0-9a-f]+) ", line)
            _require(pc and IMAGE_BASE <= int(pc[1], 16) < IMAGE_BASE + IMAGE_SIZE,
                     "execution outside SRAM test image")
            events.append("sram pc")
        elif line.startswith("0x200"):
            # mdw wraps long records. Each continuation must start at the next word.
            key, colon, text = line.partition(":")
            _require(colon and text and key == f"{address + offset:#x}", "wrong SRAM address")
            if not offset:
                events.append("report")
            _require(events[-1] == "report", "out-of-order SRAM continuation")
            for word in text.split():
                _require(offset < len(capture) and word == capture[offset:offset+4][::-1].hex(),
                         f"report word {offset // 4} differs from capture")
                offset += 4
        elif line.startswith(("downloaded ", "verified ", "dumped ")):
            duration = re.search(r" bytes in ([0-9]+(?:\.[0-9]+)?)s\b", line)
            _require(duration and float(duration[1]) > 0, "missing transfer timing")
            transfers.append(duration[1])
            events.append(line.partition(" in ")[0])
        elif " bytes written at address " in line:
            events.append(line)
        elif line.startswith("case=") or line in ("running", SHUTDOWN) or re.match(r"^0x\w+:", line):
            events.append(line)
    _require(len(volts) == 1 and re.fullmatch(r"\d+(?:\.\d+)?", volts[0])
             and 2.0 <= float(volts[0]) <= 3.6, "missing or invalid target voltage")
    _require(offset == len(capture), "incomplete SRAM report")
    expected = [
        "info : swd dpidr 0x1ba01477", "info : [stm32f1x.cpu] cortex-m3 r1p1 processor detected",
        f"case={session}", *IDENTITY,
        f"{IMAGE_SIZE} bytes written at address {IMAGE_BASE:#x}",
        f"downloaded {IMAGE_SIZE} bytes", f"verified {IMAGE_SIZE} bytes",
        f"dumped {IMAGE_SIZE} bytes", f"msp (/32): {sp:#x}", "xpsr (/32): 0x01000000",
        "sram pc", "report", FAULTS,
        f"dumped {len(capture)} bytes", "running", SHUTDOWN,
    ]
    for i, item in enumerate(expected):
        _require(i < len(events) and events[i] == item, f"expected log event {i + 1} {item!r}")
    _require(len(events) == len(expected) and lines[-2:] == ["running", SHUTDOWN],
             "extra log events")
    return volts[0], tuple(transfers)


def _wire(seq):
    """Independent COBS + CRC-16/CCITT-FALSE encoding of one 32-byte frame."""
    payload = bytes((seq * 19 + i * 73) % 11 for i in range(24))
    raw = struct.pack("<BHB", 0xA5, seq, len(payload)) + payload
    raw += struct.pack("<H", binascii.crc_hqx(raw, 0xFFFF))
    return b"".join(bytes([len(run) + 1]) + run for run in raw.split(b"\0")) + b"\0"


def _report(mode, data):
    if mode == "core":
        _require(len(data) == 4 * len(CORE_WORDS), "wrong core report size")
        _require(struct.unpack("<5I", data) == CORE_WORDS, "inconsistent core result")
        return 0x200018C0, {"frames": CORE_FRAMES, "bytes": CORE_BYTES, "gaps": 0}

    _require(len(data) == (448 if mode == "uart" else 384), "wrong DMA report size")
    words = struct.unpack_from("<96I", data)
    source, brr, ccr, cpar = DMA_CONFIG[mode]
    size, frames, injected_at, frame_bytes = 64, 512, 256, 32
    header = (0x50415353, 0, source, 0x411FC231, 0x20036410, 64,
              8000000, brr, ccr, cpar, 15, size, frames, injected_at, frame_bytes, 2)
    _require(words[:16] == header, "wrong DMA header or peripheral configuration")
    total = frames * frame_bytes
    ring = _wire(frames - 2) + _wire(frames - 1)
    for gap in (0, 1):
        # A combined HT|TC invalidates one ring. The parser drops one additional
        # frame through the next delimiter before it can deliver valid packets.
        pos = 16 + 40 * gap
        accepted = total - gap * size
        lost = gap * (size // frame_bytes + 1)
        expected = (
            gap, total, frames - gap, frames // 2 - gap, frames // 2 - gap, gap, 0,
            accepted, accepted, frames - lost, gap, gap, 0, 0,
            injected_at + lost if gap else 0, frames - 1, size, total,
            gap * 0x60000, gap * size, gap * (1 << 15), frame_bytes, 0, 0,
        )
        for i, want in enumerate(expected):
            _require(words[pos+i] == want, f"DMA trial {gap} counter {i} expected {want}")
        _require(data[(pos+24)*4:(pos+40)*4] == ring, f"DMA trial {gap} ring mismatch")
    counts = {"normal_frames": words[25], "recovery_frames": words[65],
              "first_recovered": words[70], "dma_bytes": words[17] + words[57]}
    if mode == "uart":
        # PA10 high/low/high input check, TIM2_UP and DMA1 CH2 drive the bias.
        # One start bit, eight data bits and three high slots per received byte.
        details = struct.unpack_from("<16I", data, 384)
        slots = 1 + 8 + 3
        expected = (0b101, 8, brr - 1, 1 << 8, 0x40010810, slots,
                    0xA91, 0x20, 0, 0, 0x2004, 0x40, 0, 0,
                    counts["dma_bytes"], counts["dma_bytes"] * slots)
        for i, want in enumerate(expected):
            _require(details[i] == want, f"UART stimulus word {i} expected {want}")
        counts.update(brr=brr, bias_writes=details[15], uart_errors=details[9])
    return 0x20003000, counts


def _read_case(folder, pinned):
    folder = Path(folder)
    name = folder.name
    _require(name in CASES and folder.is_dir(), f"missing or unknown session {name}")
    mode = name.split("-")[0]
    result_file = "core.bin" if mode == "core" else "dma.bin"
    files = {"firmware.bin", "readback.bin", "run.log", result_file}
    try:
        _require({p.name for p in folder.iterdir()} == files, "wrong session files")
        image = (folder / "firmware.bin").read_bytes()
        _require(len(image) == IMAGE_SIZE, "incomplete firmware image")
        _require(image == (folder / "readback.bin").read_bytes(), "image readback mismatch")
        if pinned:
            _require(hashlib.sha256(image).hexdigest() == IMAGES[mode], "unexpected firmware")
        sp, entry = struct.unpack_from("<2I", image)
        _require(sp == (0x20002000 if mode == "core" else 0x20003000) and entry & 1
                 and IMAGE_BASE + 64 <= entry < IMAGE_BASE + IMAGE_SIZE, "bad vector table")
        data = (folder / result_file).read_bytes()
        address, counts = _report(mode, data)
        log = (folder / "run.log").read_bytes()
        voltage, timing = _check_log(log, name, sp, address, data)
        return dict(case=name, volts=voltage, **counts), timing
    except (ValueError, OSError) as exc:
        raise ValueError(f"{name}: {exc}") from exc


def check_case(folder, *, pinned=True):
    """Set pinned=False only for a newly compiled image outside the archive."""
    return _read_case(folder, pinned)[0]


def check_archive(path=DATA):
    """Check all rounds for complete evidence and detect repeated transfer logs."""
    root = Path(path)
    _require(root.is_dir(), f"missing archive {root}")
    names = {p.name for p in root.iterdir()}
    _require(names == set(CASES), f"missing or unexpected sessions {sorted(names ^ set(CASES))}")
    rows, seen = [], set()
    for name in CASES:
        row, key = _read_case(root / name, pinned=True)
        _require(key not in seen, f"{name}: duplicate transfer timings")
        seen.add(key)
        rows.append(row)
    return rows


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", nargs="?", type=Path, default=DATA)
    args = parser.parse_args()
    try:
        rows = check_archive(args.folder)
    except (ValueError, OSError) as exc:
        parser.exit(1, f"FAIL {exc}\n")
    for row in rows:
        print("PASS", " ".join(f"{key}={value}" for key, value in row.items()))


if __name__ == "__main__":
    main()
