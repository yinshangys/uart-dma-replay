"""Passively listen to one UDR3 run, or compare a raw byte file entirely offline."""
import argparse
import hashlib
import json
import math
from pathlib import Path
import sys
import time

from bench.rtos import recovery_audit as udr


ARCHIVE = Path(__file__).resolve().parent / "bench" / "rtos" / "recovery"
TOTAL = udr.RUNS * udr.WIRE


def compare(data, report, *, simulated=False):
    """Check bytes at their original offsets. Never trim, search or resynchronize."""
    baud, _ = udr.audit(report)
    offsets = [256 + trial*udr.STRIDE for trial in range(udr.RUNS)]
    tx = b"".join(report[start:start+udr.WIRE] for start in offsets)
    diff = None
    if data != tx:
        at = next((i for i, (a, b) in enumerate(zip(data, tx)) if a != b),
                  min(len(data), len(tx)))
        trial, within = divmod(at, udr.WIRE)
        frame, byte = divmod(within, udr.WIRE//udr.N)
        diff = {"offset": at, "trial": trial if at < TOTAL else None,
                "frame": frame if at < TOTAL else None, "byte": byte if at < TOTAL else None,
                "expected": tx[at] if at < TOTAL else None,
                "observed": data[at] if at < len(data) else None}
    return {"action": "compare", "input": "simulated" if simulated else "unverified_file",
            "match": diff is None, "nominal_baud": baud, "expected_bytes": len(tx),
            "observed_bytes": len(data), "first_difference": diff,
            "observed_sha256": hashlib.sha256(data).hexdigest(),
            "report_sha256": hashlib.sha256(report).hexdigest()}


def collect(link, out, timeout, quiet, clock=time.monotonic):
    """Record until a quiet interval after the target length, or a hard deadline."""
    deadline = clock() + timeout
    last_data = None
    count = 0
    while True:
        now = clock()
        end = deadline
        if count >= TOTAL:
            end = min(deadline, last_data + quiet)
        if now >= end:
            if count > TOTAL:
                return "extra_bytes"
            if count == TOTAL:
                return "length_only" if last_data + quiet <= deadline else "tail_timeout"
            return "partial_timeout" if count else "empty_timeout"
        # Limit blocking even if the serial buffer never fills. Preserve any
        # bytes returned on the deadline, including traffic after byte 17056.
        wait = min(0.05, end-now)
        if link.timeout != wait:
            link.timeout = wait
        block = link.read(4096)
        if block:
            last_data = clock()
            if out.write(block) != len(block):
                raise OSError("short file write")
            out.flush()
            count += len(block)


def listen(args):
    if not args.port.strip() or args.baud <= 0:
        raise ValueError("specify a port and a positive adapter baud rate")
    if not (0 < args.quiet < args.timeout and math.isfinite(args.timeout)):
        raise ValueError("require finite 0 < quiet < timeout (seconds)")
    try:
        from serial import Serial
    except ImportError as exc:
        raise RuntimeError("listen requires pyserial (python -m pip install pyserial)") from exc

    with args.out.open("xb") as out:
        result = {"action": "listen", "port": args.port, "adapter_baud": args.baud,
                  "path": str(args.out), "expected_bytes": TOTAL,
                  "timeout_s": args.timeout, "quiet_s": args.quiet}
        try:
            link = Serial(port=None, baudrate=args.baud, bytesize=8, parity="N", stopbits=1,
                          xonxoff=False, rtscts=False, dsrdtr=False, timeout=0.05)
            link.dtr = link.rts = False
            link.port = args.port
            link.open()
            try:
                print(f"READY {args.port} at {args.baud} Bd. Start recovery.py capture "
                      "in another terminal.", file=sys.stderr, flush=True)
                status = collect(link, out, args.timeout, args.quiet)
            finally:
                link.close()
        except (KeyboardInterrupt, OSError, ValueError) as exc:
            status = "interrupted" if isinstance(exc, KeyboardInterrupt) else "io_error"
            result["error"] = str(exc)
        result.update(status=status, observed_bytes=out.tell())
    print(json.dumps(result))
    if status in ("interrupted", "io_error"):
        return 2
    return 0 if status == "length_only" else 1


def main(argv=None):
    cli = argparse.ArgumentParser(description=__doc__)
    commands = cli.add_subparsers(dest="action", required=True)
    live = commands.add_parser("listen", allow_abbrev=False, help="receive only, write a new binary file")
    live.add_argument("--port", required=True)
    live.add_argument("--baud", type=int, required=True, help="USB-TTL adapter baud")
    live.add_argument("--out", type=Path, required=True)
    live.add_argument("--timeout", type=float, default=60, help="total seconds from READY")
    live.add_argument("--quiet", type=float, default=0.5, help="seconds to watch for extra bytes")
    offline = commands.add_parser("compare", help="compare a raw file to the 16 audited TX regions")
    offline.add_argument("file", type=Path)
    source = offline.add_mutually_exclusive_group(required=True)
    source.add_argument("--report", type=Path, help="UDR3 capture.bin from this run")
    source.add_argument("--archive", type=int, choices=udr.RATES, help="nominal baud of saved UDR3")
    offline.add_argument("--simulated", action="store_true", help="label a synthetic input")
    args = cli.parse_args(argv)
    try:
        if args.action == "listen":
            return listen(args)
        path = args.report or ARCHIVE/f"{args.archive}.bin"
        with path.open("rb") as f:
            raw = f.read(udr.SIZE+1)
        result = compare(args.file.read_bytes(), raw, simulated=args.simulated)
        if args.archive and result["nominal_baud"] != args.archive:
            raise ValueError("archive baud mismatch")
        result["source"] = "archive" if args.archive else "report"
        print(json.dumps(result))
        return 0 if result["match"] else 1
    except (ValueError, OSError, RuntimeError) as exc:
        print(f"{args.action}: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
