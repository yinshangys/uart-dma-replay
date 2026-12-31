"""Explain a Size cursor by following DMA slots, independently of byte values."""
from engine import BY_NAME, LIMIT, MAX_EVENTS, check_ring, integer, require


def trace_cursor(ring: int, tx: bytes, events: list[tuple[int, str, int]]) -> dict:
    """Model receiver.c on snapshots (absolute writes, IRQ name, reported Size).

    Copying is instantaneous at each snapshot. Equal write counts are legal.
    Offsets are zero-based and intervals half-open. Event numbers start at 1.
    A span has no TX range for zero-initialized slots not yet written. Its
    previous_event names the most recent delivery of the same TX offsets.
    No attempt is made to infer a write count, timestamp or hardware ordering.
    Runtime and space are linear in input bytes, events and emitted bytes.
    """
    check_ring(ring)
    require(isinstance(tx, bytes) and 1 <= len(tx) <= LIMIT, "invalid TX bytes or length")
    require(isinstance(events, (list, tuple)) and 1 <= len(events) <= MAX_EVENTS,
            "invalid event list or length")
    delivered = [0] * len(tx)
    rx = bytearray()
    steps = []
    cursor = written = repeated = unwritten = 0
    first_repeat = None

    for number, event in enumerate(events, 1):
        require(isinstance(event, (list, tuple)) and len(event) == 3, "invalid event")
        at, irq, pos = event
        require(integer(at, written, len(tx)) and isinstance(irq, str) and irq in BY_NAME
                and integer(pos, 0, ring), "invalid event bounds or order")
        written = at
        count = (pos - cursor) % ring
        require(len(rx) + count <= LIMIT, "RX trace exceeds 65535 bytes")
        spans = []
        repeat = 0
        for _ in range(count):
            # Latest offset strictly below at that maps to this physical slot.
            src = at - 1 - ((at - 1 - cursor) % ring)
            cursor = (cursor + 1) % ring
            dst = len(rx)
            previous = None
            if src < 0:
                unwritten += 1
                rx.append(0)
            else:
                previous = delivered[src] or None
                if previous is not None:
                    repeat += 1
                    if first_repeat is None:
                        first_repeat = dict(event=number, tx=src, rx=dst, previous_event=previous)
                delivered[src] = number
                rx.append(tx[src])

            last = spans[-1] if spans else None
            if (last and last["previous_event"] == previous and
                    (src < 0 if last["tx"] is None else last["tx"][1] == src)):
                last["rx"][1] += 1
                if src >= 0:
                    last["tx"][1] += 1
            else:
                spans.append(dict(rx=[dst, dst+1], tx=None if src < 0 else [src, src+1],
                                  previous_event=previous))
        repeated += repeat
        steps.append(dict(at=at, irq=irq, pos=pos, count=count, repeat=repeat, spans=spans))

    require(written == len(tx), "incomplete TX progress")
    missing_ranges = []
    for index, seen in enumerate(delivered):
        if not seen:
            if missing_ranges and missing_ranges[-1][1] == index:
                missing_ranges[-1][1] += 1
            else:
                missing_ranges.append([index, index+1])
    missing = delivered.count(0)
    return dict(rx=rx.hex(), unique=len(tx)-missing, repeated=repeated, missing=missing,
                unwritten=unwritten, missing_ranges=missing_ranges,
                first_repeat=first_repeat, steps=steps)
