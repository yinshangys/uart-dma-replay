"""Classify event-only records separately from traces with byte-level evidence."""
import csv
from engine import Case, NAMES, LIMIT, MAX_EVENTS, check_ring, make_trace, require, validate

HEADER = ["tick", "irq", "pos", "ndtr", "at", "dropped"]


def parse_decimal(s, maxval):
    require(s.isascii() and s.isdigit() and len(s) <= 10 and int(s) <= maxval,
            f"invalid counter {s[:24]!r}")
    return int(s)


def analyze(path, n, payload=None):
    report, rows, _ = _read_events(path, n, payload)
    return report, rows


def _read_events(path, n, payload):
    check_ring(n)
    require(path.stat().st_size <= 16 * 1024 * 1024, "CSV too large")
    issues, rows, counters = [], [], []
    wraps = skew = last_at = 0
    dropped = prev_tick = None
    known = consistent = True
    with path.open("r", encoding="utf-8-sig", newline="") as f:
        reader = csv.reader(f, strict=True)
        require(next(reader, None) == HEADER, "wrong CSV header")
        for row in reader:
            require(len(row) == 6 and len(rows) < MAX_EVENTS, "invalid CSV row or too many events")
            tick, irq, pos, ndtr, at, drops = row
            tick = parse_decimal(tick, 0xffffffff)
            irq = parse_decimal(irq, 3)
            require(irq in NAMES, "invalid event code")
            pos, ndtr = parse_decimal(pos, n), parse_decimal(ndtr, n)
            drops = parse_decimal(drops, 0xffffffff)
            require(dropped is None or dropped == drops, "inconsistent dropped count")
            dropped = drops
            if prev_tick is not None:
                require((tick - prev_tick) % 2**32 < 2**31, "tick reversal or ambiguous timestamp gap")
                wraps += tick < prev_tick
            prev_tick = tick
            if at:
                at = parse_decimal(at, 0xfffffffe)
                require(at >= last_at, "nonmonotonic at")
                last_at = at
                consistent &= (at + ndtr) % n == 0
            else:
                known = False
                at = None
            skew += (pos + ndtr) % n != 0
            rows.append((at, irq, pos))
            counters.append((tick, ndtr, drops))
    if not rows:
        issues.append("empty capture")
    if dropped:
        issues.append("recorder dropped events")
    if not known:
        issues.append("unknown write progress")
    if not consistent:
        issues.append("NDTR inconsistent with sampled write progress")
    if payload is None:
        issues.append("no independent TX stream")
    else:
        require(1 <= payload.stat().st_size <= LIMIT, "invalid TX file size")
        if last_at != payload.stat().st_size:
            issues.append("final write progress differs from TX length")
    report = dict(events=len(rows), dropped=dropped, tick_wraps=wraps, cursor_skew=skew,
                  status="metadata-only" if issues else "ready", reasons=issues)
    return report, rows, counters


def from_csv(path, n, payload, adapter):
    report, rows, counters = _read_events(path, n, payload)
    if report["reasons"]:
        return report, None
    tx = payload.read_bytes()
    stops = sorted({at for at, kind, _ in rows if kind == 3 and at} | {len(tx)})
    bursts = tuple(b - a for a, b in zip([0] + stops, stops))
    obj = make_trace(Case(n, bursts), adapter, "CSV", "CSV / " + path.name,
                     tx=tx, events=rows)
    obj.update(timing="observed", output_origin="host-replay")
    for row, (tick, ndtr, dropped) in zip(obj["events"], counters):
        row.update(tick=tick, ndtr=ndtr, dropped=dropped)
    validate(obj)
    return report, obj
