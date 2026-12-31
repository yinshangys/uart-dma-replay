"""Replay the UDR3 fault-recovery experiments. Only explicit capture resets a board."""
import argparse
import csv
import datetime as dt
import json
from pathlib import Path
import struct
import subprocess
import sys

from bench.openocd import verify_log
from bench.recovery_decode import RATES, SIZE, decode
from engine import require
import rtos

DATA = rtos.DATA.parent / "recovery"
OUT = rtos.ROOT / "build" / "recovery"


def archive(directory=DATA):
    with (directory/"sessions.csv").open(encoding="utf8", newline="") as f:
        table = list(csv.DictReader(f))
    names = set(map(str, RATES))
    require(len(table) == len(names) and {r["session"] for r in table} == names
            and all({p.stem for p in directory.glob("*."+ext)} == names for ext in ("elf", "bin", "log")),
            "incomplete UDR3 matrix")
    rows = []
    for r in table:
        key = r["session"]
        blob = (directory/(key+".bin")).read_bytes()
        log = (directory/(key+".log")).read_bytes()
        raw, _ = rtos.load_image(directory/(key+".elf"))
        require(len(raw) == int(r["bytes"]) and rtos.sha(raw) == r["image_and_sram_sha256"]
                and rtos.sha(log) == r["log_sha256"] and rtos.sha(blob) == r["capture_sha256"],
                "evidence differs: "+key)
        verify_log(log, blob, len(raw), probe_v=r["probe_V"], session=key)
        rows.extend(decode(blob, int(key)))
    return sorted(rows, key=lambda r: (r["baud"], r["trial"]))


def export(rows, folder):
    from bench.recovery_page import render
    html = render(rows)
    folder.mkdir(parents=True, exist_ok=True)
    (folder/"recovery.html").write_bytes(html.encode("utf8"))
    (folder/"recovery.json").write_bytes((json.dumps(rows, ensure_ascii=False, indent=2)+"\n").encode("utf8"))
    parts = ("events", "reads", "frames", "gaps")
    for key in ("trials", *parts):
        items = ([{k: v for k, v in r.items() if k not in parts} for r in rows] if key == "trials" else
                 [dict(baud=r["baud"], trial=r["trial"], **item) for r in rows for item in r[key]])
        with (folder/(key+".csv")).open("w", encoding="utf8", newline="") as f:
            if items:
                writer = csv.DictWriter(f, fieldnames=items[0].keys(), lineterminator="\n")
                writer.writeheader()
                writer.writerows(items)
    clean = sum(not r["omitted"] for r in rows)
    verified = sum(r["packets"] for r in rows)
    print(f"{len(rows)} trials | {clean} intact | {len(rows)-clean} recovered | "
          f"{sum(r['recoveries'] for r in rows)} affected ranges | "
          f"{verified}/{sum(len(r['frames']) for r in rows)} verified frames")
    print("Results:", folder)
    return 0


def main(argv=None):
    cli = argparse.ArgumentParser(description=__doc__)
    sub = cli.add_subparsers(dest="action", required=True)
    sub.add_parser("check", help="validate all archived SRAM reports offline and export results")
    analyze = sub.add_parser("analyze", help="decode one new UDR3 report")
    analyze.add_argument("file", type=Path)
    analyze.add_argument("--out", type=Path)
    build = sub.add_parser("build", help="compile a recovery experiment without hardware")
    live = sub.add_parser("capture", help="reset one KW407A and run one archived SRAM image")
    for command in (build, live):
        command.add_argument("--baud", type=int, choices=RATES, required=True)
    live.add_argument("--target", choices=["f407"], required=True)
    live.add_argument("--openocd", default="openocd")
    live.add_argument("--preview", action="store_true")
    args = cli.parse_args(argv)
    if args.action == "check":
        return export(archive(), OUT/"check")
    if args.action == "analyze":
        require(args.file.stat().st_size == SIZE, "wrong UDR3 length")
        return export(decode(args.file.read_bytes()), args.out or args.file.with_suffix(".results"))
    key = str(args.baud)
    if args.action == "build":
        rtos.build(args.baud, 1, OUT/key, recovery=True)
        return 0
    archive()
    folder = OUT/dt.datetime.now().strftime("kw407a-%Y%m%d-%H%M%S-%f")
    data = rtos.measure(args.openocd, DATA/(key+".elf"), folder, args.baud, 1, args.preview)
    if args.preview:
        return 0
    return export(decode(data, args.baud), folder)


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (OSError, ValueError, KeyError, struct.error, csv.Error, subprocess.SubprocessError) as exc:
        print("Error:", exc, file=sys.stderr)
        sys.exit(2)
