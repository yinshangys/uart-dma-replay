"""Reopen a single HWFC instance repeatedly and interrupt it at fixed RX checkpoints."""
import argparse
import ctypes as ct
from functools import lru_cache
import hashlib
import json
from pathlib import Path
import struct
import subprocess
import sys

from engine import cli_utf8, read_json, require
from incidents import match
from incidents import zephyrpipe as zp
from .guard import DIGEST
from .predict import close_expectation, predict

RESULT = Path(__file__).with_name("lifecycle.json")
POLICIES = (*zp.VARIANTS, "guarded")
CLOSE_POLICIES = ("upstream", "candidate", "guarded")
ROUNDS = (1, 2, 3, 4, 5, 8, 16, 64, 256, 1024)
POINTS = ("serial", "in_read", "in_recovery")
REPEAT = ("opened", "length", "stale", "queued", "partial", "held", "refs", "lost_refs")
CLOSE = ("close_result", "during_read", "before_disabled", "closed", "held", "refs",
         "open_success", "running", "length", "final_held", "final_refs")
DELAYED = ("at_return", "after_first", "after_second", "total", "held", "refs", "length", "final_refs")
U32 = ct.c_uint32


class Round(ct.Structure):
    _fields_ = [(k, U32) for k in REPEAT] + [("bytes", ct.c_uint8 * 48)]


class Closure(ct.Structure):
    _fields_ = [(k, U32) for k in CLOSE] + [("bytes", ct.c_uint8 * 64)]


class Delayed(ct.Structure):
    _fields_ = [(k, U32) for k in DELAYED] + [("bytes", ct.c_uint8 * 8)]


def _read(obj, keys):
    require(obj.length <= len(obj.bytes), "report exceeded output buffer")
    return dict({key: getattr(obj, key) for key in keys}, bytes=bytes(obj.bytes[:obj.length]))


def _bind(lib):
    lib.z_repeat.argtypes = [U32, U32, U32, ct.POINTER(Round)]
    lib.z_repeat.restype = ct.c_int
    lib.z_close.argtypes = [U32, U32, U32, ct.POINTER(Closure)]
    lib.z_close.restype = ct.c_int
    lib.z_delayed.argtypes = [U32, U32, U32, ct.POINTER(Delayed)]
    lib.z_delayed.restype = ct.c_int
    return lib


def _series(lib, name, n, take, rounds):
    if lib is None:
        yield from predict(name, n, take, rounds)
        return
    rows = (Round * rounds)()
    count = lib.z_repeat(n, take, rounds, rows)
    require(1 <= count <= rounds, f"repeat probe failed for {name}/{n}/{take}/{rounds}: {count}")
    for i in range(count):
        yield _read(rows[i], REPEAT)


def _observe(lib, name, n, take, point):
    if lib is None:
        return close_expectation(name, n, take, point)
    sample = Closure()
    rc = lib.z_close(n, take, point, ct.byref(sample))
    require(rc == 0, f"close probe failed for {name}/{n}/{take}/{point}: {rc}")
    return _read(sample, CLOSE)


def _update(digest, keys, inputs, row):
    values = (*inputs, *(row[k] for k in keys))
    digest.update(struct.pack("<" + str(len(values)) + "I", *values))
    digest.update(row["bytes"])


def _json(row):
    return {**row, "bytes": row["bytes"].hex()}


def repeat_report(name, lib=None):
    """One digest covers every attempt, including the final failed open."""
    count = dict(sequences=0, attempts=0, failed=0, stale=0, lost=0, stale_bytes=0)
    digest = hashlib.sha256()
    traces = {}
    for n in range(1, 12):
        for take in range(n + 1):
            for rounds in ROUNDS:
                count["sequences"] += 1
                dirty = False
                keep = n == 3 and take in (0, 1, 3) and rounds == 8
                if keep:
                    traces[str(take)] = []
                for i, row in enumerate(_series(lib, name, n, take, rounds), 1):
                    count["attempts"] += 1
                    count["stale_bytes"] += row["stale"]
                    dirty |= row["stale"] > 0
                    _update(digest, REPEAT, (n, take, rounds, i), row)
                    if keep:
                        traces[str(take)].append(_json(row))
                count["failed"] += 1 - row["opened"]
                count["stale"] += dirty
                count["lost"] += int(row["lost_refs"] != 0)
    return dict(**count, sweep_sha256=digest.hexdigest(), samples=traces)


def _inputs():
    for n in (*range(1, 12), 48):
        for take in range(n + 1):
            yield n, take, 0
            if n < 12 and take:
                yield n, take, 1
            if n == 48 and take >= 12:
                yield n, take, 2


def close_report(name, lib=None):
    # Keep the individual rows too. Readers can see the 11 -> 12 transition.
    rows = []
    digest = hashlib.sha256()
    for n, take, point in _inputs():
        row = _observe(lib, name, n, take, point)
        _update(digest, CLOSE, (n, take, point), row)
        rows.append(dict(n=n, take=take, point=POINTS[point], **_json(row)))
    return dict(trials=len(rows), sweep_sha256=digest.hexdigest(), rows=rows)


