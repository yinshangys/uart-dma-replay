"""Check public UART regressions offline or opt in to rebuilding the pinned C sources."""
import argparse
import json
from pathlib import Path
import subprocess
import sys

from engine import cli_utf8, read_json, save_trace
from incidents import c5, idle, rearm, tx
from incidents.reports import MODULES, collect
from incidents.cards import cards
from incidents.view import render


def export(folder, reports, page):
    # Never replace an existing report, a user's working tree, or a capture.
    folder.mkdir(parents=True, exist_ok=False)
    (folder / "incidents.html").write_bytes(page.encode())
    for key, report in reports.items():
        (folder / (key + ".json")).write_bytes(
            (json.dumps(report, ensure_ascii=False, indent=2) + "\n").encode())
    if "c5" in reports:
        for tag, sample in c5.examples(reports["c5"]):
            (folder / f"rearm-{tag}.json").write_bytes((json.dumps(sample, indent=2) + "\n").encode())
    if "betaflight" in reports:
        for row in reports["betaflight"]["cases"]:
            if row["point"] == "split":
                name = f"tx-{row['revision']}.json"
                (folder / name).write_bytes((json.dumps(row["sample"], indent=2) + "\n").encode())
    if "f4" not in reports:
        return
    pair = next(r for r in reports["f4"]["cases"] if r["bursts"] == [128, 128])
    for label in ("before", "after"):
        save_trace(folder / f"f4-{label}.json", pair[label]["trace"], exclusive=True)


def main(argv=None):
    cli_utf8()
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="cmd", required=True)
    for key, help_text in (("check", "verify the shipped JSON without network or compiler"),
                           ("run", "build pinned upstream C and compare against the archive")):
        p = sub.add_parser(key, help=help_text)
        p.add_argument("--case", choices=MODULES, help="select a single public case")
        p.add_argument("--out", type=Path, help="new folder for reports, viewer and applicable input traces")
        if key == "run":
            p.add_argument("--offline", action="store_true", help="only use verified local sources")
    p = sub.add_parser("rearm", help="check an RX restart inside a completion callback")
    p.add_argument("trace", type=Path, help="uart-dma/rearm/v1 JSON")
    p = sub.add_parser("tx", help="check TX free space across a DMA handoff")
    p.add_argument("trace", type=Path, help="uart-dma/tx-space/v1 JSON")
    p = sub.add_parser("idle", help="verify one IDLE callback per known burst in a v1 trace")
    p.add_argument("trace", type=Path)
    p.add_argument("--bursts", required=True, help="expected burst sizes from the sender, e.g. 128,128")
    args = parser.parse_args(argv)
    try:
        if args.cmd in ("tx", "rearm"):
            checker = tx if args.cmd == "tx" else rearm
            report = checker.inspect(read_json(args.trace))
            print(json.dumps(report, separators=(",", ":")))
            return int(not report["match"])
        if args.cmd == "idle":
            counts = [int(x) for x in args.bursts.split(",")]
            report = idle.inspect(read_json(args.trace), counts)
            print(json.dumps(report, separators=(",", ":")))
            return idle.status(report)

        if args.out and args.out.exists():
            raise ValueError(f"choose a new output folder: {args.out}")
        native = args.cmd == "run"
        reports = collect(native=native, offline=getattr(args, "offline", False), case=args.case)
        cases = cards(reports)
        for item in cases:
            print(item["project"], "|", item["metric"], "|", " / ".join(
                f"{r['label']} = {r['value']}" for r in item["runs"]))
        print(f"{len(cases)} public case(s) checked.")
        if args.out:
            export(args.out, reports, render(cases))
            print(args.out / "incidents.html")
        print("PASS: pinned host replay matched the archive." if native else
              "PASS: offline evidence and controls checked. No source downloaded or compiled.")
        return 0
    except (OSError, ValueError, RuntimeError, RecursionError, subprocess.CalledProcessError) as exc:
        print(f"incidents: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
