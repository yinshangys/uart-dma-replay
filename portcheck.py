"""Run the v0.7 interoperability checks, or validate the included evidence offline."""
import argparse
import csv
import json
from pathlib import Path
import subprocess
import sys

from engine import BUILD, ROOT, Case, pattern, require, save_trace, validate
from ports.campaign import campaign, check_baseline, make_record, primary, SOURCES, PORTS
from ports.loader import port_spec

RECORDS = ROOT / "ports" / "results"
POLICIES = ("paired", "idle-first", "live-counter")


def examples(offline):
    result = {}
    for port in PORTS:
        n = port_spec(port).RING
        for lap in (0, 1):
            case = Case(n, (lap*n + n//2 + 1,), ht_delay=1)
            for order in POLICIES:
                key = f"{port}-{lap}-{order}"
                result[key] = make_record(port, case, order, offline)
    return result


def check_demo(key, obj):
    """Independent expected bytes at each handoff for the 18 minimal A/B examples."""
    case, tx, _ = validate(obj)
    port, lap, policy = key.split("-", 2)
    n = port_spec(port).RING
    h = n // 2
    prior = int(lap) * n
    require(tx == pattern(prior+h+1, n) and
            obj["adapter"] == port and obj["port_policy"] == policy and
            case == Case(n, (prior+h+1,), ht_delay=1), "wrong parameters " + key)
    # First split, if present, is delayed by one byte too.
    uses_counter = policy == "live-counter" or port == "majerle"
    old = []
    if prior:
        end = h + int(uses_counter)
        old = [(h + 1, "HT", end, tx[:end]), (n, "TC", n, tx[end:n])]
    tail = tx[prior:]
    length = len(tx)
    if policy == "paired":
        end = h + int(uses_counter)
        expected = [(length, "HT", end, tail[:end]), (length, "IDLE", h+1, tail[end:])]
    else:
        # Slots h+1..N-1 still hold the prior lap, followed by slots 0..h-1.
        stale = tx[h+1:n] if prior else bytes(n-h-1)
        extra = b"" if uses_counter else stale + tail[:h]
        expected = [(length, "IDLE", h+1, tail), (length, "HT", h+int(uses_counter), extra)]
    actual = [(e["at"], e["irq"], e["pos"], bytes.fromhex(e["out"])) for e in obj["events"]]
    require(actual == old + expected, "unexpected event data " + key)


def evidence(data, records):
    check_baseline()
    require(set(data) == set(PORTS), "port set differs")
    keys = {f"{port}-{lap}-{p}" for port in PORTS for lap in (0, 1) for p in POLICIES}
    require(set(records) == keys, "missing comparison samples")
    for key, obj in records.items():
        check_demo(key, obj)
    total = failures = effective = 0
    for port in PORTS:
        report = data[port]
        native = report["primary"]["paired"]
        split = report["split"]
        n = port_spec(port).RING
        require(report["ring"] == n and report["version"] == port_spec(port).URL.split("/")[5],
                "wrong source revision or ring")
        sources = {"paired"} if port == "majerle" else {"paired", "before", "after"}
        require(set(report["primary"]) == sources, "incomplete primary sources")
        expected = sum(1 for _ in primary(n))
        require(all(row["total"] == expected for row in report["primary"].values()),
                "incomplete primary grid")
        require(split["total"] == n*(2*n-1)*9, "incomplete two-burst grid")
        require(set(report["pending"]) == set(POLICIES), "missing ordering controls")
        for policy, row in report["pending"].items():
            expected_fail = 10 if port != "majerle" and policy == "idle-first" else 0
            require(row["total"] == 15 and row["failed"] == expected_fail,
                    "unexpected pending IRQ result")
        for group in [split, *report["pending"].values(), *report["primary"].values()]:
            require(0 <= group["failed"] <= group["total"] and
                    0 <= group["offset_disagrees"] <= group["total"], "invalid counts")
            require((group["first"] is None) == (group["failed"] == 0), "inconsistent first failure")
        count, missed = native["total"] + split["total"], native["failed"] + split["failed"]
        total += count
        failures += missed
        require(0 < report["unique_paired"] <= count, "invalid distinct input count")
        effective += report["unique_paired"]
        print(f"{port:8} ring {n:2} | paired failures {missed:5}/{count} | "
              f"pending (DMA / IDLE / live) {[report['pending'][p]['failed'] for p in POLICIES]}")
    print(f"{total} paired runs, {effective} distinct inputs, {failures} failures. All 18 stored byte sequences checked.")
    require(not failures, "new paired-order failure")


def write_results(data, records, dest):
    dest.mkdir(parents=True, exist_ok=True)
    for name, value in [("matrix", data), ("comparison", records)]:
        (dest / (name + ".json")).write_text(json.dumps(value, indent=2, ensure_ascii=False) + "\n",
                                             encoding="utf-8")
    with (dest / "matrix.csv").open("w", encoding="utf-8", newline="") as f:
        wr = csv.writer(f, lineterminator="\n")
        wr.writerow(["port", "ring_bytes", "suite", "source_or_order", "tested",
                     "failed", "position_differs", "first_tx_bytes", "first_rx_bytes"])
        for port, row in data.items():
            groups = [("primary", row["primary"]), ("split", {"paired": row["split"]}),
                      ("pending", row["pending"])]
            for group, runs in groups:
                for name, s in runs.items():
                    first = s["first"] or {}
                    wr.writerow([port, row["ring"], group, name, s["total"], s["failed"],
                                 s["offset_disagrees"], first.get("sent"), first.get("received")])


def read_results():
    return tuple(json.loads((RECORDS / file).read_text(encoding="utf-8"))
                 for file in ("matrix.json", "comparison.json"))


def show(record):
    import dma
    dma.show(record)
    print("Source:", record["source"], "| order:", record["port_policy"])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="cmd")
    sub.add_parser("check", help="check the saved data without network or compiler")
    full = sub.add_parser("run", help="compile verified source and compare all results with the snapshot")
    full.add_argument("--offline", action="store_true", help="require a populated local source cache")
    mini = sub.add_parser("probe", help="reproduce a single port scenario")
    mini.add_argument("port", choices=PORTS)
    mini.add_argument("--bursts", required=True, help="lengths delimited by commas")
    mini.add_argument("--delay", type=int, default=0, help="TC service lag in bytes")
    mini.add_argument("--ht-delay", type=int, default=0)
    mini.add_argument("--policy", choices=SOURCES, default="paired")
    mini.add_argument("--offline", action="store_true")
    mini.add_argument("--save", type=Path)
    args = parser.parse_args()
    check_baseline()
    if args.cmd == "probe":
        b = tuple(int(v) for v in args.bursts.split(","))
        case = Case(port_spec(args.port).RING, b, args.delay, args.ht_delay)
        record = make_record(args.port, case, args.policy, args.offline)
        show(record)
        if args.save:
            require(args.save.suffix.lower() == ".json", "use a JSON output path")
            save_trace(args.save, record)
        return int(record["result"]["kind"] != "pass")
    data, records = read_results()
    if args.cmd == "run":
        fresh = campaign(args.offline)
        replayed = examples(args.offline)
        write_results(fresh, replayed, BUILD / "port-results")
        evidence(fresh, replayed)
        require(fresh == data and replayed == records, "result changed; inspect build/port-results")
        print("Live comparison matched the saved matrix and every event.")
    else:
        print("Offline evidence check. Use 'run' to recompile upstream code.")
        evidence(data, records)
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (ValueError, OSError, KeyError, TypeError, subprocess.CalledProcessError) as exc:
        print("Error:", exc, file=sys.stderr)
        sys.exit(2)
