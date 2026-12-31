"""Replay the external UART matrix from disk, without a probe or serial port."""
import argparse
import json
from pathlib import Path
import re

from ..stream.check import check_case, require


DATA = Path(__file__).resolve().parent / "data"
BAUDS = (115200, 250000, 500000, 1000000)
# Three baseline runs per rate. Only the fastest rate repeats the long run.
CASES = tuple(f"external-{baud}-{size}-0-r{run}"
              for size in (32768, 1048576)
              for baud in BAUDS
              for run in ((1, 2, 3) if size == 32768 or baud == 1000000 else (1,)))


def check_archive(path=DATA):
    """Require all repeats, the same host transport and distinct timing records."""
    root = Path(path)
    require(root.is_dir(), "missing external archive")
    mismatch = {p.name for p in root.iterdir()} ^ set(CASES)
    require(not mismatch, f"missing or unexpected sessions: {sorted(mismatch)}")
    rows, probe_times, board_times = [], set(), set()
    transport = None
    for name in CASES:
        folder = root / name
        row = check_case(folder)
        host = json.loads((folder / "host.json").read_bytes())
        link = host["port"], host["backend"]
        if transport is None:
            transport = link
        require(transport == link, f"{name}: host transport changed")
        # Equal-length runs intentionally send identical bytes. Compare independent
        # clocks, not the payload hash or the coarsely rounded host write duration.
        log = (folder / "run.log").read_bytes()
        probe = tuple(map(float, re.findall(rb"bytes\s+in\s+([0-9.]+)s\b", log, re.I)))
        board = row["first_irq_latency"], row["cycles"], row["min_dt"], row["max_dt"]
        require(len(probe) == 6 and probe not in probe_times,
                f"{name}: repeated or missing probe times")
        require(board not in board_times, f"{name}: repeated DWT measurements")
        probe_times.add(probe)
        board_times.add(board)
        rows.append(row)
    return rows


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("folder", type=Path, nargs="?", default=DATA)
    args = p.parse_args()
    try:
        rows = check_archive(args.folder)
    except (ValueError, OSError) as exc:
        p.exit(1, f"FAIL {exc}\n")
    for row in rows:
        print(f"PASS {row['case']}  {row['frames']} frames  {row['bytes_per_s']:.1f} B/s")
    print(f"{len(rows)} external captures, {sum(r['bytes'] for r in rows)} B, "
          f"{sum(r['frames'] for r in rows)} frames")


if __name__ == "__main__":
    main()
