"""Reconstruct the controlled overwrite using the recorded callback order.

The board did not timestamp individual callbacks. The last three snapshots
use prompt service at the respective boundaries. Never label them observed.
"""
import argparse
from hashlib import sha256
import json
from pathlib import Path
import subprocess
import sys

from cursor_report import explain, first_prefix, model_trace
import engine
from provenance import trace_cursor
from . import check
from .cases import HOLDS
from ..idle.check import _fnv


def _decode(h, wire, chunks):
    """Decode the packed board report, independent of check.py's expected lists."""
    ring = h[23]
    release = chunks[0]
    engine.require(ring == 128 and ring < release < ring + ring//2 and
                   len(wire) == 2*ring and release % ring == ring-h[53],
                   "unexpected release position")
    packed, callbacks = h[58], []
    while packed:
        irq = engine.NAMES.get(packed & 15)
        engine.require(irq is not None, "unknown callback nibble")
        callbacks.append(irq)
        packed >>= 4
    # The masked first burst leaves HT, IDLE and TC pending. For the next
    # burst, model HT at the next half and TC at the end. IDLE is optional.
    engine.require(sorted(callbacks[:3]) == ["HT", "IDLE", "TC"] and
                   callbacks[3:] in (["HT", "TC"], ["HT", "TC", "IDLE"]),
                   "unsupported hold schedule")
    events = []
    for i, irq in enumerate(callbacks):
        at = release if i < 3 else (ring+ring//2 if irq == "HT" else len(wire))
        size = {"HT": ring//2, "TC": ring, "IDLE": at % ring or ring}[irq]
        events.append((at, irq, size))
    sequence = h[57] | (h[62] << 32)
    engine.require(h[41] <= 16 and sequence >> (4*h[41]) == 0, "invalid packed frame record")
    return events, [(sequence >> (4*i)) & 15 for i in range(h[41])]


def _compare(h, seq, actual):
    """Counters and byte fingerprint must agree as well as the frame sequence."""
    wanted = dict(admitted=h[32], refused=h[35], gaps=h[40], seq=seq, fnv=h[59])
    engine.require(all(actual.get(key) == value for key, value in wanted.items()),
                   "reconstruction disagrees with board totals, frames or FNV")


def _cursor(h, wire, seq, events, vector, native):
    lineage = trace_cursor(h[23], wire, events)
    trace = model_trace(h[23], wire, events, lineage, name="F103 hold / position cursor",
                        source="model from F103 hold / callback order recorded, positions inferred",
                        bursts=vector.chunks)
    if native:
        replay, drift = engine.replay(trace)
        engine.require(drift is None and replay["result"] == trace["result"],
                       "receiver.c output differs from slot reconstruction")
    # Each codeword is an exact match against an independently generated valid
    # input frame (including COBS delimiter and CRC). This fixture has no damaged
    # frames and distinct sequence numbers. Do not infer general packet framing.
    frames = {vector.wire[32*i:32*i+32]: n for i, (n, _) in enumerate(vector.valid)}
    rx = bytes.fromhex(lineage["rx"])
    decoded = [frames.get(rx[i:i+32]) for i in range(0, len(rx), 32)]
    _compare(h, seq, dict(admitted=len(rx), refused=0, gaps=0, seq=decoded, fnv=_fnv(rx)))
    return lineage, trace


def reconstruct(*, native=False, root=check.DATA):
    """All 12 trials must agree before exposing one shared illustrative timeline."""
    verified = {}
    archive = check.check_archive(root, hold_data=verified)
    engine.require(set(verified) == set(HOLDS), "missing hold evidence")
    trials = []
    ref = lineage = trace = None
    for name, (vector, _) in HOLDS.items():
        raw, wire = verified[name]
        h = check.HEAD.unpack(raw)
        events, seq = _decode(h, wire, vector.chunks)
        if ref is None:
            ref = (wire, events)
        engine.require(ref == (wire, events), "cannot merge different reconstructions")
        if name.startswith("cursor-"):
            lineage, trace = _cursor(h, wire, seq, events, vector, native)
        elif native:
            from .native_hold import run
            _compare(h, seq, run(wire, events))
        trials.append(dict(name=name, order=hex(h[58]), release_ndtr=h[53],
                           seq=seq, admitted=h[32], gaps=h[40], rejected=h[35],
                           fnv=hex(h[59]), report_sha256=sha256(raw).hexdigest()))
    return dict(lineage=lineage, trace=trace, trials=trials, native=native, archive=archive)


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    p.add_argument("--native", action="store_true",
                   help="recompile receiver.c and the checked HAL adapter on the host")
    p.add_argument("--out", type=Path, help="export a new directory with replay files")
    args = p.parse_args(argv)
    data = reconstruct(native=args.native)
    data.pop("archive")
    trace = data.pop("trace")
    report = explain(trace)
    prefix = first_prefix(trace, report)
    if args.native:
        _, drift = engine.replay(prefix)
        engine.require(drift is None, "prefix does not replay in receiver.c")
    if args.out:
        args.out.mkdir(parents=True, exist_ok=False)
        engine.save_trace(args.out/"cursor.json", trace, exclusive=True)
        engine.save_trace(args.out/"prefix.json", prefix, exclusive=True)
        data.update(schema="uart-dma/hold-comparison/v1",
                    scope="Board order and totals. Callback positions and byte sources modeled.")
        with (args.out/"comparison.json").open("x", encoding="utf8", newline="\n") as out:
            json.dump(data, out, ensure_ascii=False, indent=2, allow_nan=False)
            out.write("\n")
    print(f"Verified {len(data['trials'])} hold reports. Modeled callback positions.")
    if args.native:
        print("Native C: cursor and checked HAL adapter agree with board summaries.")
    else:
        print("Python cursor reconstruction only. Use --native to also exercise the C paths.")
    first = report["first_repeat"]
    print(f"RX {report['result']['received']} B = {report['unique']} distinct source bytes "
          f"+ {report['repeated']} rereads; {report['missing']} B undelivered.")
    print(f"First reread: callback {first['event']}, TX[{first['tx']}], RX[{first['rx']}]. "
          f"First excess count: callback {report['first_excess']}.")
    print(f"Prefix: {len(prefix['events'])} callbacks, {len(prefix['tx'])//2} B TX, "
          f"{prefix['result']['received']} B RX.")


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        sys.exit(f"Error: {exc}")
