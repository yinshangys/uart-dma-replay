"""Offline circular DMA / SPSC FIFO sizing and KW407A evidence comparison."""
import argparse
import csv
from decimal import Decimal, InvalidOperation
from fractions import Fraction
import json
from math import ceil, floor
from pathlib import Path
import sys


MAX_RING = 65534  # even NDTR, UINT16_MAX reserved by bench/cursor.c
MAX_FIFO = 1 << 30  # largest power of two below UINT_MAX/2 in rx_fifo.h
MAX_TAGGED_SLOTS = 65536  # rx_recovery.h uses one uint16_t per byte


def _number(name, value, low=0, high=10**9, integer=False):
    # Bound both exponent and input length before constructing rational values.
    message = f"{name}: expected {'an integer' if integer else 'a decimal'} in [{low}, {high}]"
    if not isinstance(value, (int, float, str, Decimal)) or isinstance(value, bool):
        raise ValueError(message)
    text = str(value)
    if len(text) > 48 or "_" in text:
        raise ValueError(message)
    try:
        n = Decimal(text)
    except InvalidOperation:
        raise ValueError(message) from None
    if not n.is_finite() or not low <= n <= high or abs(n.as_tuple().exponent) > 18:
        raise ValueError(message)
    if integer and n != int(n):
        raise ValueError(message)
    return int(n) if integer else Fraction(n)


def _pow2(n):
    return 1 << (n - 1).bit_length()


def estimate(baud, irq_us, copy_us, block_us, release_us, *, bits=10, margin_pct=10,
             ring=128, consumer_bps=None):
    """Budget one stall starting at a half-transfer, with an initially empty FIFO.

    block_us spans ISR entry through first pop entry (including ISR work).
    release_us ends when read_pos becomes visible. consumer_bps is bytes/s.
    All decisions use exact fractions, including the strict half-ring test.
    """
    baud = _number("baud", baud, 1, integer=True)
    bits = _number("bits", bits, 1, 64, True)
    ring = _number("ring", ring, 2, MAX_RING, True)
    if ring % 2:
        raise ValueError("ring must be even")
    irq, copy, block, release = (_number(name, value) for name, value in (
        ("irq_us", irq_us), ("copy_us", copy_us), ("block_us", block_us),
        ("release_us", release_us)))
    margin = _number("margin_pct", margin_pct, 0, 1000)
    factor = 1 + margin / 100
    speed = Fraction(baud, bits)
    rate = speed / 1_000_000
    throughput = "unknown"
    if consumer_bps is not None:
        consumer_bps = _number("consumer_bps", consumer_bps, integer=True)
        throughput = ("deficit" if consumer_bps < speed else
                      "equal" if consumer_bps == speed else "surplus")

    # A copy finishing at the next boundary has no timing slack.
    ring_min = 2 * (floor(rate * (irq + copy)) + 1)
    protected = 2 * (floor(rate * (irq + copy) * factor) + 1)
    ring_ok = ring >= protected
    selected = ring if ring_ok else min(_pow2(protected), MAX_RING)
    half = fifo_min = aligned = suggested = None
    if protected > MAX_RING:
        selected = None
        status = "ring_limit"
    else:
        half = selected // 2
        # No release while the consumer copies. A live NDTR push may exceed
        # half a ring, so budget the entire wire envelope before alignment.
        fifo_min = half + ceil(rate * (irq + max(copy, block) + release))
        aligned = half * ceil(fifo_min * factor / half)
        if throughput == "deficit":
            status = "overload"
        elif aligned > MAX_FIFO:
            status = "fifo_limit"
        else:
            suggested = _pow2(aligned)
            status = "candidate"
    tagged_status = status
    tagged_storage = None
    if suggested is not None:
        if suggested > MAX_TAGGED_SLOTS:
            tagged_status = "slot_limit"
        else:
            tagged_storage = 2 * suggested
    return dict(baud=baud, bits=bits, irq_us=float(irq), copy_us=float(copy),
                block_us=float(block), release_us=float(release), margin_pct=float(margin),
                ring=ring, consumer_bps=consumer_bps, input_Bps=float(speed),
                frame_us=float(1/rate), throughput=throughput, status=status,
                ring_min=ring_min, ring_with_margin=protected, ring_ok=ring_ok,
                ring_suggested=selected, half=half, fifo_min=fifo_min,
                fifo_aligned=aligned, fifo_suggested=suggested,
                udr1_storage_bytes=suggested, udr3_status=tagged_status,
                udr3_max_slots=MAX_TAGGED_SLOTS, udr3_storage_bytes=tagged_storage)


