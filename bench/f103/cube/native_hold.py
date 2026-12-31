"""Replay a supplied F103 DMA schedule through the actual C Cube adapter on the PC."""
import atexit
from functools import lru_cache
import json
import os
from pathlib import Path
import shlex
import subprocess
import tempfile

FW = Path(__file__).resolve().parents[3] / "firmware"
CUBE = FW / "integration"
MODEL = CUBE / "test"


@lru_cache(maxsize=1)
def _binary():
    """Compile only project-owned files. No SDK, hardware or trace-selected paths."""
    tmp = tempfile.TemporaryDirectory()
    atexit.register(tmp.cleanup)
    binary = Path(tmp.name) / ("hold.exe" if os.name == "nt" else "hold")
    cc = [s.strip('"') for s in shlex.split(os.environ.get("CC", "cc"), posix=os.name != "nt")]
    includes = [FW, CUBE, MODEL/"hal", MODEL/"os"]
    cmd = [*cc, "-std=c11", "-O2", "-Wall", "-Wextra", "-Werror", "-DSTM32F103xB",
           *("-I"+str(p) for p in includes), str(CUBE/"cube_rx.c"),
           str(MODEL/"model.c"), str(MODEL/"hold.c"), "-o", str(binary)]
    subprocess.run(cmd, cwd=tmp.name, check=True)
    return binary


def run(wire: bytes, events: list[tuple[int, str, int]]) -> dict:
    """Each tuple carries cumulative writes, event type and HAL Size.

    Validate Size for the modeled F1 event, then discard it. The checked
    receiver uses the live NDTR and pending DMA flags, never the Size cursor.
    The worker runs between distinct write counts, not between pending IRQs.
    """
    if not isinstance(wire, bytes) or len(wire) != 256:
        raise ValueError("expected 256 wire bytes")
    if not isinstance(events, (list, tuple)) or not 1 <= len(events) <= 8:
        raise ValueError("expected 1..8 callbacks")
    lines = [str(len(events)), wire.hex()]
    prev = 0
    for row in events:
        if not isinstance(row, (tuple, list)) or len(row) != 3:
            raise ValueError("invalid callback")
        at, kind, size = row
        if (type(at) is not int or not prev <= at <= len(wire) or
                kind not in ("HT", "TC", "IDLE") or type(size) is not int or
                size != {"HT": 64, "TC": 128, "IDLE": at % 128 or 128}[kind]):
            raise ValueError("inconsistent write count, callback or HAL Size")
        lines.append(f"{at} {kind[0]}")
        prev = at
    if prev != len(wire):
        raise ValueError("callback schedule ends before the final write")
    result = subprocess.run([str(_binary())], input="\n".join(lines)+"\n",
                            stdout=subprocess.PIPE, text=True, timeout=20)
    if result.returncode == 1:
        raise ValueError("missing or unexpected DMA boundary")
    result.check_returncode()
    return json.loads(result.stdout)
