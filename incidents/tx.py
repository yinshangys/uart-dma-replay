"""Check one TX free-space observation across a single, lossless DMA handoff."""
from engine import integer, require

SCHEMA = "uart-dma/tx-space/v1"


def _state(data, capacity):
    require(type(data) is dict and data.keys() == {"head", "tail", "remaining"},
            "expected head, tail and remaining")
    head, tail, remaining = (data[k] for k in ("head", "tail", "remaining"))
    require(all(integer(v, 0, capacity - 1) for v in (head, tail, remaining)),
            "index or DMA count outside ring")
    require(tail == 0 or remaining <= tail, "active DMA block crosses ring boundary")
    waiting = (head - tail) % capacity
    require(waiting + remaining < capacity, "overcommitted TX ring")
    return head, tail, remaining, waiting


def inspect(data):
    """Assume one reserved slot and a tail advanced when DMA is *scheduled*.

    Two coherent snapshots must describe the same outstanding bytes. This
    contract does not cover simultaneous enqueues or hardware draining.
    """
    require(type(data) is dict and data.keys() ==
            {"schema", "capacity", "before", "after", "reported"} and data["schema"] == SCHEMA,
            "expected a uart-dma/tx-space/v1 observation")
    n = data["capacity"]
    require(integer(n, 2, 65535), "capacity must be 2..65535")
    require(integer(data["reported"], 0, 0xffffffff), "expected uint32 reported free space")
    h, t, r, waiting = _state(data["before"], n)
    head, tail, active, left = _state(data["after"], n)
    require(head == h and waiting + r == left + active, "outstanding TX bytes changed")
    if t != tail:
        require(r == 0 and active <= n - t and active == (tail - t) % n,
                "expected one contiguous DMA handoff")
    expected = n - 1 - waiting - r
    reported = data["reported"]
    return {"waiting": waiting, "active": r, "handed_off": active - r,
            "expected": expected, "reported": reported, "delta": reported - expected,
            "false_full": reported == 0 and expected > 0, "match": reported == expected}
