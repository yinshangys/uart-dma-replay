"""Compare app-visible UART bytes across two STM32L4 callback revisions."""
import argparse
import ctypes as ct
import hashlib
import json
import os
from pathlib import Path
import shlex
import subprocess
import sys
from urllib.request import urlopen

ROOT = Path(__file__).resolve().parent
BUILD = ROOT / "build"
FIXTURE = ROOT / "l4-events.json"
PINS = {
    "before": ("493a7ed8bbb7d85b03475030fee61263aab2f0b8",
               "d178292e6c78c7b0e22c6c763e94ea5a7de52acd3cbc0e3581e3393cdf8c2b3e"),
    "after": ("f8e66b7f8db10809f91a4360c154b6304fab06ba",
              "770ae8bc3b5ae2ee6d0057774ed781bb85c0ffee74d849288e9a43fc2f1ffe0b"),
}
HT, TC, IDLE = 1, 2, 3
NAMES = {HT: "HT", TC: "TC", IDLE: "IDLE"}
N = 128
LENGTHS = [63, 64, 65, 127, 128, 129, 191, 192, 193, 256, 384]
U8, U16 = ct.c_uint8, ct.c_uint16


def compile_lib(src, name, inc=ROOT):
    suffix = ".dll" if os.name == "nt" else (".dylib" if sys.platform == "darwin" else ".so")
    target = BUILD / (name + suffix)
    cc = shlex.split(os.environ.get("CC", "cc"), posix=os.name != "nt")
    cc = [s.strip('"') for s in cc]
    flags = ["-shared"] if os.name == "nt" else ["-shared", "-fPIC"]
    subprocess.run(cc + flags + ["-std=c11", "-O2", "-Wall", "-Wextra", "-Werror",
                    "-I", str(ROOT), "-I", str(inc), str(src), "-o", str(target)],
                   cwd=BUILD, check=True)
    return ct.CDLL(str(target))


def source(label):
    revision, digest = PINS[label]
    path = BUILD / label / "stm32l4xx_hal_uart.c"
    path.parent.mkdir(exist_ok=True)
    if path.exists():
        data = path.read_bytes()
    else:
        url = ("https://raw.githubusercontent.com/STMicroelectronics/"
               f"stm32l4xx-hal-driver/{revision}/Src/stm32l4xx_hal_uart.c")
        with urlopen(url, timeout=30) as resp:
            data = resp.read()
    if hashlib.sha256(data).hexdigest() != digest:
        raise ValueError(f"Unexpected upstream content for {revision}, refusing to compile")
    if not path.exists():
        path.write_bytes(data)
    return data.decode("utf-8").replace("\r\n", "\n")


def upstream(label):
    # These anchors are valid only for the two byte-pinned source files.
    src = source(label)
    parts = []
    for func in ("UART_DMAReceiveCplt", "UART_DMARxHalfCplt"):
        start = src.index(f"static void {func}(DMA_HandleTypeDef *hdma)\n{{")
        parts.append(src[start:src.index("\n}", start) + 2])
    start = src.index("    if (HAL_IS_BIT_SET(huart->Instance->CR3, USART_CR3_DMAR))",
                      src.index("/* Check if DMA mode is enabled in UART */",
                                src.index("void HAL_UART_IRQHandler(UART_HandleTypeDef *huart)\n{")))
    end = src.index("\n    else\n    {\n      /* DMA mode not enabled */", start)
    parts.append("static void idle_dma(UART_HandleTypeDef *huart)\n{\n" + src[start:end] + "\n}")
    folder = BUILD / label
    (folder / "branches.inc").write_text("\n\n".join(parts), encoding="utf-8")
    lib = compile_lib(ROOT / "hal_probe.c", "probe_" + label, folder)
    lib.hal_reset.argtypes, lib.hal_reset.restype = [U16], None
    lib.hal_event.argtypes, lib.hal_event.restype = [U8, U16], ct.c_int
    return lib


