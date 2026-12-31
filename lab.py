"""Verify the archived experiments, build, or explicitly run one SRAM-only image."""
import argparse
import csv
import datetime as dt
import json
from pathlib import Path
import struct
import subprocess
import sys

import rtos
from bench.openocd import verify_log
from engine import require

DATA = rtos.DATA.parent
OUT = rtos.ROOT / "build" / "lab"
MATRIX = {"resilience": rtos.RATES, "perf": rtos.RATES, "fast": rtos.RATES,
          "soak": (1000000,), "port": (1000000,), "live": rtos.RATES}


def decode(kind, blob, baud):
    require(baud in MATRIX[kind], "unsupported baud for this experiment")
    if kind == "resilience":
        from bench.resilience_decode import decode as read
        return read(blob, baud)
    if kind in ("perf", "fast"):
        from bench.perf_decode import decode as read
        return read(blob, baud, fast=kind == "fast")
    if kind in ("soak", "port"):
        from bench.soak_decode import decode as read
        return read(blob, baud, kind=kind)
    if kind == "live":
        from bench.live_decode import decode as read
        return read(blob, baud)
    raise ValueError("unknown experiment")


def archive(kind, directory=None):
    directory = directory or DATA/kind
    with (directory/"sessions.csv").open(encoding="utf8", newline="") as f:
        records = list(csv.DictReader(f))
    names = set(map(str, MATRIX[kind]))
    require(len(records) == len(names) and {r["session"] for r in records} == names and
            all({p.stem for p in directory.glob("*."+ext)} == names for ext in ("elf", "log", "bin")),
            f"incomplete {kind} archive")
    rows = []
    for r in sorted(records, key=lambda v: int(v["session"])):
        name = r["session"]
        raw, _ = rtos.load_image(directory/(name+".elf"))
        blob = (directory/(name+".bin")).read_bytes()
        log = (directory/(name+".log")).read_bytes()
        require(len(raw) == int(r["bytes"]) and rtos.sha(raw) == r["image_and_sram_sha256"]
                and rtos.sha(blob) == r["capture_sha256"] and rtos.sha(log) == r["log_sha256"],
                f"{kind}/{name}: archived evidence differs")
        verify_log(log, blob, len(raw), probe_v=r["probe_V"], session=name)
        rows.extend(decode(kind, blob, int(name)))
    return rows


def rebuild():
    count = 0
    for kind, rates in MATRIX.items():
        archive(kind)
        for b in rates:
            elf = rtos.build(b, 1, OUT/"rebuild"/kind/str(b), experiment=kind)
            require(rtos.load_image(elf) == rtos.load_image(DATA/kind/f"{b}.elf"),
                    f"{kind}/{b}: SRAM content or entry point differs")
            count += 1
    from bench.port_compare import compare
    compare()  # separate archived failure, never a successful receiver trial
    prior = rtos.build(1000000, 1, OUT/"rebuild"/"port_before", experiment="port_before")
    require(rtos.load_image(prior) == rtos.load_image(DATA/"port_before"/"1000000.elf"),
            "overload reproducer changed")
    return count+1


def table(path, items):
    if items:
        with path.open("w", encoding="utf8", newline="") as f:
            out = csv.DictWriter(f, fieldnames=items[0].keys(), lineterminator="\n")
            out.writeheader()
            out.writerows(items)


def export(kind, rows, folder):
    folder.mkdir(parents=True, exist_ok=True)
    (folder/"records.json").write_bytes((json.dumps(rows, ensure_ascii=False, indent=2,
                                                    allow_nan=False)+"\n").encode("utf8"))
    if kind in ("resilience", "live"):
        incidents = [dict(baud=r["baud"], trial=r["trial"], **event)
                     for r in rows for event in r["incidents"]]
        table(folder/"incidents.csv", incidents)
        table(folder/"trials.csv", [{k: v for k, v in r.items() if k != "incidents"} for r in rows])
        print(f"{kind}: {len(rows)} trials, {len(incidents)} recovered incidents, "
              f"{sum(r['packets'] for r in rows)} validated packets")
    elif kind in ("perf", "fast"):
        from bench.perf_decode import summarize
        label = "-O2" if kind == "fast" else "-Os"
        table(folder/"trials.csv", [dict(build=label, **r) for r in rows])
        table(folder/"summary.csv", [dict(build=label, **r) for r in summarize(rows)])
        print(f"{kind}: {sum(r['exact'] for r in rows)}/{len(rows)} byte-exact trials")
    else:
        table(folder/"periods.csv", rows)
        print(f"{kind}: {sum(r['bytes'] for r in rows)} B, {sum(r['frames'] for r in rows)} frames, "
              f"{sum(r['recovered'] for r in rows)} resynchronizations")
    print("Results:", folder)


