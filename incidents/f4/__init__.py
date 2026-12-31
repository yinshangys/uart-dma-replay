"""ST F4 #34: check IDLE delivery even when every output byte is correct."""
from functools import lru_cache
from pathlib import Path

from engine import (BUILD, DEFAULT, IDLE, SCHEMA, Case, execute, load_receiver,
                    make_trace, require, schedule, validate)
from incidents import match
from ports.events import compile_hal
from ports.loader import pinned

REPO = "STMicroelectronics/stm32f4xx-hal-driver"
ISSUE = f"https://github.com/{REPO}/issues/34"
PATH = "Src/stm32f4xx_hal_uart.c"
PINS = {
    "before": ("5319671fc6a52a3b58bf6895b602e7332f396c0a",
               "9345937fcdd9e706e9b93a0f896153da36c886e6b5b0b5f08aa4ed2cfc0be4ab"),
    "after": ("d680610c28f1347003f56cc3eaa625c563cdbda0",
              "d88afb4b374a849dc9cc2652c494f1ed821c0d39662945ec0cdb8ab0d9bff819"),
}
CACHE = BUILD / "incidents" / "f4"
RESULT = Path(__file__).with_name("result.json")
RING = 256
TX = bytes(range(RING)) + bytes(reversed(range(RING)))


def _metadata():
    return {"schema": "uart-dma/f4-34/v1", "issue": ISSUE, "ring": RING, "path": PATH,
            "revisions": {k: {"commit": rev, "sha256": sha} for k, (rev, sha) in PINS.items()}}


@lru_cache(None)
def _compile(label, src):
    return compile_hal("f4", src, CACHE / label, "issue_f4_" + label)


def _driver(label, offline):
    rev, digest = PINS[label]
    src = pinned(CACHE / label / "stm32f4xx_hal_uart.c",
                 f"https://raw.githubusercontent.com/{REPO}/{rev}/{PATH}", digest, offline)
    return _compile(label, src)


def _capture(lib, case):
    """Record actual callbacks. A -1 on IDLE means the IRQ yielded no callback."""
    lib.hal_reset(case.ring)
    events, missing = [], []
    for at, irq in schedule(case):
        size = lib.hal_event(irq, case.ring - at % case.ring)
        if irq == IDLE and size == -1:
            missing.append(at)
        else:
            require(1 <= size <= case.ring, f"F4 #34: invalid Size at {at}")
            events.append((at, irq, size))
    return events, missing


def _sweep(driver):
    receiver = load_receiver(DEFAULT)
    missing, failed = [], []
    for length in range(1, 2 * RING + 1):
        events, lost = _capture(driver, Case(RING, (length,)))
        missing.extend(lost)
        result, _ = execute(receiver, RING, TX[:length], events)
        if result["kind"] != "pass":
            failed.append(length)
    return {"missing_idle": missing, "wrong_bytes": failed}


def _source(label):
    return f"F4 #34 {label} / HAL {PINS[label][0][:7]} / synthetic NDTR"


def run(offline=False):
    """Replay the reported schedule and its two neighbours on the host."""
    drivers = {k: _driver(k, offline) for k in PINS}
    data = dict(_metadata(), cases=[])
    for length in (255, 256, 257):
        case = Case(RING, (128, length - 128))
        row = {"bursts": list(case.bursts)}
        for label, driver in drivers.items():
            events, missing = _capture(driver, case)
            trace = make_trace(case, label=_source(label), name=f"F4 #34 / {length} B",
                               tx=TX[:length], events=events)
            row[label] = {"trace": trace, "missing_idle": missing}
        data["cases"].append(row)
    data["sweep_1_to_512"] = {k: _sweep(v) for k, v in drivers.items()}
    check(data)
    return data


def _expected(length, label):
    # Independent oracle: at an immediate IRQ only the not-yet-consumed
    # prefix can be delivered. No C calls, ring cursor, or scheduler here.
    events = [{"at": 128, "irq": "HT", "pos": 128, "out": TX[:128].hex()},
              {"at": 128, "irq": "IDLE", "pos": 128, "out": ""}]
    start = 128
    if length >= 256:
        events.append({"at": 256, "irq": "TC", "pos": 256, "out": TX[128:256].hex()})
        start = 256
    missing = [256] if label == "before" and length == 256 else []
    if not missing:
        events.append({"at": length, "irq": "IDLE", "pos": 1 if length == 257 else length,
                       "out": TX[start:length].hex()})
    trace = {"schema": SCHEMA, "name": f"F4 #34 / {length} B", "source": _source(label),
             "adapter": "receiver.c", "ring": RING, "tx": TX[:length].hex(),
             "bursts": [128, length - 128], "delay": 0, "ht_delay": 0, "events": events,
             "result": {"kind": "pass", "offset": None, "received": length}}
    return {"trace": trace, "missing_idle": missing}


def check(data):
    """Verify all expected fields, including controls and the full-ring IDLE gap."""
    expected = dict(_metadata(), cases=[], sweep_1_to_512={
        "before": {"missing_idle": [256, 512], "wrong_bytes": []},
        "after": {"missing_idle": [], "wrong_bytes": []}})
    for length in (255, 256, 257):
        row = {"bursts": [128, length - 128]}
        row.update({label: _expected(length, label) for label in PINS})
        expected["cases"].append(row)
    match(data, expected, "F4 #34")
    for row in data["cases"]:
        for label in PINS:
            validate(row[label]["trace"])