def capture(lib, length, late=False, gaps=()):
    """HT at half transfer, TC on reload, IDLE after each indicated burst."""
    lib.hal_reset(N)
    steps = []
    stops = set(gaps) | {length}
    for at in range(N // 2, length + 1, N // 2):
        kind = HT if at % N else TC
        byte = at + int(kind == TC and late and at not in stops)
        steps.append((byte, kind))
    steps.extend((at, IDLE) for at in stops)
    result = []
    for byte, kind in sorted(steps):  # HT/TC precede IDLE on a tie.
        pos = lib.hal_event(kind, N - (byte % N))
        if not 0 <= pos <= N:
            raise ValueError(f"Missing or invalid HAL cursor {pos}")
        result.append([byte, kind, pos])
    return result


def replay(app, length, events):
    # Independent ground truth is the transmitted byte stream, not the callbacks.
    # Distinguish bytes that share a ring index on successive laps.
    tx = bytes((i * 73 + 19 + 51 * (i // 256)) & 255 for i in range(length))
    ring, out = (U8 * N)(), (U8 * N)()
    got = bytearray()
    written = 0
    app.rx_reset(N)
    for end, kind, pos in events:
        if not (written <= end <= length and 0 <= pos <= N and kind in NAMES):
            raise ValueError("Invalid event")
        for i in range(written, end):
            ring[i % N] = tx[i]
        written = end
        count = app.rx_event(kind, pos, ring, out)
        if count > N:
            raise ValueError("Adapter exceeded output capacity")
        got.extend(out[:count])
    if written != length:
        raise ValueError("Truncated event log")
    mismatch = next((i for i, (a, b) in enumerate(zip(tx, got)) if a != b), None)
    if mismatch is None and len(got) != length:
        mismatch = min(len(got), length)
    return len(got), mismatch


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--upstream", action="store_true", help="recompile pinned ST callback paths and sweep 1..384")
    parser.add_argument("--adapter", type=Path, help="trusted C source implementing rx.h")
    parser.add_argument("--bursts", help="additional comma-separated burst lengths for --upstream")
    args = parser.parse_args()
    if args.bursts is not None:
        try:
            bursts = [int(item) for item in args.bursts.split(",")]
        except ValueError:
            parser.error("expected comma-separated positive byte counts")
        if not args.upstream or min(bursts) < 1 or sum(bursts) > 65535:
            parser.error("--bursts requires --upstream, positive lengths and at most 65535 bytes")
    BUILD.mkdir(exist_ok=True)
    app = compile_lib(args.adapter.resolve() if args.adapter else ROOT / "receiver.c", "adapter")
    app.rx_reset.argtypes, app.rx_reset.restype = [U16], None
    app.rx_event.argtypes = [U8, U16, ct.POINTER(U8), ct.POINTER(U8)]
    app.rx_event.restype = U16
    ok = True
    if args.upstream:
        libs = {label: upstream(label) for label in PINS}
        traces = {k: {str(n): capture(lib, n) for n in LENGTHS} for k, lib in libs.items()}
        dest = BUILD / "observed.json"
        dest.write_text(json.dumps(traces, separators=(",", ":")) + "\n", encoding="utf-8")
        if not FIXTURE.is_file() or json.loads(FIXTURE.read_text(encoding="utf-8")) != traces:
            print("Captured events differ from fixture. Inspect build/observed.json.")
            ok = False
        print("ST C callbacks on host | synthetic DMA counters | ring=128")
        for late in (False, True):
            for label, lib in libs.items():
                failed = [n for n in range(1, 385)
                          if replay(app, n, capture(lib, n, late))[1] is not None]
                first = failed[0] if failed else "-"
                print(f"TC+{int(late)}* {label:6s} | failing bursts {len(failed):3d}/384 | first length {first}")
                if label == "after" and failed:
                    ok = False
                if not args.adapter and label == "before":
                    expected = [] if late else list(range(192, 385))
                    ok &= failed == expected
        print("* +1 delays TC by one byte only if another byte follows in this burst.")
        # The public report documents cursor values, not payload or precise IRQ timing.
        for label, lib in libs.items():
            events = capture(lib, 140, gaps=range(20, 140, 20))
            positions = [p for _, _, p in events]
            print(f"7 x 20 B, {label:6s} | positions {positions}")
            ok &= positions == [20, 40, 60, 64, 80, 100, 120, 120 if label == "before" else 128, 12]
            if label == "after":
                ok &= replay(app, 140, events)[1] is None
        if args.bursts is not None:
            from itertools import accumulate
            stops = list(accumulate(bursts))
            for label, lib in libs.items():
                events = capture(lib, stops[-1], gaps=stops)
                count, diff = replay(app, stops[-1], events)
                print(f"custom {label:6s} | sent {stops[-1]} delivered {count} first diff {diff}")
                (BUILD / f"custom-{label}.json").write_text(json.dumps(events), encoding="utf-8")
                if label == "after":
                    ok &= diff is None
    else:
        traces = json.loads(FIXTURE.read_text(encoding="utf-8"))
        print("Offline replay | saved host callback events | ring=128")
    for label in PINS:
        if set(traces[label]) != {str(n) for n in LENGTHS}:
            raise ValueError("Incomplete fixture coverage")
    print("sent   before   after   first diff (0-based, before/after)")
    for n in LENGTHS:
        a, b = [replay(app, n, traces[k][str(n)]) for k in PINS]
        print(f"{n:4d}   {a[0]:6d}   {b[0]:5d}   {a[1] if a[1] is not None else '-'}/{b[1] if b[1] is not None else '-'}")
        ok &= b[1] is None
        if not args.adapter:
            old_counts = {192: 64, 193: 65, 256: 128, 384: 128}
            ok &= a == (old_counts.get(n, n), 64 if n >= 192 else None)
    for label in PINS:
        row = " ".join(f"{NAMES[t]}({p})" for _, t, p in traces[label]["192"])
        print(f"{label:6s} 192: {row}")
    print("PASS: fixed-path bytes match and required checks passed." if ok else "FAIL: inspect differing bytes or event fixtures.")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
