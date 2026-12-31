"""Audit v1.7 SRAM captures using only the Python standard library.

Run from the project root with python -m bench.f103.stream.check.
No OpenOCD process, serial handle or compiler is used here.
"""
import argparse
import binascii
from functools import lru_cache
import hashlib
import json
import math
from pathlib import Path
import re
import struct


DATA = Path(__file__).resolve().parent / "data"
CPU, CHIP, CLOCK = 0x411FC231, 0x20036410, 64_000_000
BASE, STACK, RESULT = 0x20000000, 0x20003FE0, 0x20004000
IMAGE_SIZE, RING = 8192, 128
CONFIG, HEAD = struct.Struct("<8I"), struct.Struct("<64I")
NREPORT = HEAD.size + RING
SHA256 = "78b20f13501dd2492612f0b56f40cc77b7f960e1fbe1e0ffe8f894bc920601bf"
SOAK_IMAGE = "b3bf13ba8ba6f2a2463705baa751d3da141ddd95ecb3d38b06645c234e5d2a3f"
EXTERNAL_IMAGE = "fd1041194467dd78ff407fa1d7a83f99f9bd8239e036f991348a22823a2e9537"
SOAK_BYTES = 10_747_904
# Case identities are fixed independently of the contents of the data directory.
# Nominal baud, intended bytes, timer ticks/bit, repetitions.
MATRIX = (
    (115200, 32768, 556, 3), (250000, 32768, 256, 3),
    (500000, 32768, 128, 3), (1000000, 32768, 64, 3),
    (1000000, 1048576, 64, 3), (115200, 1048576, 556, 1),
    (115200, 32768, 545, 3), (115200, 32768, 567, 3),
    (1000000, 32768, 63, 3), (1000000, 32768, 65, 3),
    (1000000, SOAK_BYTES, 64, 1),
)
CASES = tuple(f"local-{baud}-{n}-{ticks}-r{run}"
              for baud, n, ticks, count in MATRIX for run in range(1, count+1))


def require(ok, why):
    if not ok:
        raise ValueError(why)


