"""Isolate FreeRTOS RX DMA interrupt latency. Only explicit capture touches hardware."""
import argparse
from collections import Counter
import csv
import datetime as dt
from pathlib import Path
import struct
import subprocess
import sys

from bench.gate_decode import MONITOR_RATES, RATES, SIZE, decode
from bench.gate_page import render
from bench.openocd import verify_log
from engine import require
import rtos


DATA = rtos.DATA.parent / "gate"
MONITOR = DATA.parent / "monitor"
OUT = rtos.ROOT / "build" / "gate"


def archive(directory=DATA, *, monitor=False):
    with (directory/"sessions.csv").open(encoding="utf8", newline="") as f:
        table = list(csv.DictReader(f))
    names = ({f"{rate}-p1" for rate in MONITOR_RATES} if monitor else
             {f"{rate}-p{phase}" for rate in RATES for phase in range(3)})
    require(len(table) == len(names) and {r["session"] for r in table} == names
            and all({p.stem for p in directory.glob("*."+ext)} == names for ext in ("elf", "bin", "log")),
            "incomplete UDR2 matrix")
    rows = []
    for r in table:
        name = r["session"]
        baud, phase = map(int, name.split("-p"))
        blob = (directory/(name+".bin")).read_bytes()
        log = (directory/(name+".log")).read_bytes()
        raw, _ = rtos.load_image(directory/(name+".elf"))
        require(len(raw) == int(r["bytes"]) and rtos.sha(raw) == r["image_and_sram_sha256"]
                and rtos.sha(log) == r["log_sha256"] and rtos.sha(blob) == r["capture_sha256"],
                f"evidence differs: {name}")
        verify_log(log, blob, len(raw), probe_v=r["probe_V"], session=name)
        rows.extend(decode(blob, baud, phase))
    return sorted(rows, key=lambda x: (x["baud"], x["phase"], x["trial"]))


def export(rows, folder):
    folder.mkdir(parents=True, exist_ok=True)
    brief = [{k: v for k, v in r.items() if k not in ("events", "reads", "rx_hex")} for r in rows]
    (folder/"gate.html").write_bytes(render(brief).encode("utf8"))
    for name in ("trials", "events", "reads"):
        items = brief if name == "trials" else [
            dict(baud=r["baud"], phase=r["phase"], trial=r["trial"], **item)
            for r in rows for item in r[name]]
        with (folder/(name+".csv")).open("w", encoding="utf8", newline="") as f:
            writer = csv.DictWriter(f, fieldnames=items[0].keys(), lineterminator="\n")
            writer.writeheader()
            writer.writerows(items)
    stats = Counter(r["outcome"] for r in rows)
    print(f"{len(rows)} runs | exact {stats['exact']} | HT+TC {stats['joined']} | "
          f"HT then wrap {stats['split']} | FIFO drops {sum(r['dropped'] for r in rows)} B")
    watched = [r for r in rows if r["alarm"] is not None]
    errors = sum(r["first_alarm"] != (1 if r["lost_cursor"] else None) or
                 r["alarm"] != (r["first_diff"] != -1) for r in watched)
    if watched:
        print(f"On-board monitor: {len(watched)} runs, {sum(r['alarm'] for r in watched)} alarms, "
              f"{errors} disagreements")
    print("Results:", folder)
    # Expected cursor aliasing is an experimental outcome. Fail on additional loss.
    return int(bool(stats["copy_difference"] or stats["fifo"] or errors))


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    cmd = parser.add_subparsers(dest="action", required=True)
    cmd.add_parser("check", help="replay the archived UDR2 sweep offline")
    analyze = cmd.add_parser("analyze", help="inspect a new UDR2 dump")
    analyze.add_argument("file", type=Path)
    analyze.add_argument("--out", type=Path)
    build = cmd.add_parser("build", help="recompile a gate experiment without hardware")
    live = cmd.add_parser("capture", help="reset one KW407A and run one archived SRAM image")
    for sub in (build, live):
        sub.add_argument("--baud", type=int, choices=RATES+MONITOR_RATES, required=True)
        sub.add_argument("--phase", type=int, choices=(0, 1, 2), required=True)
    live.add_argument("--target", choices=["f407"], required=True)
    live.add_argument("--openocd", default="openocd")
    live.add_argument("--preview", action="store_true")
    args = parser.parse_args(argv)
    if args.action == "check":
        return export(archive() + archive(MONITOR, monitor=True), OUT/"check")
    if args.action == "analyze":
        require(args.file.stat().st_size == SIZE, "wrong UDR2 length")
        return export(decode(args.file.read_bytes()), args.out or args.file.with_suffix(".results"))
    monitor = args.baud in MONITOR_RATES
    require(not monitor or args.phase == 1, "on-board monitor requires phase 1")
    folder_src = MONITOR if monitor else DATA
    key = f"{args.baud}-p{args.phase}"
    if args.action == "build":
        rtos.build(args.baud, 1, OUT/key, gate_phase=args.phase, monitor=monitor)
        return 0
    archive(folder_src, monitor=monitor)  # Validate the selected image and its original readback before reset.
    folder = OUT/dt.datetime.now().strftime("kw407a-%Y%m%d-%H%M%S-%f")
    data = rtos.measure(args.openocd, folder_src/(key+".elf"), folder, args.baud, 0, args.preview)
    if args.preview:
        return 0
    return export(decode(data, args.baud, args.phase), folder)


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (OSError, ValueError, KeyError, struct.error, csv.Error, subprocess.SubprocessError) as exc:
        print("Error:", exc, file=sys.stderr)
        sys.exit(2)
