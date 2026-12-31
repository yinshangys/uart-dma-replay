"""Build, simulate or capture the 16-trial STM32F4 SRAM loopback experiment."""
import argparse
from datetime import datetime
import hashlib
import json
import os
from pathlib import Path
import shlex
import shutil
import struct
import subprocess
import sys

from bench.dump import decode, export, matches_reference, SIZE, BAUDS
from engine import BUILD, ROOT, require

HERE = ROOT / "bench"
SAMPLES = HERE / "fixtures"
HARDWARE = HERE / "kw407a"
OUT = BUILD / "board"
BASE = 0x20000000
TARGETS = {"f407": 0x413, "f446": 0x421}


def image(elf, *, ram_end=BASE+0xc000):
    """Read PT_LOAD segments, checking addresses before creating a flat RAM file."""
    require(elf[:7] == b"\x7fELF\x01\x01\x01" and len(elf) >= 52, "not ELF32 little endian")
    machine, = struct.unpack_from("<H", elf, 18)
    start, ph = struct.unpack_from("<II", elf, 24)
    stride, count = struct.unpack_from("<HH", elf, 42)
    require(machine == 40 and stride == 32 and ph+stride*count <= len(elf), "invalid Arm ELF")
    buf, regions = bytearray(), []
    for index in range(count):
        kind, off, addr, phys, size, mem, flags, align = struct.unpack_from("<8I", elf, ph+index*stride)
        if kind != 1:
            continue
        require(phys == addr and BASE <= addr <= addr+mem <= ram_end <= BASE+0x20000 and size <= mem,
                "non-SRAM load segment")
        if not size:
            continue
        require(addr+size <= BASE+0x6000 and off+size <= len(elf), "invalid firmware segment")
        lo, hi = addr - BASE, addr - BASE + size
        require(all(hi <= x or lo >= y for x, y in regions), "overlapping load segments")
        regions.append((lo, hi))
        buf.extend(bytes(max(0, hi-len(buf))))
        buf[lo:hi] = elf[off:off+size]
    require(len(buf) >= 300, "missing vectors")
    vectors = struct.unpack_from("<75I", buf)
    require(vectors[0] == BASE+0x8000 and vectors[1] == start, "wrong stack or entry point")
    for i in (1, 3, 53, 74):
        require(vectors[i] & 1 and BASE+300 <= vectors[i]-1 < BASE+len(buf), "bad Thumb vector")
    return bytes(buf), start & ~1


def arm_compiler():
    compiler = os.getenv("ARM_CC")
    if compiler:
        cmd = [s.strip('"') for s in shlex.split(compiler, posix=os.name != "nt")]
    elif shutil.which("arm-none-eabi-gcc"):
        cmd = ["arm-none-eabi-gcc"]
    else:
        cmd = ["zig", "cc"]
    if "zig" in Path(cmd[0]).name.lower():
        flags = ["-target", "thumb-freestanding-eabi", "-mcpu=cortex_m4", "-Oz"]
    else:
        flags = ["-mthumb", "-mcpu=cortex-m4", "-mfloat-abi=soft", "-Os", "-Wl,--build-id=none"]
    return cmd + flags


def build(baud=None):
    OUT.mkdir(parents=True, exist_ok=True)
    cmd = arm_compiler()
    flags = []
    if baud:
        flags.append(f"-DUDR_BAUD={baud}")
    elf = OUT / (f"pb6-{baud}.elf" if baud else "f4.elf")
    subprocess.run(cmd + flags + ["-std=c11", "-g0", "-Wall", "-Wextra", "-Werror",
        "-ffreestanding", "-fno-builtin", "-nostdlib", "-Wl,-T,bench/f4.ld", "bench/f4.c",
        "bench/cursor.c", "-o", str(elf)], cwd=ROOT, check=True)
    binary, pc = image(elf.read_bytes())
    elf.with_suffix(".bin").write_bytes(binary)
    print(f"{elf} | RAM image {len(binary)} B | start {pc:#x} | SHA-256 {hashlib.sha256(binary).hexdigest()}")


