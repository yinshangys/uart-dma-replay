"""Byte-clock model, host C adapter and portable, self-checking replay files."""
import ctypes as ct
from dataclasses import dataclass
from copy import deepcopy
import functools
import hashlib
import json
from pathlib import Path
import re
import sys

from run import BUILD, ROOT, PINS, HT, TC, IDLE, NAMES, U8, U16, compile_lib, upstream

SCHEMA = "uart-dma/v1"
BY_NAME = {v: k for k, v in NAMES.items()}
LIMIT = 65535
MAX_EVENTS = 2 * LIMIT
DEFAULT = ROOT / "receiver.c"
TRACE_LIMIT = 16 * 1024 * 1024


def require(ok, why):
    if not ok:
        raise ValueError(why)


def integer(x, lo, hi):
    return type(x) is int and lo <= x <= hi


def check_ring(n):
    require(integer(n, 8, 512) and n % 2 == 0, "ring must be even, 8..512")


def cli_utf8():
    """Keep redirected CLI reports readable even with a restricted Windows code page."""
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="backslashreplace")


@dataclass(frozen=True)
class Case:
    ring: int
    bursts: tuple
    delay: int = 0
    ht_delay: int = 0

    def __post_init__(self):
        check_ring(self.ring)
        require(all(integer(d, 0, self.ring // 2 - 1) for d in (self.delay, self.ht_delay)),
                "each delay must be shorter than half a ring")
        require(isinstance(self.bursts, tuple) and self.bursts and
                all(integer(b, 1, LIMIT) for b in self.bursts)
                and sum(self.bursts) <= LIMIT, "expected positive bursts totalling 1..65535")


def schedule(case):
    """Delay service by completed bytes, capped at IDLE; never pass another DMA IRQ."""
    half = case.ring // 2
    next_boundary = half
    end = 0
    for count in case.bursts:
        end += count
        while next_boundary <= end:
            kind = HT if next_boundary % case.ring else TC
            wait = case.ht_delay if kind == HT else case.delay
            yield min(end, next_boundary + wait), kind
            next_boundary += half
        yield end, IDLE


@functools.lru_cache(None)
def hal(label):
    require(label in PINS, "unknown HAL revision")
    BUILD.mkdir(exist_ok=True)
    return upstream(label)


def capture(case, label="model"):
    lib = None if label == "model" else hal(label)
    if lib:
        lib.hal_reset(case.ring)
    events = []
    for at, kind in schedule(case):
        remaining = case.ring - (at % case.ring)
        pos = lib.hal_event(kind, remaining) if lib else (at % case.ring or case.ring)
        require(0 <= pos <= case.ring, "invalid HAL cursor")
        events.append((at, kind, pos))
    return events


def pattern(size, n=128):
    # Encode the lap separately so the same slot changes on every adjacent lap.
    return bytes(((i % n) * 73 + 19 + 2 * (i // n)) & 255 for i in range(size))


@functools.lru_cache(None)
def load_receiver(path=DEFAULT):
    """Build only a locally specified, trusted C adapter. Trace metadata is inert."""
    path = Path(path).resolve()
    BUILD.mkdir(exist_ok=True)
    key = hashlib.sha256(path.read_bytes()).hexdigest()[:16]
    lib = compile_lib(path, "rx_" + key)
    lib.rx_reset.argtypes, lib.rx_reset.restype = [U16], None
    lib.rx_event.argtypes = [U8, U16, ct.POINTER(U8), ct.POINTER(U8)]
    lib.rx_event.restype = U16
    return lib


def verdict(tx, rx):
    if tx == rx:
        return {"kind": "pass", "offset": None, "received": len(rx)}
    for p, (a, b) in enumerate(zip(tx, rx)):
        if a != b:
            return {"kind": "mismatch", "offset": p, "received": len(rx)}
    return {"kind": "short" if len(rx) < len(tx) else "extra",
            "offset": min(len(tx), len(rx)), "received": len(rx)}


def execute(app, n, tx, events, record=False):
    """Reconstruct the DMA ring before each callback, then compare *output* bytes."""
    ring, out = (U8 * n)(), (U8 * n)()
    got = bytearray()
    logged = []
    written = 0
    app.rx_reset(n)
    for at, kind, pos in events:
        # The last n bytes are enough even across an unobserved full lap.
        for i in range(max(written, at - n), at):
            ring[i % n] = tx[i]
        written = at
        count = app.rx_event(kind, pos, ring, out)
        require(count <= n, "adapter returned more bytes than allowed")
        chunk = bytes(out[:count])
        require(len(got) + count <= LIMIT, "RX trace exceeds 65535 bytes; use shorter input")
        got.extend(chunk)
        if record:
            logged.append({"at": at, "irq": NAMES[kind], "pos": pos, "out": chunk.hex()})
    require(written == len(tx), "capture ends before the last TX byte")
    return verdict(tx, got), logged


def make_trace(case, adapter=DEFAULT, label="model", name=None, *, tx=None, events=None):
    if tx is None:
        tx = pattern(sum(case.bursts), case.ring)
    require(len(tx) == sum(case.bursts), "TX length does not equal burst sum")
    if events is None:
        events = capture(case, label)
    result, rows = execute(load_receiver(adapter), case.ring, tx, events, record=True)
    src = "L4 " + label + " " + PINS[label][0][:7] if label in PINS else label
    return {"schema": SCHEMA, "name": name or f"{src} / {Path(adapter).name} / {len(tx)} B",
            "ring": case.ring, "tx": tx.hex(), "events": rows, "source": src,
            "adapter": Path(adapter).name, "bursts": list(case.bursts), "delay": case.delay,
            "ht_delay": case.ht_delay, "result": result}


def hex_bytes(value):
    require(isinstance(value, str) and len(value) <= LIMIT * 2 and
            len(value) % 2 == 0 and re.fullmatch("[0-9a-fA-F]*", value), "invalid hex bytes")
    return bytes.fromhex(value)


def _text(value):
    return (isinstance(value, str) and 0 < len(value) <= 512 and
            not re.search(r"[\x00-\x1f\x7f\u202a-\u202e\u2066-\u2069\ud800-\udfff]", value))


def output_origin(obj):
    """The capture tag describes inputs, never proof of who produced current out."""
    if "output_origin" in obj:
        return obj["output_origin"]
    if "capture" in obj:
        return "capture"
    # v1.0's CSV and replay exports used observed timing without a capture tag.
    return "host-replay" if obj.get("timing") == "observed" else "trace"


def first_early(rows):
    """First 1-based event with more delivered bytes than completed writes."""
    used = 0
    for i, row in enumerate(rows, 1):
        used += len(row["out"]) // 2
        if used > row["at"]:
            return i
    return None


def captured_drift(rows):
    """First 1-based event where a host replay differs from the original capture."""
    return next((i for i, row in enumerate(rows, 1)
                 if row["out"].lower() != row["captured_out"].lower()), None)


def _check_result(reported, tx, rx):
    require(isinstance(reported, dict) and type(reported.get("received")) is int and
            (reported.get("offset") is None or type(reported["offset"]) is int)
            and reported == verdict(tx, rx), "stored result contradicts TX/RX")


def _append(rx, value, ring):
    chunk = hex_bytes(value)
    require(len(chunk) <= ring and len(rx) + len(chunk) <= LIMIT, "invalid event output")
    rx.extend(chunk)


def validate(obj):
    require(isinstance(obj, dict) and obj.get("schema") == SCHEMA, "unknown trace format")
    for field in ("name", "source", "adapter"):
        require(_text(obj.get(field)), "invalid " + field)
    observed = obj.get("timing") == "observed"
    capture = "capture" in obj
    require("timing" not in obj or observed, "unknown timing")
    require(not capture or (observed and obj["capture"] in ("UDR8", "UDR9")), "invalid capture source")
    require("output_origin" not in obj or obj["output_origin"] == "host-replay", "invalid output origin")
    replayed = capture and output_origin(obj) == "host-replay"
    require(("capture_adapter" in obj) == ("captured_result" in obj) == replayed and
            (not replayed or _text(obj["capture_adapter"])), "inconsistent capture provenance")
    csv_input = obj["source"] == "CSV"
    require(not csv_input or (observed and not capture), "invalid CSV origin")
    require(isinstance(obj.get("bursts"), list), "missing bursts")
    case = Case(obj.get("ring"), tuple(obj["bursts"]), obj.get("delay"), obj.get("ht_delay", 0))
    tx = hex_bytes(obj.get("tx"))
    require(len(tx) == sum(case.bursts), "wrong TX length")
    items = obj.get("events")
    require(isinstance(items, list) and 0 < len(items) <= MAX_EVENTS, "invalid event count")
    # Old CSV traces had no tick/NDTR columns. Never reconstruct missing counters.
    csv_counters = csv_input and any(isinstance(row, dict) and
                                    any(k in row for k in ("tick", "ndtr", "dropped")) for row in items)
    events, rx, recorded, prev = [], bytearray(), bytearray(), 0
    tick = None
    n = case.ring
    for index, row in enumerate(items, 1):
        require(isinstance(row, dict), "invalid event")
        at, kind, pos = (row.get(k) for k in ("at", "irq", "pos"))
        require(integer(at, prev, len(tx)) and isinstance(kind, str) and kind in BY_NAME
                and integer(pos, 0, n), "invalid event bounds or order")
        if capture:
            require("reported_size" in row and "ndtr" in row, f"event {index}: missing capture counters")
        if "ndtr" in row:
            rem = row["ndtr"]
            require(integer(rem, 0, n) and (at + rem) % n == 0,
                    f"event {index}: NDTR disagrees with absolute progress")
        if "reported_size" in row:
            require(integer(row["reported_size"], 0, n), f"event {index}: invalid reported_size")
        if capture:
            # UDR8 and UDR9 record both the HAL callback position and the live cursor.
            live = at % n or n
            size = {"HT": n // 2, "TC": n, "IDLE": live}[kind]
            require(row["reported_size"] == size, f"event {index}: reported_size disagrees with IRQ")
            method = obj.get("capture_adapter", obj["adapter"])
            cursors = {"size": (size,), "ndtr": (live,)}.get(method, (size, live))
            require(pos in cursors, f"event {index}: position disagrees with capture counters")
        if csv_counters:
            now = row.get("tick")
            require("ndtr" in row and integer(now, 0, 0xffffffff) and integer(row.get("dropped"), 0, 0)
                    and (tick is None or (now - tick) % 2**32 < 2**31), f"event {index}: bad CSV counters")
            tick = now
        require(("captured_out" in row) == replayed, f"event {index}: inconsistent captured_out")
        if replayed:
            _append(recorded, row["captured_out"], n)
        _append(rx, row.get("out"), n)
        prev = at
        events.append((at, BY_NAME[kind], pos))
    require(prev == len(tx), "incomplete trace")
    _check_result(obj.get("result"), tx, rx)
    if replayed:
        _check_result(obj["captured_result"], tx, recorded)
    return case, tx, events


def _unique(pairs):
    obj = {}
    for key, value in pairs:
        require(key not in obj, "duplicate JSON key")
        obj[key] = value
    return obj


def _bad_number(value):
    raise ValueError(f"invalid JSON number: {value}")


def read_json(path):
    with path.open("rb") as stream:
        data = stream.read(TRACE_LIMIT + 1)
    require(len(data) <= TRACE_LIMIT, "trace exceeds 16 MiB")
    return json.loads(data.decode("utf-8-sig"), object_pairs_hook=_unique, parse_constant=_bad_number)


def read_trace(path):
    obj = read_json(path)
    validate(obj)
    return obj


def save_trace(path, obj, *, exclusive=False):
    validate(obj)
    data = (json.dumps(obj, ensure_ascii=False, indent=2, allow_nan=False) + "\n").encode("utf-8")
    if len(data) > TRACE_LIMIT:
        data = json.dumps(obj, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode("utf-8")
    require(len(data) <= TRACE_LIMIT, "trace exceeds 16 MiB")
    path.parent.mkdir(exist_ok=True, parents=True)
    with path.open("xb" if exclusive else "wb") as stream:
        stream.write(data)


def replay(obj, adapter=DEFAULT):
    case, tx, events = validate(obj)
    result, rows = execute(load_receiver(adapter), case.ring, tx, events, record=True)
    fresh = deepcopy(obj)
    fresh.update(adapter=Path(adapter).name, result=result)
    if obj.get("timing") == "observed":
        fresh["output_origin"] = "host-replay"
    if output_origin(obj) == "capture":
        fresh["capture_adapter"] = obj["adapter"]
        fresh["captured_result"] = deepcopy(obj["result"])
        for row in fresh["events"]:
            row["captured_out"] = row["out"]
    drift = None
    for i, (old, new) in enumerate(zip(fresh["events"], rows)):
        if drift is None and old["out"].lower() != new["out"]:
            drift = i
        old["out"] = new["out"]
    validate(fresh)
    return fresh, drift
