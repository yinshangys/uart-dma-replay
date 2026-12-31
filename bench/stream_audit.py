"""Independent offline audit of STM32F407 continuous-DMA SRAM reports.

python bench/stream_audit.py                     # full archived triples
python bench/stream_audit.py path/to/capture.bin # one or more explicit runs

Only the Python standard library is used. The checker computes absolute
progress from BOTH DMA counts, then slices the known TX stream at that
progress. It does not reconstruct TX progress from the number of callbacks
or infer delivered data from totals. No build tools or probe are needed.
"""
import argparse
from collections import Counter, defaultdict, namedtuple
from pathlib import Path
import re
import struct
import sys


CLOCK = 16_000_000
RATES = {57_600, 115_200, 230_400, 460_800, 921_600, 1_000_000}
SIZE = 83_840
WORDS = struct.Struct("<32I")
EVENT = struct.Struct("<6I")
META = namedtuple("Meta", """
    n delay tx rx count start half release gate_rem gate_tx pending gate_flags
    idle sr uart_errors tx_flags tx_final rx_final rx_cr tx_cr cr1 cr3 brr
    max_copy joined first_tick first_rem first_flags first_copied first_tx ht tc
""")
HT, TC, IDLE = 1, 2, 4


def check(condition, detail):
    if not condition:
        raise ValueError(detail)


def fnv1a(payload):
    h = 2166136261
    for b in payload:
        h = ((h ^ b) * 16777619) & 0xffffffff
    return h


def matrix():
    for n in (20, 40, 80):
        h = n // 2
        for d in (0, 1, h-2, h-1, h, h+1, n-1, n, 2*n, 15, 30):
            yield n, d, 243
    yield 20, 0, 16383


def progress(m, rem, left):
    """Resolve laps using the normal TX DMA counter. On these recordings
    the shift register and DR put TX two bytes ahead until the tail.
    This is a consistency check on this rig, not a general USART rule.
    """
    check(0 <= left <= m.tx and 0 < rem <= m.n, "DMA count out of range")
    sent = m.tx - left
    lead = (sent + rem) % m.n
    check(lead <= sent and (lead == 2 if left else lead <= 2),
          "incompatible TX and RX counters")
    return sent - lead