def _loads(rows):
    result = []
    for baud, delay in sorted({(r["baud"], r["delay"]) for r in rows}):
        group = [r for r in rows if (r["baud"], r["delay"]) == (baud, delay)]
        counts, by_cap = {}, {}
        for cap in (128, 512, 1024):
            trials = by_cap[cap] = [r for r in group if r["mode"] == f"fifo{cap}"]
            if sorted(r["repeat"] for r in trials) != [1, 2, 3] or not all(
                    r["explained"] for r in trials):
                raise ValueError(f"incomplete or unexplained FIFO trials: {baud}/{delay}/{cap}")
            counts[cap] = sum(r["first_diff"] == -1 and not r["dropped"] and
                              r["rx_hex"] == r["tx_hex"] for r in trials)
        # 1024 B is the sole uncensored reference across the full sweep.
        trials = by_cap[1024]
        if counts[1024] != 3 or any(len(r["reads"]) < 2 for r in trials):
            raise ValueError(f"no complete 1024 B reference: {baud}/{delay}")
        entry = max(r["first_wait_us"] for r in trials)
        # Only task entries are timestamped. The second entry implies that
        # the first pop has published read_pos. It can also include idle time.
        upper = max(r["reads"][1]["us"] - r["reads"][0]["us"] for r in trials)
        first = max(r["reads"][0]["got"] for r in trials)
        period = trials[0]["brr"] * 10 / 16
        peak = max(r["peak"] for r in trials)
        result.append(dict(baud=baud, delay=delay, frame_us=period, runs=len(trials),
                           first_wait_us=entry, release_upper_us=upper, first_got=first,
                           peak=peak, verified_fifo=min(c for c in counts if counts[c] == 3),
                           exact_128=counts[128], exact_512=counts[512], exact_1024=counts[1024],
                           dropped_512_max=max(r["dropped"] for r in by_cap[512]),
                           wait_only=64 + ceil(entry / period)))
    return result


def _gates(rows):
    result = []
    for baud in sorted({r["baud"] for r in rows}):
        group = [r for r in rows if r["baud"] == baud]
        if any(r["outcome"] not in ("exact", "joined", "split") for r in group):
            raise ValueError(f"unexpected gate outcome: {baud}")
        lost = [r for r in group if r["lost_cursor"]]
        result.append(dict(baud=baud, frame_us=group[0]["frame_us"], runs=len(group),
                           copy_us_max=max(r["copy_us"] for r in group),
                           service_us_max=max(r["service_us"] for r in group),
                           zero_hold_us_max=max(r["service_us"] for r in group if r["hold"] == 0),
                           lost_runs=len(lost),
                           first_loss_us=min((r["service_us"] for r in lost), default=None),
                           below_half_losses=sum(r["service_us"] < 64*r["frame_us"] for r in lost)))
    return result


def evidence():
    """Revalidate both offline archives. Never combine their distinct workloads."""
    import gate
    import rtos
    rows, _ = rtos.snapshot()
    return dict(loads=_loads(rows), gates=_gates(gate.archive()))


def _export(folder, data, check):
    folder.mkdir(parents=True, exist_ok=True)
    name = "evidence" if check else "estimate"
    (folder / (name + ".json")).write_text(json.dumps(data, indent=2) + "\n", encoding="utf8")
    for key, records in (data if check else {name: [data]}).items():
        with (folder / (key + ".csv")).open("w", newline="", encoding="utf8") as f:
            writer = csv.DictWriter(f, fieldnames=list(records[0]), lineterminator="\n")
            writer.writeheader()
            writer.writerows(records)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    actions = parser.add_subparsers(dest="action", required=True)
    check = actions.add_parser("check", help="compare verified archived FIFO and gate data")
    calc = actions.add_parser("estimate", help="budget one bounded stall, see docs/SIZING.md")
    for sub in (check, calc):
        sub.add_argument("--out", type=Path, help="also save JSON and CSV into this directory")
    calc.add_argument("--baud", required=True, help="worst-case line baud")
    calc.add_argument("--bits", default=10, help="wire bits per byte, 10 for 8N1")
    calc.add_argument("--irq-us", required=True, help="HT/TC edge to ISR entry")
    calc.add_argument("--copy-us", required=True, help="ISR entry until DMA bytes are safe")
    calc.add_argument("--block-us", required=True, help="ISR entry to first task pop, including ISR work")
    calc.add_argument("--release-us", required=True, help="task pop to published read_pos")
    calc.add_argument("--ring", default=128, help="existing even DMA ring in bytes")
    calc.add_argument("--margin-pct", default=10, help="extra time and FIFO budget, percent")
    calc.add_argument("--consumer-bps", help="sustained consumer throughput in BYTES per second")
    options = vars(parser.parse_args(argv))
    verify = options.pop("action") == "check"
    folder = options.pop("out")
    try:
        data = evidence() if verify else estimate(**options)
        if folder is not None:
            _export(folder, data, verify)
        print(json.dumps(data, indent=2))
        return 0 if verify or data["status"] == "candidate" else 1
    except (OSError, ValueError, KeyError, csv.Error) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    sys.exit(main())
