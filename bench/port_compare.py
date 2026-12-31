"""Read-only comparison of the archived first-period overload and the complete run.

A state-3 report has no final FNV, retire snapshot or per-byte RX dump.
Its partial counters describe a failure, never an accepted continuous run.
"""
import argparse
import csv
from pathlib import Path
import struct
import sys

if __name__ == "__main__" and not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import rtos
from bench.openocd import verify_log
from bench.soak_decode import HALF, MAGIC, RUNS, SR_ALLOWED, WIRE, decode, reference
from engine import require

DATA = Path(__file__).resolve().parent / "rtos"
BAUD = 1000000
CYCLES_PER_WIRE_BYTE = 160


def verify_before(blob):
    """Check the known overload signature, without asserting data integrity.

    The manifest and paired log establish the exact archived file identity.
    The partial record cannot reconstruct individual rejected burst lengths.
    """
    require(len(blob) == rtos.SIZE, "wrong partial report size")
    h = struct.unpack_from("<32I", blob)
    require(h[:8] == (MAGIC["port"], 1, 3, 1, 9, 16000000, BAUD, 16),
            "expected port failure after period 0 (EVENTS)")
    require(h[8] & 0xfff == 0x413 and h[9:14] == (rtos.SIZE, 128, 1024, 0, 0)
            and h[14] > 0 and h[15] == 0, "partial header or completion data")
    require(h[16:24] == (96, 96, 4, 80, 1000, 0xb0200, 2, 7)
            and h[24:] == (0, 0, 0, 1, 1, 0, 0, 0), "partial RTOS, stack or pin state")
    tx, wire_digest, app_digest = reference()
    first = 128 + WIRE
    require(blob[128:first] == tx, "partial TX differs from test vector")
    s = struct.unpack_from("<16I", blob, first)
    end = first + RUNS*64
    m = struct.unpack_from("<16I", blob, end)
    require(not any(blob[first+64:end]) and not any(blob[end+64:]), "unexpected later record or padding")
    # Failure occurs before retire(), with only start, CR3, total and
    # mismatches populated. bad includes byte and application discrepancies.
    require(m[0] > 0 and h[14]*16000 <= m[0]+16000 and
            m[1:] == (0, 0, 0, 0, 0xc8, 0, 0, 0, 0, 0, WIRE, 0, 0, 0, s[6]),
            "partial totals or retire state")
    require(s[0] == 0 and s[2] == WIRE and 0 < s[3] < 1019 and
            s[4] <= WIRE - 8*s[3] and s[5] <= s[3] and
            2 <= s[6] <= WIRE+s[3]+2 and
            s[7] not in (0, wire_digest) and s[8] not in (0, app_digest),
            "partial stream must show application and wire discrepancies")
    irqs, pops, peak, markers, alerts, refusals, sr = s[9:]
    require(peak == 512 and 0 < markers <= refusals < irqs and not alerts and not (sr & ~SR_ALLOWED),
            "expected saturated FIFO without DMA window or UART faults")
    # No other producer, no initial data, no markers synthesized by tasks.
    # An IRQ with a valid boundary advances 1..127 B, not exactly 64 B.
    require(pops*peak >= WIRE and pops <= irqs-refusals and
            irqs*HALF+HALF-1 >= WIRE+refusals and
            irqs*HALF <= WIRE+peak+refusals*(2*HALF-1), "partial queue progress")
    elapsed = s[1]-m[0]
    require(elapsed > WIRE*CYCLES_PER_WIRE_BYTE and
            abs(elapsed-irqs*HALF*CYCLES_PER_WIRE_BYTE) < 80*CYCLES_PER_WIRE_BYTE,
            "partial IRQ count vs elapsed wire time")
    return dict(path="port_before", baud=BAUD, state=h[2], error=h[4], periods=h[3],
                bytes=s[2], frames=s[3], rejected_blocks=s[4], markers=markers, alerts=alerts,
                refusals=refusals, peak_slots=peak, irq=irqs, reads=pops, mismatch_events=s[6],
                elapsed_us=elapsed/16, cycles_per_byte=elapsed/WIRE, raw_hash=s[7], frame_hash=s[8])


def _paired(folder):
    """Require the complete one-rate evidence set even for the failed image."""
    key = str(BAUD)
    with (folder/"sessions.csv").open(encoding="utf8", newline="") as stream:
        rows = list(csv.DictReader(stream))
    require(len(rows) == 1 and rows[0].get("session") == key and
            all([p.stem for p in folder.glob("*."+ext)] == [key] for ext in ("elf", "bin", "log")),
            f"{folder.name}: incomplete pairing")
    row = rows[0]
    raw, _ = rtos.load_image(folder/(key+".elf"))
    blob = (folder/(key+".bin")).read_bytes()
    log = (folder/(key+".log")).read_bytes()
    require(str(len(raw)) == row.get("bytes") and rtos.sha(raw) == row.get("image_and_sram_sha256")
            and rtos.sha(blob) == row.get("capture_sha256") and rtos.sha(log) == row.get("log_sha256")
            and row.get("probe_V"), f"{folder.name}: archived evidence differs")
    verify_log(log, blob, len(raw), probe_v=row["probe_V"], session=folder.name)
    return blob


def compare(directory=DATA):
    """Use the strict full-run decoder exclusively for the optimized port."""
    before = verify_before(_paired(directory/"port_before"))
    after = decode(_paired(directory/"port"), BAUD, kind="port")
    return before, after


def main(argv=None):
    argparse.ArgumentParser(description=__doc__).parse_args(argv)
    before, after = compare()
    print("1 MBd | 160 DWT cycles per wire byte | both image, capture and log sets verified")
    print(f"Before | archived failure confirmed (state=3, EVENTS), only 1/{RUNS} periods. "
          f"{before['bytes']} B consumed, {before['frames']} frames reported, "
          f"{before['refusals']} FIFO refusals, peak {before['peak_slots']}/512 slots, "
          f"{before['cycles_per_byte']:.2f} elapsed cycles/consumed byte.")
    print("No final FNV. Refusals count blocks. Mismatch events are not lost-byte counts.")
    print(f"After | {len(after)}/{RUNS} complete periods, {sum(r['bytes'] for r in after)} B checked, "
          f"{sum(r['frames'] for r in after)} valid frames, 0 FIFO refusals, "
          f"peak {max(r['peak_slots'] for r in after)}/512 slots, "
          f"{sum(r['recovered'] for r in after)} protocol recoveries.")
    print("Elapsed cycles include waiting and interrupt handling. They do not measure CPU utilization.")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (OSError, ValueError, csv.Error, struct.error) as exc:
        sys.exit(f"Evidence check failed | {exc}")
