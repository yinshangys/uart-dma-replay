"""Validate F103 HAL/FreeRTOS captures and derive the paired DWT benchmark."""
import argparse
from functools import lru_cache
from hashlib import sha256
import json
from pathlib import Path
from statistics import median
import struct

from ..idle.check import _fnv, _host
from ..stream.check import CLOCK, CHIP, CPU, HEAD, CONFIG, BASE, _log, require
from .cases import ALL, HOLDS, MATRIX, PATHS, RATES, TRIALS

HERE = Path(__file__).resolve().parent
DATA = HERE/"data"
IMAGE = json.loads((HERE/"image.json").read_bytes())
HOLD = json.loads((HERE/"hold.json").read_bytes())
STACK, REPORT = 0x20004ee0, 0x20004f00
FILES = {"config.bin", "firmware.bin", "host.json", "readback.bin",
         "report.bin", "run.log", "wire.bin"}


def validate_image(raw, spec=IMAGE):
    require(216 <= len(raw) == spec["bytes"] <= 0x4ae0 and
            sha256(raw).hexdigest() == spec["sha256"], "image identity")
    vectors = struct.unpack_from("<54I", raw)
    require(vectors[0] == STACK and all(vectors[i] & 1 and
            BASE+216 <= vectors[i]-1 < BASE+len(raw) for i in (1, 11, 14, 15, 31, 53)),
            "SRAM exception vector mismatch")


@lru_cache(maxsize=8)
def _fingerprints(wire, valid):
    return _fnv(wire), _fnv(b"".join(struct.pack("<HB", seq, n) for seq, n in valid))


