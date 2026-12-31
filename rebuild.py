"""Offline ARM rebuild gate. Compare SRAM bytes, not host-specific ELF metadata."""
import csv
import hashlib
import subprocess
import sys

import board
import lab
import rtos
import stress
from engine import require


def payload(path):
    return board.image(path.read_bytes(), ram_end=board.BASE + 0x20000)[0]


def match(archive, fresh, expected):
    rebuilt = payload(fresh)
    require(payload(archive) == rebuilt, f"{archive.name}: rebuilt SRAM payload differs")
    require(hashlib.sha256(rebuilt).hexdigest() == expected,
            f"{archive.name}: readback digest differs")
    return len(rebuilt)


def group(kind, directory, capacity=None):
    with (directory / "sessions.csv").open(encoding="utf-8", newline="") as stream:
        records = list(csv.DictReader(stream))
    images = {}
    for row in records:
        name = row["session"]
        baud = int(name.split("-")[0])
        loops = 512 if name.endswith("-soak") else 1
        key = baud, loops
        if key not in images:
            if kind == "rtos":
                folder = rtos.OUT / f"rebuild-{baud}-{loops}-{capacity}"
                fresh = rtos.build(baud, loops, folder, capacity)
                archive = directory / f"rtos-{baud}-{loops}.elf"
            else:
                module = board if kind == "board" else stress
                module.build(baud)
                archive = directory / f"pb6-{baud}.elf"
                fresh = module.OUT / archive.name
            images[key] = archive, fresh
        match(*images[key], row["image_and_sram_sha256" if kind == "rtos" else "image_and_readback_sha256"])
    return len(images), len(records)


def recovery_group():
    folder = rtos.DATA.parent / "recovery"
    with (folder / "sessions.csv").open(encoding="utf8", newline="") as stream:
        records = list(csv.DictReader(stream))
    names = {"115200", "230400", "460800", "500000", "921600", "1000000"}
    require(len(records) == len(names) and {r["session"] for r in records} == names,
            "recovery session matrix differs")
    for suffix in (".elf", ".bin", ".log"):
        require({p.stem for p in folder.glob("*" + suffix)} == names,
                f"recovery {suffix} matrix differs")
    for record in records:
        name = record["session"]
        for suffix, key in ((".bin", "capture_sha256"), (".log", "log_sha256")):
            path = folder / (name + suffix)
            require(hashlib.sha256(path.read_bytes()).hexdigest() == record[key],
                    f"{path.name}: recovery evidence digest differs")
        elf = rtos.build(int(name), 1, rtos.OUT / ("rebuild-recovery-" + name), recovery=True)
        size = match(folder / (name + ".elf"), elf, record["image_and_sram_sha256"])
        require(size == int(record["bytes"]), f"{name}: recovery image size differs")
    return len(records)


def main():
    results = [group("rtos", rtos.DATA, 512),
               group("rtos", rtos.DATA.parent / "capacity", 1024),
               group("stream", stress.DATA), group("board", board.HARDWARE)]
    require(results == [(4, 10), (3, 9), (6, 18), (5, 15)], "unexpected capture matrix")
    folder = rtos.DATA.parent / "gate"
    with (folder / "sessions.csv").open(encoding="utf8", newline="") as f:
        records = list(csv.DictReader(f))
    keys = {f"{rate}-p{phase}" for rate in rtos.RATES for phase in range(3)}
    require(len(records) == 9 and {r["session"] for r in records} == keys, "IRQ matrix differs")
    for record in records:
        name = record["session"]
        rate, phase = map(int, name.split("-p"))
        elf = rtos.build(rate, 1, rtos.OUT / ("rebuild-" + name), gate_phase=phase)
        match(folder / (name + ".elf"), elf, record["image_and_sram_sha256"])
    folder = rtos.DATA.parent / "monitor"
    with (folder / "sessions.csv").open(encoding="utf8", newline="") as f:
        records = list(csv.DictReader(f))
    require(len(records) == 3 and {r["session"] for r in records} ==
            {"230400-p1", "500000-p1", "921600-p1"}, "monitor matrix differs")
    for record in records:
        name = record["session"]
        rate, phase = map(int, name.split("-p"))
        elf = rtos.build(rate, 1, rtos.OUT / ("rebuild-" + name), gate_phase=phase, monitor=True)
        match(folder / (name + ".elf"), elf, record["image_and_sram_sha256"])
    count = recovery_group() + lab.rebuild()
    print(f"SRAM payloads match: {30+count} ARM builds, {64+count} readback digests")


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, KeyError, subprocess.CalledProcessError) as exc:
        sys.exit(f"ARM reproducibility check failed: {exc}")