def analyze(path, dest, target=None, baud=None):
    require(path.stat().st_size == SIZE, "capture has the wrong size")
    report = decode(path.read_bytes())
    if target:
        require(not report["simulated"] and int(report["chip"], 16) & 0xfff == TARGETS[target],
                "unexpected device ID or simulated capture")
        require(report["baud"] == baud, "wrong firmware mode or baud")
    export(report, dest)
    print(report["origin"], "|", len(report["events"]), "events |", len(report["traces"]), "traces")
    print("TX   service      Size RX  NDTR RX")
    for r in report["trials"]:
        print(f"{r['tx']:2d}   {r['trial'][3:]:10}   {r['size_rx']:3d}      {r['ndtr_rx']:3d}")
    print(report["totals"])
    if not report["timing"]:
        print("DWT timing unavailable. No performance results.")
    same = matches_reference(report)
    print("Expected output reproduced." if same else "Output differs from reference.", dest)
    return 0 if same else 1


def ocd_commands(target, pc, size=None, release=False):
    # The SWD adapter is configured before this sequence. Disable OpenOCD's SRAM
    # scratch area *before* loading the target script to avoid overwriting vectors.
    readback = [f"dump_image firmware-readback.bin 0x20000000 {size}"] if size else []
    return [
        "gdb port disabled", "telnet port disabled", "tcl port disabled",
        "adapter speed 1000", "init",
        "set dev [lindex [read_memory 0xe0042000 32 1] 0]",
        "if {($dev & 0xfff) != " + hex(TARGETS[target]) + '} {error "Unexpected MCU ID"}',
        "reset halt", "load_image f4.bin 0x20000000 bin", "verify_image f4.bin 0x20000000 bin",
        *readback, "mww 0x20008000 0", "reg xpsr 0x01000000", f"resume {pc:#x}",
        "sleep 1500", "halt", f"dump_image capture.bin 0x20008000 {SIZE}",
        ("reset run" if release else "reset halt"), "shutdown"
    ]


def capture(args):
    baud = args.baud
    require(not baud or args.target == "f407", "single-wire mode tested on KW407A / F407 only")
    default = HARDWARE / f"pb6-{baud}.elf" if baud else SAMPLES / "f4.elf"
    binary, pc = image((args.elf or default).read_bytes())
    commands = ocd_commands(args.target, pc, len(binary), bool(baud))
    cmd = [args.openocd, "-f", "interface/stlink.cfg", "-c", "transport select swd",
           "-c", "set WORKAREASIZE 0", "-f", "target/stm32f4x.cfg"]
    if args.preview:
        print("Preview only. No device access.")
        print(subprocess.list2cmdline(cmd))
        print("\n".join(commands))
        return 0
    for command in commands:
        cmd.extend(("-c", command))
    folder = OUT / (args.target + "-" + datetime.now().strftime("%Y%m%d-%H%M%S-%f"))
    folder.mkdir(parents=True)
    (folder / "f4.bin").write_bytes(binary)
    (folder / "run.json").write_text(json.dumps(dict(target=args.target,
        binary_sha256=hashlib.sha256(binary).hexdigest(), baud=baud, commands=cmd[1:]), indent=2), encoding="utf8")
    print("Resetting the board and running from SRAM. Results:", folder, flush=True)
    with (folder / "openocd.log").open("wb") as log:
        status = subprocess.run(cmd, cwd=folder, stdout=log, stderr=subprocess.STDOUT, timeout=30)
    require(status.returncode == 0, f"OpenOCD failed, inspect {folder / 'openocd.log'}")
    require((folder/"firmware-readback.bin").read_bytes() == binary, "SRAM firmware readback differs")
    if not baud:
        print("Target halted. Power off, remove the wire, then power on to boot normally.")
    return analyze(folder / "capture.bin", folder, args.target, baud)