def analyze(name, raw):
    require(name in MATRIX and len(raw) == HEAD.size, "unexpected case or report size")
    v, cfg = MATRIX[name]
    h = HEAD.unpack(raw)
    n = len(v.wire)
    require(h[:8] == (0x50415353, 0, CPU, CHIP, 64, CLOCK, 0x38840a, 2)
            and h[8:16] == CONFIG.unpack(cfg) and h[63] == 0x48414c32, "state, target, clocks or mode")
    require(h[16:24] == (4, 1, h[12], 0x2014, 0x41, 0xaf, 0x40013804, 128), "peripheral setup")
    left, ht, tc, idle, dma_irq, uart_irq, err, services = h[24:32]
    require((left, ht, tc) == (128-n%128, (n+64)//128, n//128), "NDTR or boundary callbacks")
    require(ht+tc <= dma_irq and dma_irq <= n and idle <= uart_irq <= n+2 and not err,
            "UART or DMA IRQ counters")
    require(not (n % 64) or idle > 0, "partial tail without idle callback")
    require((n+63)//64 <= services <= n and 0 < h[33] <= min(512, n) and
            h[34] <= idle and h[32] == n and not any(h[35:39]), "admission or queue counters")
    faults = int(v.name == "damaged")
    require(h[39:46] == (n, 0, len(v.valid), faults, 0, faults, 0), "parser totals")
    wire, decoded = _fingerprints(v.wire, v.valid)
    require(h[46:51] == (decoded, 0, 0, v.valid[0][0], v.valid[-1][0]) and
            h[59] == wire and not h[60], "wire, sequence, payload or fault")
    first, done, irq, irq_max, task, task_max, ticks = h[52:59]
    cycles = (done-first) & 0xffffffff
    latency = (first-h[62]) & 0xffffffff
    require(0 < h[51] <= 384 and 0 < h[61] <= services, "no task or insufficient task stack")
    require(0 < irq_max <= irq <= irq_max*(dma_irq+uart_irq)
            and 0 < task_max <= task <= task_max*h[61] and irq+task <= cycles and 0 < latency < CLOCK*30,
            "DWT measurements")
    require(0 < ticks < 30000 and abs(latency+cycles-ticks*64000) < 3*64000 and
            (n-1)*10*h[12]*94//100 <= latency+cycles, "RTOS ticks or elapsed time")
    if v.name == "stream32k":
        require(cycles >= (n-64)*10*h[12]*94//100 and
                0 < irq+task <= cycles <= CLOCK*12, "stream timing")
    return dict(name=name, receiver=name.split("-")[0], case=v.name, baud=v.baud, run=v.run,
                nbytes=n, frames=h[41], ht=ht, tc=tc, idle=idle, services=services,
                crc=h[42], malformed=h[44], stack_words_free=h[51], peak_slots=h[33],
                dma_irq=dma_irq, uart_irq=uart_irq, irq_cycles=irq, task_cycles=task,
                max_irq_cycles=irq_max, max_task_cycles=task_max, switches=h[61],
                cycles=cycles, latency=latency, tick_count=ticks,
                measured_pct=(irq+task)*100/cycles if v.name=="stream32k" else None)


def analyze_hold(name, raw):
    v, cfg = HOLDS[name]
    require(len(raw) == HEAD.size, "wrong hold report length")
    h = HEAD.unpack(raw)
    require(h[:8] == (0x50415353, 0, CPU, CHIP, 64, CLOCK, 0x38840a, 2)
            and h[8:16] == CONFIG.unpack(cfg) and h[63] == 0x48414c33, "fault image or setup")
    require(h[16:24] == (4, 1, h[12], 0x2014, 0x41, 0xaf, 0x40013804, 128), "fault peripherals")
    snap = v.wire[128:160]+v.wire[32:128]
    require(h[52:54] == (0x60000, 96) and h[54]&31 == 16 and
            159*10*h[12]*94//100 <= h[55] < CLOCK*21 and h[56] == _fnv(snap), "release snapshot")
    checked = name.startswith("checked")
    seq = [6, 7] if checked else [4, 1, 2, 3]*2 + [4, 5, 6, 7]
    admitted = v.wire[160:] if checked else snap*2+v.wire[128:]
    order = sum(s << (4*i) for i, s in enumerate(seq))
    wire, frames = _fingerprints(admitted, tuple((i, 24) for i in seq))
    require(h[41] == len(seq) and h[46:51] == (frames, 0, 0 if checked else 8, seq[0], seq[-1])
            and (h[57] | (h[62] << 32)) == order and h[59] == wire, "hold delivery sequence")
    require(h[58] in (0x21231, 0x321231) and h[27] == (1 if h[58] == 0x21231 else 2),
            "expected HT, IDLE, TC, HT, TC and optional final IDLE")
    require(h[24:27] == (128, 2, 2) and h[28:31] == (4, h[27], 0) and h[60] == 0
            and h[31:35] == ((2, 96, 64, 1) if checked else (6, 384, 256, h[27]-1))
            and h[32] == h[39] == len(admitted) and h[40] == int(checked)
            and h[35] == (2 if checked else 0) and not any(h[36:39]) and not any(h[42:46])
            and h[61] == int(checked) and 0 < h[51] <= 384, "hold counters")
    return dict(name=name, receiver=name.split("-")[0], case="hold", baud=v.baud, run=v.run,
                nbytes=256, frames=h[41], seq=seq, admitted=h[32], gaps=h[40], idle=h[27],
                refused=h[35], seq_errors=h[48], peak_slots=h[33], measured_pct=None,
                events=hex(h[58]), overwritten=32, release_ndtr=h[53], snapshot=hex(h[56]), wait_ticks=h[55])


def check_case(folder, *, hold_data=None):
    folder = Path(folder)
    name = folder.name
    require(name in ALL and {p.name for p in folder.iterdir()} == FILES,
            f"{name}: unexpected experiment or files")
    v, cfg = ALL[name]
    image = (folder/"firmware.bin").read_bytes()
    spec = HOLD if name in HOLDS else IMAGE
    validate_image(image, spec)
    require(image == (folder/"readback.bin").read_bytes(), "SWD image readback")
    wire = (folder/"wire.bin").read_bytes()
    require(cfg == (folder/"config.bin").read_bytes() and v.wire == wire,
            "config or stimulus")
    port = _host(v, folder/"host.json")
    raw = (folder/"report.bin").read_bytes()
    record = analyze_hold(name, raw) if name in HOLDS else analyze(name, raw)
    layout = (STACK, REPORT, spec["bytes"], HEAD.size, BASE+spec["bytes"])
    volts, _ = _log((folder/"run.log").read_bytes(), name, cfg, raw, True, layout=layout,
                    stack_limit=BASE+spec["bytes"]+spec["bss"])
    if hold_data is not None and name in HOLDS:
        hold_data[name] = (raw, wire)
    return dict(record, port=port, volts=volts)


def check_archive(root=DATA, *, hold_data=None):
    root = Path(root)
    require({p.name for p in root.iterdir()} == set(ALL), "incomplete comparison matrix")
    rows = [check_case(root/name, hold_data=hold_data) for name in ALL]
    require(len({r["port"] for r in rows}) == 1 and
            len({(r["latency"], r["cycles"]) for r in rows if r["case"] != "hold"}) == len(MATRIX)
            and len({r["wait_ticks"] for r in rows if r["case"] == "hold"}) == len(HOLDS),
            "mixed host or repeated run")
    if root.resolve() == DATA.resolve():
        files = sorted((p for p in root.glob("*/*") if p.is_file()), key=lambda p: p.as_posix())
        digest = sha256(b"".join(sha256(p.read_bytes()).digest() for p in files)).hexdigest()
        require(digest == (HERE/"archive.sha256").read_text().strip(), "capture archive digest")
    return rows


def summary(rows):
    values = []
    for baud in RATES:
        for path in PATHS:
            runs = [r for r in rows if r["baud"] == baud and r["receiver"] == path
                    and r["case"] == "stream32k"]
            require(len(runs) == TRIALS, "missing repetitions")
            pct = [r["measured_pct"] for r in runs]
            values.append(dict(baud=baud, receiver=path, trials=TRIALS, median_pct=median(pct),
                min_pct=min(pct), max_pct=max(pct),
                cycles_per_byte=median((r["irq_cycles"]+r["task_cycles"])/r["nbytes"] for r in runs),
                irq_max_us=max(r["max_irq_cycles"] for r in runs)*1e6/CLOCK,
                peak_slots=max(r["peak_slots"] for r in runs),
                min_stack_words=min(r["stack_words_free"] for r in runs)))
    return values


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("root", nargs="?", type=Path, default=DATA)
    cli.add_argument("--case", action="store_true")
    cli.add_argument("--out", type=Path)
    args = cli.parse_args()
    if args.case:
        print(check_case(args.root))
        return
    rows = check_archive(args.root)
    data = dict(rows=rows, summary=summary(rows), image=IMAGE, hold_image=HOLD)
    if args.out:
        args.out.parent.mkdir(exist_ok=True, parents=True)
        args.out.write_bytes((json.dumps(data, indent=2, allow_nan=False)+"\n").encode())
    normal = [r for r in rows if r["case"] != "hold"]
    print(f"PASS: {len(normal)} ordinary runs, {sum(r['frames'] for r in normal)} valid frames, "
          f"{len(rows)-len(normal)} controlled overwrite runs")
    for r in data["summary"]:
        print(r)


if __name__ == "__main__":
    main()
