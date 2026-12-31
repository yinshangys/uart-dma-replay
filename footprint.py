"""Measure isolated Cortex-M4 receiver cores and check the archived SRAM images."""
import argparse
import csv
import json
import os
from pathlib import Path
import shlex
import struct
import subprocess
import sys

import rtos
from bench.openocd import verify_log
from engine import require

ROOT = Path(__file__).resolve().parent
DATA = ROOT/"bench"/"rtos"/"perf"
CORES = ("cursor", "fifo", "frames", "frames_fault")
ELF = struct.Struct("<16sHHIIIIIHHHHHH")
PROGRAM = struct.Struct("<8I")
SECTION = struct.Struct("<10I")
FLAGS = ("-target", "thumb-freestanding-eabihf", "-mcpu=cortex_m4+vfp4d16sp",
         "-Os", "-g0", "-std=c11", "-ffreestanding", "-fno-builtin", "-nostdlib",
         "-Wall", "-Wextra", "-Werror", "-ffunction-sections", "-fdata-sections",
         "-Wl,--gc-sections", "-Wl,-T,bench/footprint.ld", "-Ibench", "-Ifirmware")


def sections(raw):
    """Read allocated sections in these two linker layouts, checking PT_LOAD bounds."""
    require(len(raw) >= ELF.size, "truncated ELF header")
    h = ELF.unpack_from(raw)
    require(h[0][:7] == b"\x7fELF\x01\x01\x01" and h[1:4] == (2, 40, 1)
            and h[8:10] == (ELF.size, PROGRAM.size) and h[11] == SECTION.size,
            "expected an Arm ELF32 little-endian executable")
    require(h[5]+PROGRAM.size*h[10] <= len(raw) and h[6]+SECTION.size*h[12] <= len(raw)
            and 0 < h[13] < h[12], "invalid ELF header table")
    loads = []
    for i in range(h[10]):
        kind, off, addr, _, size, mem, _, _ = PROGRAM.unpack_from(raw, h[5]+PROGRAM.size*i)
        if kind == 1:
            require(size <= mem and off+size <= len(raw), "invalid PT_LOAD")
            loads.append((addr, off, size, mem))
    headers = [SECTION.unpack_from(raw, h[6]+SECTION.size*i) for i in range(h[12])]
    table = headers[h[13]]
    require(table[1] == 3 and table[4]+table[5] <= len(raw), "invalid names")
    names = raw[table[4]:table[4]+table[5]]
    result = {}
    for idx, kind, flags, addr, offset, n, *_ in headers:
        if not (flags & 2) or not n:
            continue
        end = names.find(b"\0", idx)
        require(end > idx, "invalid section name")
        name = names[idx:end].decode("ascii")
        require(name in (".text", ".vectors", ".rodata", ".bss", ".data", ".capture")
                and name not in result, "unexpected allocated section")
        zero = name in (".bss", ".capture")
        require(kind == (8 if zero else 1), "unexpected section type")
        require(all(addr+n <= a or a+b <= addr for a, b in result.values()),
                "overlapping allocated sections")
        if zero:
            valid = any(a+s <= addr and addr+n <= a+m for a, _, s, m in loads)
        else:
            valid = any(a <= addr and addr+n <= a+s and offset-o == addr-a for a, o, s, _ in loads)
        require(valid, "section outside load segment")
        result[name] = (addr, n)
    start, size = result.get(".text", (0, 0))
    require(h[4] & 1 and start <= h[4]-1 < start+size, "missing Thumb entry in .text")
    return result


