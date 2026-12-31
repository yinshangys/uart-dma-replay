"""Inspect KW407A continuous dual-DMA runs. Only capture without --preview touches a board."""
import argparse
import csv
from datetime import datetime
import hashlib
from pathlib import Path
import struct
import subprocess
import sys

import board
from bench.stream import BAUDS, SIZE, budget, decode, save
from engine import require

DATA = board.HERE / "stream_data"
OUT = board.BUILD / "stream"


def sha(data):
    return hashlib.sha256(data).hexdigest()


def image(path):
    # F407 has 128 KiB of contiguous DMA-accessible SRAM at this base.
    return board.image(path.read_bytes(), ram_end=board.BASE+0x20000)


def build(baud):
    OUT.mkdir(parents=True, exist_ok=True)
    elf = OUT/f"pb6-{baud}.elf"
    cmd = board.arm_compiler() + [f"-DSTREAM_BAUD={baud}", "-std=c11", "-g0", "-Wall",
          "-Wextra", "-Werror", "-ffreestanding", "-fno-builtin", "-nostdlib",
          "-Wl,-T,bench/stream.ld", "bench/stream.c", "bench/cursor.c", "-o", str(elf)]
    subprocess.run(cmd, cwd=board.ROOT, check=True)
    payload, entry = image(elf)
    elf.with_suffix(".bin").write_bytes(payload)
    print(elf, "entry", hex(entry), "payload SHA-256", sha(payload))


def archived():
    with (DATA/"sessions.csv").open(encoding="utf8", newline="") as f:
        manifest = list(csv.DictReader(f))
    expected = {f"{rate}-r{i}" for rate in BAUDS for i in (1, 2, 3)}
    index = {r["session"]: r for r in manifest}
    require(len(manifest) == len(expected) and set(index) == expected, "bad session list")
    require({p.stem for p in DATA.glob("*.bin")} == expected, "unexpected capture set")
    require({p.stem for p in (DATA/"logs").glob("*.log")} == expected, "unexpected log set")
    all_rows, controls, log = [], [], []
    for baud in BAUDS:
        firmware, _ = image(DATA/f"pb6-{baud}.elf")
        for i in (1, 2, 3):
            key = f"{baud}-r{i}"
            record = index[key]
            raw = (DATA/(key+".bin")).read_bytes()
            transcript = (DATA/"logs"/(key+".log")).read_bytes()
            require(sha(raw) == record["capture_sha256"] and sha(transcript) == record["log_sha256"]
                    and len(firmware) == int(record["image_bytes"]) and
                    sha(firmware) == record["image_and_readback_sha256"], "digest mismatch: "+key)
            rows, control, events = decode(raw, i, baud)
            require(control["brr"] == int(record["BRR"]), "BRR mismatch: "+key)
            all_rows.extend(rows)
            controls.append(control)
            log.extend(events)
    return all_rows, controls, log


def plan(executable, baud, payload, entry):
    cmd = [executable, "-f", "interface/stlink.cfg", "-c", "transport select swd",
           "-c", "set WORKAREASIZE 0", "-f", "target/stm32f4x.cfg"]
    steps = ["gdb port disabled", "telnet port disabled", "tcl port disabled",
             "adapter speed 1000", "init",
             "set dev [lindex [read_memory 0xe0042000 32 1] 0]",
             'if {($dev & 0xfff) != 0x413} {error "Unexpected MCU ID"}',
             "mdw 0xe0042000 1", "mdw 0xe000ed00 1", "mdh 0x1fff7a22 1",
             "reset halt", "load_image firmware.bin 0x20000000 bin",
             "verify_image firmware.bin 0x20000000 bin",
             f"dump_image readback.bin 0x20000000 {len(payload)}",
             "mww 0x20008000 0", "reg xpsr 0x01000000", f"resume {entry:#x}",
             f"sleep {245000000//baud+650}", "halt", "mdw 0x20008000 16",
             f"dump_image capture.bin 0x20008000 {SIZE}", "reset run", "sleep 50",
             "echo [stm32f4x.cpu curstate]", "shutdown"]
    return cmd, steps


def analyze(path, dest, baud=None):
    require(path.stat().st_size == SIZE, "invalid capture length")
    rows, long_run, events = decode(path.read_bytes(), baud=baud)
    return save(rows, [long_run], events, dest)


def capture(args):
    firmware, entry = image(args.elf or DATA/f"pb6-{args.baud}.elf")
    cmd, steps = plan(args.openocd, args.baud, firmware, entry)
    if args.preview:
        print("Preview only. No board access.")
        print(subprocess.list2cmdline(cmd))
        print("\n".join(steps))
        return 0
    folder = OUT / datetime.now().strftime("kw407a-%Y%m%d-%H%M%S-%f")
    folder.mkdir(parents=True)
    print("Resetting KW407A for a PB6 SRAM test. Output:", folder, flush=True)
    (folder/"firmware.bin").write_bytes(firmware)
    for step in steps:
        cmd.extend(("-c", step))
    with (folder/"openocd.log").open("wb") as f:
        proc = subprocess.run(cmd, cwd=folder, stdout=f, stderr=subprocess.STDOUT, timeout=30)
    require(proc.returncode == 0, "OpenOCD failed, see openocd.log and reset the board if halted")
    require((folder/"readback.bin").read_bytes() == firmware, "SRAM readback differs")
    require(b"running" in (folder/"openocd.log").read_bytes().splitlines(), "restart not confirmed")
    return analyze(folder/"capture.bin", folder, args.baud)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    sub = p.add_subparsers(dest="action", required=True)
    sub.add_parser("check", help="verify all bundled hardware runs and export HTML + CSV")
    analyze_cmd = sub.add_parser("analyze", help="decode one saved capture")
    analyze_cmd.add_argument("file", type=Path)
    analyze_cmd.add_argument("--out", type=Path)
    estimate = sub.add_parser("budget", help="even HT/TC ring sizing for 8N1")
    estimate.add_argument("--baud", type=int, required=True, help="use worst-case wire rate")
    estimate.add_argument("--ring", type=int, required=True)
    estimate.add_argument("--latency-us", type=int, required=True, help="include service and copy time")
    compile_cmd = sub.add_parser("build", help="build one PB6 SRAM image")
    live = sub.add_parser("capture", help="reset F407, run from SRAM, then reset and boot normally")
    for parser in (live, compile_cmd):
        parser.add_argument("--baud", choices=BAUDS, type=int, required=True)
    live.add_argument("--target", required=True, choices=["f407"])
    live.add_argument("--preview", action="store_true")
    live.add_argument("--openocd", default="openocd")
    live.add_argument("--elf", type=Path, help="trusted matching PB6 image")
    args = p.parse_args()
    if args.action == "check":
        return save(*archived(), OUT/"check")
    if args.action == "budget":
        b = budget(args.baud, args.latency_us, args.ring)
        print(f"8N1 half-ring time {b['half_us']:.3f} us. Need strictly less.")
        print(f"Minimum even ring {b['minimum_even']} B, before margin. "
              f"Requested {args.ring} B: {'fits' if b['fits'] else 'too small'}.")
        return 0 if b["fits"] else 1
    if args.action == "analyze":
        return analyze(args.file, args.out or args.file.with_suffix(".results"))
    if args.action == "build":
        build(args.baud)
        return 0
    return capture(args)


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (OSError, ValueError, KeyError, TypeError, csv.Error, struct.error, subprocess.SubprocessError) as exc:
        print("Error:", exc, file=sys.stderr)
        sys.exit(2)
