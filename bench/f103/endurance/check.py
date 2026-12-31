"""Audit one serial-open interval including all 16-bit sequence wraps."""
import argparse
import hashlib
import json
from pathlib import Path
import re
import statistics

from ..stream.check import (CONFIG, CLOCK, _log, _reference_hash, _report,
                            _unique_fields, require)
from .capture import IMAGE, BLOCK, BAUD, ROUNDS, config

DATA = Path(__file__).resolve().parent/"data"


def _progress(raw, frames, blocks):
    """Accept periodic progress only inside the running receiver interval."""
    lines = raw.decode("utf-8-sig").splitlines()
    ready = lines.index("STREAM_READY")
    stop = next((i for i, line in enumerate(lines) if i > ready and
                 line.lower().startswith("xpsr:")), None)
    require(stop is not None, "missing SRAM stop")
    seen = []
    for i, line in enumerate(lines):
        if line.strip().lower().startswith("rx="):
            m = re.fullmatch(r"RX=(0|[1-9]\d*)", line)
            require(m and ready < i < stop, "invalid progress line or position")
            seen.append(int(m[1]))
    # One sample every 100 polls (~11 s). At 1 MBd a 2 MiB block
    # requires at least ~21 s. Reject missing starts and large holes.
    limit = BLOCK // 32
    require(len(seen) >= blocks and seen[0] == 0 and 0 <= frames-seen[-1] <= limit
            and all(0 < b-a <= limit for a,b in zip(seen,seen[1:])),
            "missing or stalled progress")
    return seen


def check_case(path):
    folder = Path(path)
    require(folder.name in ("endurance-2","endurance-80"), "unknown endurance run")
    blocks = int(folder.name.split("-")[1])
    name, cfg = config(blocks)
    require({f.name for f in folder.iterdir()} == {
        "config.bin", "report.bin", "firmware.bin", "readback.bin", "run.log", "host.json"
    }, "endurance file list")
    image = (folder/"firmware.bin").read_bytes()
    require(hashlib.sha256(image).hexdigest() == IMAGE and
            image == (folder/"readback.bin").read_bytes(), "unexpected endurance image")
    require(cfg == (folder/"config.bin").read_bytes(), "endurance configuration")
    report = (folder/"report.bin").read_bytes()
    row = _report(CONFIG.unpack(cfg), report)
    raw = (folder/"run.log").read_bytes()
    volts, _ = _log(raw, name, cfg, report, True)
    require(b"RX_FAILED" not in raw, "receiver aborted")
    seen = _progress(raw, row["frames"], blocks)
    # Recreate exactly one cycle using the independent COBS implementation.
    # The same immutable 2 MiB buffer is sent on every iteration of one open port.
    receipt = json.loads((folder/"host.json").read_bytes(), object_pairs_hook=_unique_fields)
    require(isinstance(receipt,dict) and receipt.get("host_complete") is True
            and receipt.get("board_verified") is False and receipt.get("backend")=="powershell"
            and isinstance(receipt.get("port"),str) and receipt["port"]!="COM1"
            and re.fullmatch(r"COM[1-9][0-9]{0,3}",receipt["port"]), "host connection")
    require(receipt.get("block_sha256") == _reference_hash(BLOCK), "wire block hash")
    require(all(type(receipt.get(k)) is int for k in ("baud","written","blocks","elapsed_ms"))
            and receipt["baud"] == BAUD and receipt["blocks"] == blocks
            and receipt["written"] == row["bytes"] == blocks*BLOCK, "host totals")
    points = receipt.get("milestones")
    require(isinstance(points,list) and len(points)==blocks, "missing milestones")
    prior, durations = 0, []
    for i, point in enumerate(points,1):
        require(isinstance(point,list) and len(point)==2 and all(type(x) is int for x in point)
                and point[0]==i*BLOCK and point[1]>prior, "invalid write milestone")
        durations.append(point[1]-prior)
        prior=point[1]
    wall = receipt["elapsed_ms"]
    # Half a 32-bit DWT revolution is ~33.55 s at 64 MHz. Keep the
    # tolerance below that so a missing or extra wrap cannot be hidden.
    tolerance = min(32.0, 0.04*row["elapsed_s"] + 1)
    require(0 <= wall-prior <= 25000 and min(durations) > 19000
            and abs(prior/1000-row["elapsed_s"]) < tolerance,
            "write duration vs DWT")
    if blocks == 80:
        require(prior >= 1800000 and row["cycles"] >= CLOCK*1800, "below 30 minutes")
    return dict(row, case=name, blocks=blocks, volts=volts, milestones=points,
                progress=seen, host_ms=wall, write_ms=prior, wraps=blocks-1,
                median_block_ms=statistics.median(durations))


def check_archive(path=DATA):
    root = Path(path)
    names = [config(n)[0] for n in ROUNDS]
    require({p.name for p in root.iterdir()} == set(names), "incomplete endurance archive")
    return [check_case(root/name) for name in names]


if __name__ == "__main__":
    cli=argparse.ArgumentParser(description=__doc__)
    cli.add_argument("path", type=Path, nargs="?", default=DATA)
    cli.add_argument("--case", action="store_true")
    args=cli.parse_args()
    for r in ([check_case(args.path)] if args.case else check_archive(args.path)):
        print(f"PASS {r['case']}  {r['bytes']:,} B  {r['frames']:,} frames  "
              f"{r['elapsed_s']:.4f} s  {r['bytes_per_s']:.2f} B/s  "
              f"{r['wraps']} sequence wraps  {r['peak_slots']}/512")