def main(argv=None):
    cli = argparse.ArgumentParser(description=__doc__)
    cmd = cli.add_subparsers(dest="action", required=True)
    check = cmd.add_parser("check", help="check the complete archive without hardware")
    check.add_argument("kind", nargs="?", choices=(*MATRIX, "f103", "continuous", "external", "idle", "endurance", "cube"))
    analyze = cmd.add_parser("analyze", help="inspect one raw capture")
    analyze.add_argument("file", type=Path)
    analyze.add_argument("--out", type=Path)
    build = cmd.add_parser("build", help="compile without accessing hardware")
    capture = cmd.add_parser("capture", help="reset one KW407A and run an archived image in SRAM")
    for c in (build, capture, analyze):
        c.add_argument("kind", choices=tuple(MATRIX))
        c.add_argument("--baud", type=int, required=True, choices=rtos.RATES)
    capture.add_argument("--target", choices=["f407"], required=True)
    capture.add_argument("--openocd", default="openocd")
    capture.add_argument("--preview", action="store_true")
    args = cli.parse_args(argv)
    kind = args.kind
    if args.action == "check":
        if kind in (None, "cube"):
            from bench.f103.cube import check as cube
            runs = cube.check_archive()
            values = cube.summary(runs)
            print(f"F103 HAL: {len(runs)} captures, {len(cube.HOLDS)} controlled overwrites")
            for row in values:
                print(f"  {row['baud']} {row['receiver']}: {row['median_pct']:.2f}% IRQ + RX task")
            if kind:
                return 0
        if kind in (None, "external"):
            from bench.f103.external import audit, timing
            rx = audit.check_archive()
            edges = timing.check_archive()
            print(f"F103 external: {len(rx)} captures, {sum(r['bytes'] for r in rx)} B, "
                  f"{sum(r['frames'] for r in rx)} frames")
            print(f"F103 TIM1: {len(edges)} separate windows, "
                  f"{sum(r['captures'] for r in edges)} falling edges")
            if kind:
                return 0
        if kind in (None, "continuous"):
            from bench.f103.stream.check import check_archive as continuous_archive
            rows = continuous_archive()
            print(f"F103 continuous: {len(rows)} captures, {sum(r['bytes'] for r in rows)} B, "
                  f"{sum(r['frames'] for r in rows)} frames")
            if kind:
                return 0
        if kind in (None, "idle"):
            from bench.f103.idle.check import check_archive as idle_archive
            rows = idle_archive()
            print(f"F103 IDLE: {len(rows)} captures, {sum(r['frames'] for r in rows)} frames")
            if kind:
                return 0
        if kind in (None, "endurance"):
            from bench.f103.endurance.check import check_archive as endurance_archive
            rows = endurance_archive()
            print(f"F103 endurance: {len(rows)} captures, {rows[-1]['frames']:,} long-run frames, "
                  f"{rows[-1]['elapsed_s']:.2f} s")
            if kind:
                return 0
        if kind in (None, "f103"):
            from bench.f103.check import check_archive
            f103 = check_archive()
            print(f"F103: {len(f103)} SRAM captures")
            for source in ("timer", "uart"):
                total = sum(r["dma_bytes"] for r in f103 if r["case"].startswith(source + "-"))
                print(f"  {source}: {total} B checked at the DMA ring")
            if kind:
                return 0
        for name in ([kind] if kind else MATRIX):
            export(name, archive(name), OUT/name)
        return 0
    baud = args.baud
    require(baud in MATRIX[kind], "unsupported baud for this experiment")
    if args.action == "analyze":
        require(args.file.stat().st_size == rtos.SIZE, "invalid report length")
        rows = decode(kind, args.file.read_bytes(), baud)
        export(kind, rows, args.out or args.file.with_suffix(".results"))
        return 0
    if args.action == "build":
        rtos.build(baud, 1, OUT/"image"/kind/str(baud), experiment=kind)
        return 0
    archive(kind)
    folder = OUT/kind/dt.datetime.now().strftime("kw407a-%Y%m%d-%H%M%S-%f")
    wait = (52000 if kind in ("resilience", "live") else 18000)*10000//baud+1700
    if kind in ("soak", "port"):
        wait = 115000
    data = rtos.measure(args.openocd, DATA/kind/f"{baud}.elf", folder, baud,
                        1, args.preview, wait_ms=wait)
    if not args.preview:
        export(kind, decode(kind, data, baud), folder)
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (ValueError, OSError, KeyError, csv.Error, struct.error, subprocess.SubprocessError) as exc:
        print("Error:", exc, file=sys.stderr)
        sys.exit(2)