def flags_between(before, after, half):
    # Crossing several boundaries before service coalesces sticky flags.
    pending = 0
    for edge in range(before // half + 1, after // half + 1):
        pending |= HT if edge & 1 else TC
    return pending


def trial(row, expected, brr, previous):
    m = META(*WORDS.unpack_from(row))
    n, d, size = expected
    h = n // 2
    frame = 10 * brr
    check((m.n, m.delay, m.tx) == expected, "unexpected test case")
    check(m.rx <= size, "excess output length")
    check((m.rx_cr, m.tx_cr, m.cr1, m.cr3, m.brr) ==
          (0x0801051f, 0x08000441, 0x201c, 0xc8, brr), "DMA or USART mode")
    check((m.tx_flags, m.tx_final, m.sr, m.uart_errors) ==
          (0x0c000000, 0, 0xd0, 0), "TX completion, IDLE or serial errors")
    check(m.rx_final == n - size % n, "final RX counter")
    check(m.pending == 1 << 26 and 0 < m.max_copy <= 4096, "NVIC or DWT")
    check(previous < m.start < m.half < m.release < m.first_tick < m.idle,
          "invalid DWT timestamps")
    # TE startup idle, 8N1 characters, then one IDLE frame. Allow polling,
    # ISR entry, and the last copy's possible overlap with the IDLE IRQ.
    check(abs(m.half-m.start-(h+1)*frame) <= 512, "first half timing")
    check(0 <= m.release-m.half-d*frame <= 512, "masked time")
    check(0 < m.first_tick-m.release <= 512, "IRQ entry timing")
    check(abs(m.idle-m.start-(size+2)*frame) <= 512 + m.max_copy, "line duration")
    gate = progress(m, m.gate_rem, m.gate_tx)
    first = progress(m, m.first_rem, m.first_tx)
    check(gate == h+d and gate == first, "delay or first DMA position")
    check(m.gate_flags == flags_between(0, gate, h) << 20,
          "missing or unexpected DMA flags at release")
    check(m.first_copied == first % n and m.first_flags == m.gate_flags >> 20,
          "first sample summary")

    block = 256 if size == 243 else 16384
    tx = bytes((19 + 73*i + 13*(i//256)) % 256 for i in range(size))
    check(row[128:128+block] == tx.ljust(block, b"\0"), "TX data")
    out = row[128+block:128+block+m.rx]
    check(not any(row[128+block+m.rx:128+2*block]), "nonempty RX padding")
    # Last write into each physical slot, independent of the firmware cursor.
    ring = bytes(tx[size-1-(size-1-k) % n] for k in range(n))
    check(row[128+2*block:256+2*block] == ring.ljust(128, b"\0"),
          "final DMA ring or padding")
    if size != 243:
        # This row stores the complete data and summary, no per-event log.
        check((m.ht, m.tc, m.joined, m.count) == (819, 819, 0, 1639),
              "long stream IRQ totals")
        check(out == tx, "long stream mismatch")
        return m.idle, Counter(long_runs=1, long_bytes=size, long_irqs=m.count)

    check(2 <= m.count <= 32, "invalid event count")
    check(not any(row[768+m.count*EVENT.size:]), "unused event slots")
    before = used = ht = tc = both = peak = 0
    finish = m.release
    for j in range(m.count):
        tick, flags, rem, left, copied, cycles = EVENT.unpack_from(row, 768+j*EVENT.size)
        at = progress(m, rem, left)
        label = "event %d " % j
        if j == 0:
            check((tick, flags, rem, left, copied) ==
                  (m.first_tick, m.first_flags, m.first_rem, m.first_tx, m.first_copied),
                  label + "first observation")
        check(finish < tick and 0 < cycles <= 4096, label + "DWT interval")
        finish = tick + cycles
        peak = max(peak, cycles)
        if j == m.count-1:
            check(flags == IDLE and 0 < tick-m.idle <= 512 and at == size and left == 0,
                  label + "tail")
        else:
            check(before < at <= size and tick < m.idle, label + "progress")
            check(flags in (HT, TC, HT | TC) and flags == flags_between(before, at, h),
                  label + "HT/TC flags")
            check(abs(tick-m.start-(at+1)*frame) <= frame+512, label + "character time")
            ht += bool(flags & HT)
            tc += bool(flags & TC)
            both += flags == (HT | TC)
        # A lap invisible to a modulo pointer removes a complete prefix from
        # this interval. Compare every emitted byte to its absolute TX index.
        check(copied == (at-before) % n, label + "handoff length")
        check(out[used:used+copied] == tx[at-copied:at], label + "handoff bytes")
        used += copied
        before = at
    check((ht, tc, both, peak, used) == (m.ht, m.tc, m.joined, m.max_copy, m.rx),
          "IRQ totals or peak duration")
    lost = size - used
    check(lost == (first // n) * n and out == tx[lost:], "unexpected loss pattern")
    return finish, Counter(short_runs=1, short_bytes=size, short_rx=used,
                           short_irqs=m.count, failed=int(out != tx),
                           lost_laps=lost//n, ambiguous=int(first == n),
                           overwritten=int(first > n))


def audit(raw):
    check(len(raw) == SIZE, "expected 83840 bytes")
    header = WORDS.unpack_from(raw)
    check(header[:6] == (0x41314455, 1, 2, 34, 0, CLOCK), "incomplete or invalid UD1A")
    brr, chip, baud, digest = header[6:10]
    check(chip & 0xfff == 0x413 and chip >> 16 != 0xfeed, "unexpected chip marker")
    check(baud in RATES and 16 <= brr <= 65535 and brr == (CLOCK+baud//2)//baud,
          "invalid baud or divider")
    check(header[10:16] == (2, 1, 1, 7, 1, SIZE) and not any(header[16:]),
          "PB6 mode, DWT, size or reserved words")
    check(fnv1a(raw[128:]) == digest, "FNV-1a checksum")
    previous, counts = 0, Counter()
    for i, case in enumerate(matrix()):
        start = 128 + 1536*i
        row = raw[start:start+1536] if i < 33 else raw[start:]
        try:
            previous, item = trial(row, case, brr, previous)
        except ValueError as exc:
            raise ValueError(f"row {i} {case}: {exc}") from exc
        counts.update(item)
    return baud, counts


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("files", type=Path, nargs="*")
    args = parser.parse_args()
    directory = Path(__file__).resolve().parent / "stream_data"
    paths = args.files or sorted(directory.glob("*-r*.bin"))
    if not paths:
        parser.error("no *-r*.bin captures")
    totals = Counter()
    runs = defaultdict(set)
    seen = set()
    try:
        for path in paths:
            check(path.resolve() not in seen, f"repeated input path {path}")
            seen.add(path.resolve())
            with path.open("rb") as f:
                baud, counts = audit(f.read(SIZE+1))
            if not args.files:
                match = re.fullmatch(rf"{baud}-r([123])\.bin", path.name)
                check(match, f"unexpected archive name {path.name}")
                runs[baud].add(int(match.group(1)))
            totals.update(counts)
        if not args.files:
            path = directory
            for baud in sorted(RATES):
                missing = {1, 2, 3} - runs[baud]
                check(not missing, f"{baud} missing repeats {sorted(missing)}")
            print(f"{len(runs)} baud settings, 3 runs each. Totals include repeats.")
    except (ValueError, OSError) as exc:
        print(f"FAIL near {path}: {exc}", file=sys.stderr)
        return 1
    print(f"OK {len(paths)} files | short runs {totals['short_runs']}, "
          f"TX {totals['short_bytes']}, RX {totals['short_rx']}, IRQs {totals['short_irqs']}")
    print(f"Short mismatches {totals['failed']} | first sample exactly one lap "
          f"{totals['ambiguous']}, past one lap {totals['overwritten']}, "
          f"total laps missed {totals['lost_laps']}")
    print(f"Long controls {totals['long_runs']} | {totals['long_bytes']} bytes match, "
          f"{totals['long_irqs']} IRQs")
    return 0


if __name__ == "__main__":
    sys.exit(main())
