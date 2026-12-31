"""Offline PA10 falling-edge timing. These samples are not UART deliveries."""
import argparse
import hashlib
from pathlib import Path
import struct
from ..stream.check import (CLOCK, CONFIG, _log, _host, _wire, require)

TIMING_IMAGE = "bed71f8f37873aa93e5e0a6a13695dde656cac4e4661b6936631727df68eda4b"
EDGES = Path(__file__).resolve().parent / "edges"
RATES = (115200, 250000, 500000, 1000000)
CAPTURES = 144
CASES = tuple(f"edges-{baud}-4096-0-r{run}" for baud in RATES for run in (1, 2, 3))


def _positions():
    """8N1 falling-edge locations ignoring gaps. Every start is a falling edge."""
    edges = []
    for byte in b"".join(_wire(i) for i in range(5)):
        edges.append(0)
        for bit in range(1, 8):
            if ((byte >> (bit-1)) & 3) == 1:
                edges.append(bit+1)
    return edges[:CAPTURES]


def analyze(times, baud, span):
    require(len(times) == CAPTURES, "incomplete edge window")
    deltas = [(b-a) & 65535 for a, b in zip(times, times[1:])]
    # DWT is sampled just after the first and final CCR3 reads. Reject any
    # extra full timer wraps lost inside an individual 16-bit difference.
    require(abs(sum(deltas)-span) < 128, "timer wrap or DWT inconsistency")
    pos = _positions()
    # Within-byte intervals cannot contain idle time between UART characters.
    inside = [(d, b-a) for a, b, d in zip(pos, pos[1:], deltas) if b]
    ticks = sum(dt for dt, bits in inside) / sum(bits for dt, bits in inside)
    require(abs(ticks*baud/CLOCK-1) < .05, "unexpected bit period")
    starts = [i for i, x in enumerate(pos) if x == 0]
    for a, b, d in zip(pos, pos[1:], deltas):
        err = d - ((b or 10) - a)*ticks
        require(abs(err) < .12*ticks if b else err > -.15*ticks,
                "falling edges inconsistent with 8N1 prefix")
    periods = [sum(deltas[a:b]) for a, b in zip(starts, starts[1:])]
    step = sum(periods)/len(periods)
    return dict(captures=CAPTURES, byte_count=len(periods), ticks_per_bit=ticks,
                near_eleven=sum(abs(period/ticks - 11) <= .1 for period in periods),
                ticks_per_byte=step, gap_bits=step/ticks-10,
                min_byte_ticks=min(periods), max_byte_ticks=max(periods))


def check_timing(folder):
    folder = Path(folder)
    expected = {"firmware.bin", "readback.bin", "config.bin", "host.json", "report.bin", "run.log"}
    require({p.name for p in folder.iterdir()} == expected, "unexpected edge archive files")
    image = (folder/"firmware.bin").read_bytes()
    require(hashlib.sha256(image).hexdigest() == TIMING_IMAGE and
            (folder/"readback.bin").read_bytes() == image, "wrong TIM1 image or readback")
    blob = (folder/"config.bin").read_bytes()
    require(len(blob) == CONFIG.size, "edge config length")
    cfg = CONFIG.unpack(blob)
    magic, mode, baud, size, div, reserved, run, crc = cfg
    require(magic == 0x1831f103 and mode == 3 and baud in RATES and size == 4096 and
            div == (CLOCK+baud//2)//baud and reserved == 0 and 1 <= run <= 9 and
            crc == magic ^ mode ^ baud ^ size ^ div ^ run and
            folder.name == f"edges-{baud}-4096-0-r{run}", "invalid edge config")
    report = (folder/"report.bin").read_bytes()
    require(len(report) == 384, "bad TIM1 report length")
    words = struct.unpack_from("<24I", report)
    require(words[:4] == (0x50415353, 0, 0x411fc231, 0x20036410) and words[4:12] == cfg,
            "TIM1 acquisition failed or config differs")
    require(words[12:21] == (0x0038840a, 4, 1, 1, 0x300, 0, 65535, CAPTURES, 0)
            and words[23] == 2, "TIM1 configuration or overcapture")
    _log((folder/"run.log").read_bytes(), folder.name, blob, report, True)
    _host(folder/"host.json", baud, size)
    stamps = struct.unpack_from("<144H", report, 96)
    return dict(case=folder.name, baud=baud, run=run,
                **analyze(stamps, baud, (words[22]-words[21]) & 0xffffffff))


def check_archive(path=EDGES):
    root = Path(path)
    require({p.name for p in root.iterdir()} == set(CASES), "unexpected timing cases")
    rows = [check_timing(root/name) for name in CASES]
    stamps = {(root/name/"report.bin").read_bytes()[84:] for name in CASES}
    require(len(stamps) == len(rows), "repeated capture timestamps")
    return rows


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("folder", type=Path, nargs="?", default=EDGES)
    p.add_argument("--case", action="store_true")
    args = p.parse_args()
    for row in ([check_timing(args.folder)] if args.case else check_archive(args.folder)):
        print("PASS", row)