def origins(root=HARDWARE):
    """Cross-check observed handoffs on KW407A, counting identical captures once."""
    from bench.kw407a.audit import audit
    from cursor_report import explain

    seen = {}
    stats = {key: dict(paths=0, reread_paths=0, unwritten_paths=0, reread_bytes=0,
                       unwritten_bytes=0, undelivered_bytes=0) for key in ("size", "ndtr")}
    for baud in BAUDS:
        for repeat in range(1, 4):
            path = root/f"{baud}-r{repeat}.bin"
            raw = path.read_bytes()
            observed, _, _ = audit(raw, path.name)
            require(observed == baud, "KW407A baud mismatch")
            digest = hashlib.sha256(raw).hexdigest()
            if digest in seen:
                seen[digest].append(path.name)
                continue
            seen[digest] = [path.name]
            for label, trace in decode(raw)["traces"].items():
                result = explain(trace)
                require(result["divergence_event"] is None, f"{path.name} {label}: cursor drift")
                row = stats[trace["adapter"]]
                row["paths"] += 1
                row["reread_paths"] += int(result["repeated"] > 0)
                row["unwritten_paths"] += int(result["unwritten"] > 0)
                row["reread_bytes"] += result["repeated"]
                row["unwritten_bytes"] += result["unwritten"]
                row["undelivered_bytes"] += result["missing"]
    return dict(distinct_captures=len(seen), files=sum(map(len, seen.values())),
                groups=list(seen.values()), paths=stats)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="action", required=True)
    build_cmd = sub.add_parser("build", help="cross-compile from source into build/board")
    sub.add_parser("origins", help="audit byte origins across distinct KW407A captures offline")
    data_cmd = sub.add_parser("results", help="decode a saved single-wire hardware run offline")
    data_cmd.add_argument("--baud", type=int, choices=BAUDS, default=19200)
    data_cmd.add_argument("--repeat", type=int, choices=(1, 2, 3), default=1)
    sub.add_parser("check", help="check the stored ARM model capture and the cable-off case")
    test = sub.add_parser("simulate", help="execute the ARM image in the scripted peripheral model")
    inspect = sub.add_parser("analyze", help="read a saved SRAM capture")
    inspect.add_argument("file", type=Path)
    inspect.add_argument("--out", type=Path)
    live = sub.add_parser("capture", help="reset and run one connected ST-Link target in SRAM")
    live.add_argument("--target", choices=TARGETS, required=True)
    live.add_argument("--openocd", default="openocd")
    live.add_argument("--preview", action="store_true", help="only print planned commands")
    for p in (build_cmd, live):
        p.add_argument("--baud", type=int, choices=BAUDS,
                       help="PB6 single-wire mode on KW407A, omit for PB6 to PB7 jumper mode")
    for p in (test, live):
        p.add_argument("--elf", type=Path, default=SAMPLES/"f4.elf" if p is test else None,
                       help="trusted Arm firmware, defaults to the bundled build")
    args = parser.parse_args()
    if args.action == "origins":
        print(json.dumps(origins(), indent=2))
        return 0
    if args.action == "build":
        build(args.baud)
        return 0
    if args.action == "capture":
        return capture(args)
    if args.action == "results":
        key = f"{args.baud}-r{args.repeat}"
        return analyze(HARDWARE/(key + ".bin"), OUT/key, "f407", args.baud)
    if args.action == "analyze":
        return analyze(args.file, args.out or args.file.with_suffix(".results"))
    folder = SAMPLES
    if args.action == "simulate":
        image(args.elf.read_bytes())
        folder = OUT / "simulation"
        folder.mkdir(parents=True, exist_ok=True)
        subprocess.run([sys.executable, str(HERE/"model.py"), str(args.elf),
                        "--output", str(folder/"model.bin"),
                        "--disconnected", str(folder/"disconnected.bin")], check=True)
    try:
        decode((folder/"disconnected.bin").read_bytes())
    except ValueError as exc:
        require("firmware error 4 after 0 trials" in str(exc), str(exc))
        print("Cable-off control:", exc)
    else:
        raise ValueError("cable-off control unexpectedly passed")
    require(decode((folder/"model.bin").read_bytes())["simulated"], "missing simulation marker")
    return analyze(folder/"model.bin", OUT/args.action)


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (ValueError, OSError, subprocess.SubprocessError, struct.error) as exc:
        print("Error:", exc, file=sys.stderr)
        sys.exit(2)