def _config(name, data):
    require(len(data) == CONFIG.size, "wrong config length")
    words = CONFIG.unpack(data)
    magic, mode, baud, n, brr, ticks, run, digest = words
    require(magic == 0x1731F103 and mode in (1, 2), "bad config signature or mode")
    require(baud in (115200, 250000, 500000, 1000000), "unsupported baud")
    if n == SOAK_BYTES:
        require((mode, baud, ticks) == (1, 1000000, 64), "bad endurance setup")
    else:
        require(4096 <= n <= 1048576 and not n % RING, "byte count must end on a full ring")
    require(brr == (CLOCK + baud//2)//baud, "BRR does not match baud")
    require((mode == 1 and abs(ticks-brr) <= brr//10) or
            (mode == 2 and ticks == 0), "invalid source period")
    source = "local" if mode == 1 else "external"
    require(1 <= run <= 9 and name == f"{source}-{baud}-{n}-{ticks}-r{run}",
            "case name disagrees with config")
    require(digest == magic ^ mode ^ baud ^ n ^ brr ^ ticks ^ run, "config checksum")
    return words


def _log(raw, name, config, report, external, *, trace=None, layout=None, stack_limit=None):
    """Normalize OpenOCD wrapping and compare both memory regions word for word."""
    stack, result, image_size, nreport, stack_min = layout or (
        STACK, RESULT, IMAGE_SIZE, NREPORT, BASE+0x3400)
    events, durations, volts = [], [], []
    lines = [" ".join(line.lower().split()) for line in raw.decode("utf-8-sig").splitlines()
             if line.strip()]
    # These ranges are contiguous. Their reads must still lie on opposite sides
    # of the test start, even if OpenOCD splits a dump across multiple lines.
    offsets = {stack: 0, result: 0}
    trace_base = BASE + image_size
    if trace is not None:
        require(0 < len(trace) <= 5120 and len(trace) % 20 == 0, "invalid trace extent")
        offsets[trace_base] = 0
    for line in lines:
        require(not re.search(r"^error\s*:|\b(failed|timeout|aborted)\b", line),
                f"OpenOCD error: {line}")
        if "target voltage:" in line:
            volts.append(line.partition("target voltage:")[2].strip())
        elif "swd dpidr" in line or "processor detected" in line:
            events.append(line)
        elif line.startswith(("msp (/32):", "xpsr (/32):")):
            events.append(line)
        elif line.startswith("xpsr:"):
            # FreeRTOS thread-mode tasks use PSP. The debugger resets on MSP.
            running = f"msp (/32): {stack:#x}" in events
            reg = "psp" if layout is not None and running else "msp"
            hit = re.fullmatch(r"xpsr: 0x([0-9a-f]+) pc: 0x([0-9a-f]+) " + reg +
                               r": 0x([0-9a-f]+)", line)
            require(hit, "bad target register snapshot")
            xpsr, pc, sp = (int(x, 16) for x in hit.groups())
            require(xpsr & 0x01000000 and not xpsr & 511, "not Thumb thread mode")
            if running:
                require(BASE <= pc < BASE+image_size and stack_min <= sp <= (stack_limit or stack),
                        "execution or stack outside SRAM")
                events.append("sram pc")
            else:
                events.append("reset pc")
        elif line.startswith("0x200"):
            key, colon, text = line.partition(":")
            require(colon and text and re.fullmatch("0x[0-9a-f]{8}", key), "bad SRAM log")
            addr = int(key, 16)
            start, blob, event = ((stack, config, "config") if addr < result
                                  else (result, report, "report"))
            if trace is not None and trace_base <= addr < trace_base+5120:
                start, blob, event = trace_base, trace, "trace"
            pos = offsets[start]
            require(addr == start + pos, f"unexpected {event} address")
            if not pos:
                events.append(event)
            require(events[-1] == event, f"out-of-order {event} dump")
            for word in text.split():
                require(pos < len(blob) and word == blob[pos:pos+4][::-1].hex(),
                        f"{event} word {pos//4} differs from binary")
                pos += 4
            offsets[start] = pos
        elif line.startswith(("downloaded ", "verified ", "dumped ")):
            hit = re.search(r" bytes in ([0-9]+(?:\.[0-9]+)?)s\b", line)
            require(hit and 0 < float(hit[1]) < math.inf, "bad transfer timing")
            durations.append(float(hit[1]))
            events.append(line.partition(" in ")[0])
        elif (" bytes written at address " in line or line.startswith(("case=", "stream_ready"))
              or line in ("running", "shutdown command invoked") or re.match(r"^0x\w+:", line)):
            events.append(line)
    require(len(volts) == 1 and re.fullmatch(r"\d+(?:\.\d+)?", volts[0])
            and 2.0 <= float(volts[0]) <= 3.6, "missing or invalid probe voltage")
    if trace is not None:
        require(offsets.pop(trace_base) == len(trace), "incomplete trace dump")
    require(offsets == {stack: CONFIG.size, result: nreport}, "incomplete memory dump")
    expected = [
        "info : swd dpidr 0x1ba01477", "info : [stm32f1x.cpu] cortex-m3 r1p1 processor detected",
        f"case={name}", f"0xe000ed00: {CPU:08x}", f"0xe0042000: {CHIP:08x}",
        "0x1ffff7e0: 0040", "reset pc",
        f"{image_size} bytes written at address {BASE:#x}",
        f"downloaded {image_size} bytes", f"verified {image_size} bytes",
        f"dumped {image_size} bytes",
        f"{CONFIG.size} bytes written at address {stack:#x}",
        f"downloaded {CONFIG.size} bytes", f"verified {CONFIG.size} bytes",
        "config", f"msp (/32): {stack:#x}", "xpsr (/32): 0x01000000",
        *(["stream_ready"] if external else []),
        "sram pc", "report", "0xe000ed28: 00000000 00000000 00000000",
        f"dumped {nreport} bytes",
        *(["dumped 5120 bytes", "trace"] if trace is not None else []),
        "running", "shutdown command invoked",
    ]
    for i, token in enumerate(expected):
        require(i < len(events) and events[i] == token, f"expected event {i+1} {token!r}")
    require(len(events) == len(expected) and lines[-2:] == expected[-2:], "extra log events")
    return volts[0], tuple(durations)


def _wire(seq):
    """Generate the expected frame without calling the sender or C encoder."""
    data = bytearray(struct.pack("<BHB", 0xa5, seq, 24))
    data.extend((19*seq + 73*j) % 11 for j in range(24))
    data.extend(struct.pack("<H", binascii.crc_hqx(data, 0xffff)))
    # Every zero terminates a COBS run. A 30-byte body cannot require a 0xff run.
    packet = bytearray(32)
    start = 0
    for i, b in enumerate(data, start=1):
        packet[i] = b
        if not b:
            packet[start] = i-start
            start = i
    packet[start] = 31-start
    return bytes(packet)


@lru_cache(maxsize=8)
def _reference_hash(n):
    """Cache only the independently generated reference, never a receipt."""
    digest = hashlib.sha256()
    for seq in range(n//32):
        digest.update(_wire(seq))
    return digest.hexdigest()


def _unique_fields(pairs):
    receipt = dict(pairs)
    require(len(receipt) == len(pairs), "duplicate host receipt field")
    return receipt


def _host(path, baud, n):
    """A local write confirms only the PC end. Check the MCU independently."""
    host = json.loads(path.read_bytes(), object_pairs_hook=_unique_fields)
    require(isinstance(host, dict), "missing host receipt")
    require(host.get("host_complete") is True and host.get("board_verified") is False,
            "invalid host completion flags")
    require(all(type(host.get(k)) is int for k in ("baud", "nbytes", "frames", "written")),
            "invalid host counter type")
    require([host.get(k) for k in ("baud", "nbytes", "frames", "written")] ==
            [baud, n, n//32, n], "wrong host transfer size or baud")
    port = host.get("port")
    require(host.get("backend") in ("pyserial", "powershell") and isinstance(port, str)
            and re.fullmatch(r"COM[1-9]\d{0,3}|/dev/tty(?:USB|ACM)\d+", port) and port != "COM1",
            "invalid host port or backend")
    elapsed = host.get("elapsed_ms")
    require(type(elapsed) in (int, float) and 0 < elapsed < math.inf, "invalid host duration")
    require(host.get("sha256") == _reference_hash(n), "unexpected host stream")
    return dict(host_bytes=n, host_elapsed_ms=elapsed)


def _report(config, raw):
    require(len(raw) == NREPORT, "wrong report length")
    _, mode, baud, n, brr, ticks, run, _ = config
    local = mode == 1
    h = HEAD.unpack_from(raw)
    require(h[:8] == (0x50415353, 0, CPU, CHIP, 64, CLOCK, 0x0038840A, 2),
            "incomplete run, wrong target or clock")
    require(h[8:16] == config, "report does not match config")
    rx = (8 if local else 4, 5 if local else 0, brr, 0x2004, 0x41, 0xAF, 0x40013804, RING)
    source = (ticks-1, 256, 0xAB1, 0x40010810, 1280) if local else (0,)*5
    require(h[16:24] == rx and h[24:29] == source, "GPIO, USART or DMA configuration")
    require(h[29:32] == (0, 0, RING), "USART or DMA errors, or final CNDTR5")
    irqs, frames = n//64, n//32
    require(h[32:39] == (irqs, irqs//2, irqs//2, 0, n, n, frames), "IRQ or delivery totals")
    require(not any(h[39:48]), "lost window, dropped bytes, invalid frames or bad samples")
    peak, matched, first, last, bad_seq, bad_payload = h[48:54]
    require(64 <= peak <= 512 and not peak % 64, "impossible FIFO high water mark")
    end = 4 if local else ((frames-1) & 65535) + 1  # sequence wraps after 2 MiB
    require((matched, first, last, bad_seq, bad_payload) == (frames, 0, end-1, 0, 0),
            "unexpected sequence or payload")
    require(raw[HEAD.size:] == b"".join(_wire(seq) for seq in range(end-4, end)),
            "last two received DMA halves differ from the wire reference")
    lo, hi, shortest, longest, latency, left, idle, finish, begin, start = h[54:]
    cycles = lo + (hi << 32)
    intervals = irqs - 1
    require((finish-begin) & 0xffffffff == lo and (begin-start) & 0xffffffff == latency,
            "DWT timestamps disagree")
    # Each extreme was observed at least once. Bound the total more tightly
    # than simply multiplying the minimum and maximum by the sample count.
    require(shortest > 0 and shortest <= longest and latency > 0 and
            shortest*(intervals-1)+longest <= cycles <= longest*(intervals-1)+shortest,
            "impossible IRQ intervals")
    require(idle <= irqs, "excess observations of sticky IDLE flag")
    if local:
        nominal = 64 * 10 * ticks
        require(abs(cycles - intervals*nominal) <= 2000, "DWT vs wire duration")
        require(max(abs(shortest - nominal), abs(longest - nominal),
                    abs(latency - nominal)) <= 2000, "local IRQ timing outside service window")
        require(1271 <= left <= 1280, "stimulus did not stop at a ring boundary")
    else:
        # Gaps in a USB-TTL source can lengthen a transfer. Only bound the
        # fastest plausible stream here, allowing for independent clocks.
        require(left == 0 and cycles >= intervals*64*10*brr*94//100
                and shortest >= 64*10*brr*90//100 and longest <= CLOCK*4
                and 64*10*brr*90//100 <= latency <= CLOCK*26,
                "external source or elapsed time inconsistent")
    # The counter starts at the first half-transfer, so it spans n-64 bytes.
    return dict(mode="local" if local else "external", baud=baud, bytes=n, frames=frames,
                run=run, tx_ticks=ticks, brr=brr, irqs=irqs, peak_slots=peak, cycles=cycles,
                elapsed_s=cycles/CLOCK, timed_bytes=n-64, bytes_per_s=(n-64)*CLOCK/cycles,
                min_dt=shortest, max_dt=longest, first_irq_latency=latency, idle_seen=idle,
                uart_errors=h[29], dma_errors=h[30])


def _read(folder, pinned):
    folder = Path(folder)
    name = folder.name
    try:
        data = (folder / "config.bin").read_bytes()
        cfg = _config(name, data)
        external = cfg[1] == 2
        files = {"firmware.bin", "readback.bin", "run.log", "report.bin", "config.bin"}
        if external:
            files.add("host.json")
        require({p.name for p in folder.iterdir()} == files, "wrong session files")
        image = (folder / "firmware.bin").read_bytes()
        require(len(image) == IMAGE_SIZE, "wrong image length")
        require((folder / "readback.bin").read_bytes() == image, "SRAM readback differs")
        if pinned:
            expected_image = EXTERNAL_IMAGE if external else SOAK_IMAGE if cfg[3] == SOAK_BYTES else SHA256
            require(hashlib.sha256(image).hexdigest() == expected_image, "unexpected firmware")
        sp, *handlers = struct.unpack_from("<54I", image)
        require(sp == STACK and all(v & 1 and BASE+216 <= v < BASE+IMAGE_SIZE for v in handlers),
                "invalid reset vectors")
        report = (folder / "report.bin").read_bytes()
        row = _report(cfg, report)
        volts, timings = _log((folder / "run.log").read_bytes(), name, data, report, external)
        if external:
            row.update(_host(folder / "host.json", cfg[2], cfg[3]))
        return dict(case=name, volts=volts, **row), timings
    except (OSError, ValueError) as err:
        raise ValueError(f"{name}: {err}") from err


def check_case(folder, *, pinned=True):
    """Verify a complete session. Unpinned runs still require SRAM readback."""
    return _read(folder, pinned)[0]


def check_archive(path=DATA):
    root = Path(path)
    require(root.is_dir(), "missing stream archive")
    names = {p.name for p in root.iterdir()}
    require(names == set(CASES), f"missing or unexpected sessions: {sorted(names ^ set(CASES))}")
    rows, seen = [], set()
    for name in CASES:
        row, timings = _read(root / name, True)
        require(timings not in seen, f"{name}: duplicate transfer timings")
        seen.add(timings)
        rows.append(row)
    return rows


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("folder", type=Path, nargs="?", default=DATA)
    p.add_argument("--case", action="store_true", help="check one local or external transfer")
    args = p.parse_args()
    try:
        rows = [check_case(args.folder)] if args.case else check_archive(args.folder)
        for row in rows:
            print("PASS", " ".join(f"{k}={v}" for k, v in row.items()))
    except (ValueError, OSError) as exc:
        p.exit(1, f"FAIL {exc}\n")


if __name__ == "__main__":
    main()