def board_sizes(directory=DATA):
    rows = []
    with (directory/"sessions.csv").open(encoding="utf8", newline="") as f:
        entries = list(csv.DictReader(f))
    require(sorted(e["session"] for e in entries) == ["1000000", "115200", "460800"], "perf matrix")
    for item in sorted(entries, key=lambda x: int(x["session"])):
        name = item["session"]
        file = directory/(name+".elf")
        image, _ = rtos.load_image(file)
        capture = (directory/(name+".bin")).read_bytes()
        log = (directory/(name+".log")).read_bytes()
        require(len(image) == int(item["bytes"]) and rtos.sha(image) == item["image_and_sram_sha256"]
                and rtos.sha(capture) == item["capture_sha256"] and rtos.sha(log) == item["log_sha256"],
                "perf archive digest mismatch")
        verify_log(log, capture, len(image), probe_v=item["probe_V"], session=name)
        parts = sections(file.read_bytes())
        require(set(parts) == {".vectors", ".text", ".data", ".bss", ".capture"}
                and parts[".vectors"] == (0x20000000, 300)
                and parts[".capture"] == (0x20008000, 97928), "unexpected SRAM layout")
        pos = 0x20000000
        for key in (".vectors", ".text", ".data", ".bss"):
            addr, n = parts[key]
            require(addr == pos, "unexpected gap in perf image")
            pos += n
        bss = parts[".bss"][1]
        require(pos <= 0x20006000 and pos == 0x20000000+len(image)+bss, "SRAM size mismatch")
        rows.append(dict(baud=int(name), loaded_sram=len(image), vectors=300,
                         text_including_rodata=parts[".text"][1], data=parts[".data"][1], bss=bss,
                         capture=parts[".capture"][1], msp_reserved=8192,
                         code_region_free=0x20006000-pos, capture_region_free=96*1024-97928,
                         loaded_sha256=rtos.sha(image)))
    return rows


def compiler():
    parts = shlex.split(os.environ.get("ARM_CC", "zig cc"), posix=os.name != "nt")
    cmd = [s.strip('"') for s in parts]
    require(len(cmd) >= 2 and "zig" in Path(cmd[0]).name.lower() and cmd[1] == "cc",
            "use Zig cc, e.g. ARM_CC='zig cc'")
    return cmd


def build_components(folder):
    folder = Path(folder).resolve()
    folder.mkdir(exist_ok=True, parents=True)
    cmd = compiler()
    rows = []
    for i, name in enumerate(CORES, 1):
        elf = folder/(name+".elf")
        subprocess.run([*cmd, *FLAGS, f"-DCORE={i}", "bench/footprint.c", "bench/cursor.c",
                        "-o", str(elf)], cwd=ROOT, check=True)
        raw = elf.read_bytes()
        parts = sections(raw)
        require(set(parts) <= {".text", ".rodata", ".data", ".bss"}
                and parts[".text"][0] == 0x08000000 and ".bss" in parts, "invalid component layout")
        sizes = {key[1:]: pair[1] for key, pair in parts.items()}
        text, rodata, data, bss = (sizes.get(k, 0) for k in ("text", "rodata", "data", "bss"))
        fifo = 0 if i == 1 else 512 if i == 2 else 1024
        scratch = 1024 if i >= 3 else 0
        overhead = bss+data-128-fifo-scratch
        require(overhead > 0, "missing live buffers or state")
        rows.append(dict(core=name, text=text, rodata=rodata, data=data, bss=bss,
                         rom_payload=text+rodata+data, static_ram=bss+data,
                         ring=128, queue_storage=fifo, snapshot=scratch, state_and_alignment=overhead,
                         elf_sha256=rtos.sha(raw)))
    return rows


def main(argv=None):
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("action", choices=("check", "build"),
                     help="check reads perf images offline, build also links four receiver cores")
    cli.add_argument("--out", type=Path, default=ROOT/"build"/"footprint")
    args = cli.parse_args(argv)
    summary = {"unit": "byte", "perf": board_sizes()}
    if args.action == "build":
        summary["zig"] = subprocess.check_output([compiler()[0], "version"], text=True).strip()
        summary["components"] = build_components(args.out)
    output = json.dumps(summary, indent=2)
    args.out.mkdir(parents=True, exist_ok=True)
    (args.out/(args.action+".json")).write_text(output+"\n", encoding="utf8", newline="\n")
    print(output)
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (OSError, ValueError, KeyError, struct.error, csv.Error, subprocess.SubprocessError) as exc:
        sys.exit(f"footprint: {exc}")
