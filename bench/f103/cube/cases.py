"""Preregistered matrix. Both receiver paths run in the very same ELF."""
from dataclasses import replace
from functools import reduce, lru_cache
from operator import xor
from struct import pack

from ..idle.vectors import Vector, vector, frame, RATES

PATHS = ("checked", "cursor")
FUNCTIONAL = ("tail30", "edge63", "edge64", "edge65", "edge127", "edge128", "edge129",
              "split", "random17", "clean", "damaged")
TRIALS = 3


@lru_cache(maxsize=1)
def stream():
    valid = tuple((i, 24) for i in range(1024))
    wire = b"".join(frame(i, size) for i, size in valid)
    return Vector("stream32k", 1000000, 1, wire, (len(wire),), valid, 0, 1)


def case(path, name, baud, run=1):
    if path not in PATHS or baud not in RATES or type(run) is not int:
        raise ValueError("bad receiver, baud or run")
    if name == "stream32k" and 1 <= run <= TRIALS:
        v = replace(stream(), baud=baud, run=run)
    elif name in FUNCTIONAL and run == 1:
        v = vector(name, baud)
    else:
        raise ValueError("unknown test vector or repetition")
    mode = v.mode + (4 if path == "cursor" else 0)
    words = [0x2331f103, mode, baud, len(v.wire), (64000000+baud//2)//baud, len(v.valid), run]
    return f"{path}-{v.case}", (v, pack("<8I", *words, reduce(xor, words)))


def _matrix():
    for baud in RATES:
        for i, name in enumerate(FUNCTIONAL):
            for which in PATHS[::1 if i % 2 == 0 else -1]:
                yield case(which, name, baud)
        for run in range(1, TRIALS+1):
            for which in PATHS[::1 if run%2 else -1]:
                yield case(which, "stream32k", baud, run)


MATRIX = dict(_matrix())


def _holds():
    for baud in RATES:
        for run in range(1, TRIALS+1):
            for which in PATHS[::1 if run%2 else -1]:
                v, _ = MATRIX[f"{which}-clean-{baud}-r1"]
                # First 160 bytes overwrite 32 unread bytes. All eight frames
                # sent are valid, including the fifth frame that wraps the ring.
                v = replace(v, name="hold", chunks=(160, 96), pause_ms=120, run=run)
                words = [0x2331f103, 5 if which == "cursor" else 1,
                         baud, 256, (64000000+baud//2)//baud, 8, run]
                yield f"{which}-{v.case}", (v, pack("<8I", *words, reduce(xor, words)))


HOLDS = dict(_holds())
ALL = {**MATRIX, **HOLDS}
