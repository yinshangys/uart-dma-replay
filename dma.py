"""Find, save and replay UART DMA failures."""
import argparse
import csv
import json
from pathlib import Path
import subprocess
import sys

from device_csv import from_csv
from engine import (Case, DEFAULT, captured_drift, check_ring, cli_utf8, first_early, make_trace,
                    output_origin, read_trace, replay, require, save_trace)
from search_cases import search


def parser():
    p = argparse.ArgumentParser(description=__doc__)
    subs = p.add_subparsers(dest="command", required=True)
    sub = subs.add_parser("explain", help="trace DMA byte origins using the reference cursor",
                          allow_abbrev=False)
    sub.add_argument("trace", type=Path, help="uart-dma/v1 trace with absolute TX progress")
    sub.add_argument("--save", type=Path, help="new JSON path for the first reread prefix")
    sub.add_argument("--json", action="store_true", help="print all source ranges as JSON")
    sub.add_argument("--strict", action="store_true", help="fail on reread, missing or wrong bytes")
    for cmd, help_text in [("probe", "send a specified sequence of bursts"),
                           ("search", "scan burst lengths, pauses and HT/TC delays"),
                           ("replay", "rerun stored events without an HAL download"),
                           ("import-csv", "inspect recorder CSV and optionally replay it")]:
        sub = subs.add_parser(cmd, help=help_text)
        sub.add_argument("--adapter", type=Path, default=DEFAULT, help="trusted C source using rx.h")
        sub.add_argument("--save", type=Path, help="output JSON trace (only on a find for search)")
        if cmd != "replay":
            sub.add_argument("--ring", type=int, default=128, help="even ring size, 8..512")
        if cmd in ("probe", "search"):
            sub.add_argument("--hal", choices=["model", "before", "after"], default="model")
        if cmd == "probe":
            sub.add_argument("--bursts", required=True, help="comma-separated lengths, IDLE after each")
            sub.add_argument("--delay", type=int, default=0, help="TC delay in received bytes")
            sub.add_argument("--ht-delay", type=int, default=0)
        elif cmd == "search":
            sub.add_argument("--limit", type=int, help="largest total bytes (default 3 rings)")
            sub.add_argument("--max-delay", type=int, default=2, help="scan each IRQ delay from zero to this")
            sub.add_argument("--trials", type=int, default=256, help="additional seeded multi-burst trials")
            sub.add_argument("--seed", type=int, default=407)
        elif cmd == "replay":
            sub.add_argument("trace", type=Path)
            sub.add_argument("--expect-same", action="store_true", help="succeed if all recorded outputs repeat")
        else:
            sub.add_argument("csv", type=Path)
            sub.add_argument("--tx", type=Path, help="independently recorded binary sender stream")
    return p


def show(obj):
    result = obj["result"]
    if output_origin(obj) == "host-replay":
        print("Host replay: DMA ring reconstructed from TX. Output is computed by the host adapter.")
    if "captured_result" in obj:
        drift = captured_drift(obj["events"])
        comparison = "identical" if drift is None else f"first change at event {drift}"
        print(f'Original {obj["capture"]} / {obj["capture_adapter"]} | '
              f'RX={obj["captured_result"]["received"]} | host vs capture: {comparison}.')
    print(f'{obj["source"]} | {obj["adapter"]} | ring={obj["ring"]} | '
          f'TX={len(obj["tx"])//2} RX={result["received"]} | bytes={result["kind"].upper()}')
    early = first_early(obj["events"])
    if early is not None:
        print(f"Early delivery at event {early}: cumulative RX exceeds completed DMA writes.")
    if result["offset"] is not None:
        idx = result["offset"]
        tx, rx = obj["tx"], "".join(row["out"] for row in obj["events"])
        print(f"First difference at byte {idx + 1} (offset {idx}): "
              f"expected {tx[2*idx:2*idx+2] or 'END'}, got {rx[2*idx:2*idx+2] or 'END'}")
    for row in obj["events"][:12]:
        print(f'  {row["at"]:5d}  {row["irq"]:4s}  pos={row["pos"]:3d}  delivered={len(row["out"])//2:3d}')
    if len(obj["events"]) > 12:
        print(f'  ... {len(obj["events"])-12} more events')
    return early


def main(argv=None):
    args = parser().parse_args(argv)
    if args.save:
        inputs = [getattr(args, name, None) for name in ("trace", "csv", "tx", "adapter")]
        require(args.save.suffix.lower() == ".json" and
                args.save.resolve() not in [p.resolve() for p in inputs if p],
                "use a separate .json output path")
    if args.command == "explain":
        from cursor_report import run
        return run(args)
    if args.command != "replay":
        check_ring(args.ring)
    if args.command == "search":
        limit = args.limit if args.limit is not None else 3 * args.ring
        case, counts = search(args.ring, limit, args.max_delay, args.trials,
                              args.seed, args.adapter, args.hal)
        print(json.dumps(counts, sort_keys=True))
        if not case:
            print("No difference for the tested cases.")
            return 0
        print(f"Reduced case: bursts={case.bursts} TC+{case.delay} HT+{case.ht_delay}")
        obj = make_trace(case, args.adapter, args.hal)
        require(obj["result"]["kind"] != "pass", "nondeterministic adapter output")
    elif args.command == "probe":
        case = Case(args.ring, tuple(int(b) for b in args.bursts.split(",")), args.delay, args.ht_delay)
        obj = make_trace(case, args.adapter, args.hal)
    elif args.command == "replay":
        obj, drift = replay(read_trace(args.trace), args.adapter)
        print("Event outputs identical." if drift is None else f"Changed output at event {drift + 1}.")
    else:
        report, obj = from_csv(args.csv, args.ring, args.tx, args.adapter)
        print(json.dumps(report, sort_keys=True))
        if obj is None:
            return 3
    early = show(obj)
    if args.save:
        save_trace(args.save, obj)
        print("Saved:", args.save)
    if args.command == "replay" and args.expect_same:
        return int(drift is not None)
    return int(obj["result"]["kind"] != "pass" or early is not None)


if __name__ == "__main__":
    cli_utf8()
    try:
        sys.exit(main())
    except (OSError, ValueError, csv.Error, subprocess.CalledProcessError, RecursionError) as exc:
        print("Error:", exc, file=sys.stderr)
        sys.exit(2)