def delayed_report(name, lib=None):
    """Count actual CLOSED callbacks before and after UART_RX_DISABLED."""
    rows = []
    for take in range(4):
        for split in range(2):
            for mask in range(4):
                if lib is None:
                    first = int(name != "guarded" and (mask & 1) != 0)
                    early = first + int(name != "guarded" and (mask & 2) != 0)
                    held = int(name != "guarded" and take < 3)
                    payload = (b"OLD"[take:] if name == "upstream" else b"") + b"NEW"
                    row = dict(at_return=0, after_first=first, after_second=early, total=early + 1,
                               held=held, refs=held * (1 + int(split and take == 0)),
                               length=len(payload), final_refs=0, bytes=payload)
                else:
                    out = Delayed()
                    rc = lib.z_delayed(take, split, mask, ct.byref(out))
                    require(rc == 0, f"late DISABLED probe failed for {name}/{take}/{split}/{mask}")
                    row = _read(out, DELAYED)
                rows.append(dict(take=take, split=split, mask=mask, **_json(row)))
    return rows


def split_report(lib=None):
    """Repeat the v2.8 sweep including two notifications sharing a block."""
    digest = hashlib.sha256()
    count = 0
    for params in zp._inputs():
        expected = ((0, 0, 0, 0, 1, 0, 0, 3), b"NEW")
        observed = expected if lib is None else zp._observe(lib, *params)
        require(observed == expected, f"guarded reopen mismatch at {params}: {observed}")
        values, data = observed
        digest.update(struct.pack("<12I", *params, *values))
        digest.update(data)
        count += 1
    return dict(trials=count, sweep_sha256=digest.hexdigest())


def _report(libs):
    return dict(schema="uart-dma/zephyr-hwfc-close/v1", commit=zp.COMMIT,
                sources=dict(zp.PINS), candidate_sha256=DIGEST, rounds=list(ROUNDS),
                split=split_report(libs.get("guarded")),
                delayed={key: delayed_report(key, libs.get(key)) for key in CLOSE_POLICIES},
                repeat={key: repeat_report(key, libs.get(key)) for key in POLICIES},
                close={key: close_report(key, libs.get(key)) for key in CLOSE_POLICIES})


@lru_cache(maxsize=1)
def _expected():
    return _report({})


def check(data):
    match(data, _expected(), "HWFC close and reopen")


def run(offline=False):
    libs = zp._libraries(offline, lifecycle=True)
    require(set(libs) == set(POLICIES), "missing lifecycle library")
    data = _report({k: _bind(lib) for k, lib in libs.items()})
    check(data)
    return data


def example(report, name, n, take, point):
    return next(row for row in report["close"][name]["rows"]
                if (row["n"], row["take"], row["point"]) == (n, take, point))


def stress(offline=False):
    """Optional long run. Check every close and payload across marker wrap."""
    lib = _bind(zp._libraries(offline, lifecycle=True)["guarded"])
    for n, take in ((1, 0), (11, 5), (11, 11)):
        rounds = 100000
        source = _series(lib, "guarded", n, take, rounds)
        for i, row in enumerate(source, 1):
            size = n if i == rounds else take
            require(row["opened"] and row["length"] == size and not row["stale"] and
                    row["bytes"] == bytes([1 + (i - 1) % 251]) * size and
                    not any(row[k] for k in ("queued", "partial", "held", "refs", "lost_refs")),
                    f"long run failed at {n}/{take} round {i}")
        require(i == rounds, "long run ended early")
        print(f"PASS: send {n}, take {take}, {rounds} consecutive open/close cycles")


def main(argv=None):
    cli_utf8()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("check", "run"))
    parser.add_argument("--offline", action="store_true", help="build only from the verified source cache")
    parser.add_argument("--out", type=Path, help="write a new JSON report, never overwrite")
    parser.add_argument("--stress", action="store_true", help="also run 3 x 100,000 guarded cycles")
    args = parser.parse_args(argv)
    if args.stress and args.action != "run":
        parser.error("--stress requires run")
    try:
        archive = read_json(RESULT)
        check(archive)
        data = archive
        if args.action == "run":
            data = run(args.offline)
            match(data, archive, "compiled lifecycle observations")
            if args.stress:
                stress(args.offline)
        if args.out:
            with args.out.open("x", encoding="utf8", newline="\n") as f:
                json.dump(data, f, indent=2)
                f.write("\n")
        for name, r in data["repeat"].items():
            print(name, "sequences", r["sequences"], "failed", r["failed"],
                  "stale", r["stale"], "lost", r["lost"])
        for name in CLOSE_POLICIES:
            row = example(data, name, 48, 0, "serial")
            print(name, "48 B", "closed", row["closed"], "RX running", row["running"],
                  "reported", bytes.fromhex(row["bytes"]))
        print("PASS", "compiled driver paths" if args.action == "run" else "saved results checked")
        return 0
    except (OSError, RuntimeError, ValueError, subprocess.CalledProcessError) as exc:
        print(f"lifecycle: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
