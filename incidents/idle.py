"""Opt-in check for one IDLE callback at each independently known stop."""
from collections import Counter
from itertools import accumulate

from engine import Case, captured_drift, require, validate


def inspect(trace, bursts):
    """Compare callback positions to sender-defined boundaries on a byte clock."""
    case, tx, _ = validate(trace)
    bursts = Case(case.ring, tuple(bursts)).bursts
    require(sum(bursts) == len(tx), "reference burst lengths must cover the full TX")
    expected = Counter(accumulate(bursts))
    observed = Counter(event["at"] for event in trace["events"] if event["irq"] == "IDLE")
    drift = (captured_drift(trace["events"]) if "captured_result" in trace else None)
    return {"tx": len(tx), "rx": trace["result"]["received"], "bytes": trace["result"]["kind"],
            "expected": len(bursts), "observed": sum(observed.values()),
            "missing": sorted((expected - observed).elements()),
            "extra": sorted((observed - expected).elements()),
            "capture_drift": drift}


def status(report):
    if report["capture_drift"] is not None:
        return 3
    return int(bool(report["missing"] or report["extra"] or report["bytes"] != "pass"))
