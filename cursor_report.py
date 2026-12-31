"""Locate replayed source bytes for the reference position-based receiver.

The input must be a validated uart-dma/v1 trace. No adapter paths in that
trace are executed. Only the position model is attributed here.
"""
import json

import engine
from provenance import trace_cursor


def model_trace(ring, tx, events, lineage, *, name, source, bursts):
    """Export a fresh, portable v1 model without borrowing capture metadata."""
    rows, offset = [], 0
    raw = bytes.fromhex(lineage["rx"])
    for (at, irq, pos), step in zip(events, lineage["steps"], strict=True):
        end = offset + step["count"]
        rows.append(dict(at=at, irq=irq, pos=pos, out=raw[offset:end].hex()))
        offset = end
    result = dict(schema=engine.SCHEMA, adapter=engine.DEFAULT.name, source=source,
                  name=name, ring=ring, tx=tx.hex(), bursts=list(bursts), events=rows,
                  delay=0, ht_delay=0, result=engine.verdict(tx, raw))
    engine.validate(result)
    return result


def explain(obj):
    case, tx, _ = engine.validate(obj)
    rows = obj["events"]
    engine.require(engine.integer(obj.get("dropped", 0), 0, 0) and
                   all(engine.integer(row.get("dropped", 0), 0, 0) for row in rows),
                   "cannot attribute an incomplete capture")
    events = [(e["at"], e["irq"], e["pos"]) for e in rows]
    model = trace_cursor(case.ring, tx, events)
    trace = model_trace(case.ring, tx, events, model, name="Position cursor reconstruction",
                        source="cursor model", bursts=case.bursts)
    drift = next((i for i, (actual, predicted) in enumerate(zip(rows, trace["events"]), 1)
                  if actual["out"].lower() != predicted["out"]), None)
    return dict(schema="uart-dma/cursor-report/v1", model="receiver.c / stored pos",
                tx_bytes=len(tx), source=obj["source"], source_output=engine.output_origin(obj),
                captured_drift=engine.captured_drift(rows) if "captured_result" in obj else None,
                divergence_event=drift, result=trace["result"],
                first_excess=engine.first_early(trace["events"]), **model)


def first_prefix(obj, report):
    """Shortest original callback prefix with a repeated TX offset, starting empty."""
    engine.require(report["captured_drift"] is None, "host replay differs from original capture")
    engine.require(report["divergence_event"] is None,
                   "stored outputs diverge from cursor model; no attributed prefix")
    hit = report["first_repeat"]
    engine.require(hit is not None, "the position model did not reread a TX offset")
    steps = report["steps"][:hit["event"]]
    end = steps[-1]["at"]
    rows = [(s["at"], s["irq"], s["pos"]) for s in steps]
    tx = engine.hex_bytes(obj["tx"])[:end]
    remaining, bursts = end, []
    for b in obj["bursts"]:
        bursts.append(min(b, remaining))
        remaining -= bursts[-1]
        if not remaining:
            break
    reduced = trace_cursor(obj["ring"], tx, rows)
    engine.require(reduced["first_repeat"] == hit, "prefix did not preserve the first reread")
    return model_trace(obj["ring"], tx, rows, reduced, bursts=bursts,
                       name="First repeated source byte / callback prefix",
                       source="derived cursor model / original positions")


def run(args):
    obj = engine.read_trace(args.trace)
    report = explain(obj)
    drift = report["divergence_event"]
    mismatch = drift is not None or report["captured_drift"] is not None
    if args.save and not mismatch:
        engine.save_trace(args.save, first_prefix(obj, report), exclusive=True)
    if args.json:
        print(json.dumps(report, separators=(",", ":"), allow_nan=False))
    else:
        print("Position model (receiver.c, stored pos). Offsets are zero-based.")
        print(f"Trace label: {report['source']} | output: {report['source_output']}")
        if report["captured_drift"]:
            print(f"Host output differs from original capture at event {report['captured_drift']}.")
        if drift:
            print(f"Stored output differs at event {drift}. Model only; no attribution to that receiver.")
        elif not mismatch:
            print("All callback outputs agree with the position model.")
        print(f"TX={report['tx_bytes']} RX={report['result']['received']} "
              f"unique={report['unique']} reread={report['repeated']} "
              f"undelivered={report['missing']} unwritten={report['unwritten']}")
        hit = report["first_repeat"]
        if hit:
            print(f"First reread at event {hit['event']}: RX[{hit['rx']}] uses TX[{hit['tx']}] "
                  f"previously read at event {hit['previous_event']}.")
        if report["first_excess"]:
            print("First RX count above DMA writes: event", report["first_excess"])
        if args.save:
            print("Skipped export due to divergence." if mismatch else f"Saved callback prefix: {args.save}")
    if mismatch:
        return 3
    failure = (report["result"]["kind"] != "pass" or report["unwritten"]
               or report["repeated"] or report["missing"])
    return int(bool(args.strict and failure))
