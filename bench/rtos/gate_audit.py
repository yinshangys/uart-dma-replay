"""Replay UDR2 evidence from gate/, monitor/ (--monitor), or explicit files of either type."""
import argparse
from collections import Counter, namedtuple
from pathlib import Path
from struct import Struct
import sys


SIZE, N, RING, MASK = 97928, 1027, 128, 0xffffffff
RATES = (115200, 460800, 1000000)
MONITOR_RATES = (230400, 500000, 921600)
QUARTERS = (0, 4, 64, 128, 192, 240, 244, 248, 249, 250, 251, 252, 253, 254, 255, 256, 260, 320)
TX = bytes((19 + 73*i + 13*(i//256)) % 256 for i in range(16387))
WORDS, IRQ, READ = map(Struct, ("<32I", "<5I", "<3I"))
Meta = namedtuple("Meta", """
    cap delay length rx count reads start idle busy_begin busy_end wake_count peak
    dropped sr dma final_rx final_tx duration finished mismatch first cr1 cr3 tx_cr
    rx_cr brr first_irq last_read first_read tick_start tick_end first_drop
""")


def check(ok, message):
    if not ok:
        raise ValueError(message)


def position(rem, left, elapsed, frame):
    """Locate RX using the non-circular TX transfer, independently of HT/TC flags."""
    check(rem <= RING and left <= N, "DMA counter range")
    sent = N-left
    # The shifter and data register can hold two bytes. The separate TXLEFT
    # load can see a further byte start after the RX NDTR load.
    lead = (sent+rem) % RING
    at = sent-lead
    check(at >= 0 and sent in (min(at+2, N), min(at+3, N)), "TXLEFT vs NDTR")
    skew = elapsed-(at+1)*frame  # one initial idle frame on transmitter enable
    check(-32 <= skew < 2*frame, "DMA wire time")
    if lead == 3:
        check(skew >= frame-64, "TX advance too early for split counter reads")
    return at


def replay(m, irqs, reads, positions, frame):
    """Merge task and IRQ times. A pop may be interrupted before either atomic access."""
    pending = None
    snapshot = False
    depth = peak = refused = lost = prior = delivered = signals = 0
    first_drop = MASK
    accepted = bytearray()
    i = 0
    last_sample = 0
    for tick, pair, got in reads:
        previous_irq_count = i
        while i < len(irqs) and irqs[i][0] < tick:
            packed = irqs[i][4]
            take, after = packed & 65535, packed >> 16
            at = positions[i]
            size = (at-prior) % RING
            lost += at-prior-size
            prior = at
            # Producer depth reveals whether the last pop has published its
            # release. Only a complete pop may be deducted.
            if after-take != depth:
                check(pending is not None and snapshot and after-take == depth-pending,
                      "FIFO release order")
                depth -= pending
                pending = None
            check(take == (size if depth+size <= m.cap else 0), "FIFO admission")
            if take:
                accepted.extend(TX[at-size:at])
            elif size:
                first_drop = min(first_drop, at-size)
                refused += size
            depth = after
            peak = max(peak, depth)
            if pending == depth:
                snapshot = True
            i += 1
        check(i and (i == len(irqs) or tick != irqs[i][0]), "read outside IRQ interval")
        if pending is not None:
            check(snapshot, "impossible FIFO snapshot")
            depth -= pending
        pending, snapshot = got, got == depth
        delivered += got
        rem, wakes = pair & 65535, pair >> 16
        signals += wakes
        check(rem <= RING and wakes and previous_irq_count <= signals <= i, "read notifications")
        lo = max(last_sample, positions[i-1])
        hi = positions[i] if i < len(irqs) else N
        last_sample = lo + (-rem-lo) % RING
        check(last_sample <= hi, "read NDTR outside adjacent IRQ samples")
        skew = tick-m.start-(last_sample+1)*frame
        # A task can take a SysTick between the DWT and NDTR loads. Allow
        # one frame at most, capped at 256 cycles. The IRQ bounds still apply.
        check(skew >= -min(frame, 256) and (last_sample == N or skew < 2*frame), "task wire time")
    check(i == len(irqs) and pending == depth and signals in (i-1, i), "FIFO drain or final wake")
    check((peak, refused, first_drop) == (m.peak, m.dropped, m.first_drop), "FIFO counters")
    check(delivered == m.rx == len(accepted) and delivered+lost+refused == N,
          "delivery accounting")
    return accepted, lost


def monitor_stats(irqs, checked, valid, mismatch):
    """Rebuild the latched decision from flags and NDTR, then compare with raw bytes."""
    # IDLE has its own handler and must contribute no bit to either mask.
    count = len(irqs)-1
    check(checked == (1 << count)-1, "incomplete or extra monitor checks")
    prefix = 0
    for index, (_, flags, ndtr, _, _) in enumerate(irqs[:-1]):
        # Starting from zero, the i-th observed DMA event must be the
        # i-th boundary in sequence and still in the corresponding half.
        expected_half = (index+1) % 2
        if flags != 1+index%2 or ((-ndtr) % RING)//(RING//2) != expected_half:
            break  # fault stays latched until the next trial
        prefix += 1
    check(valid == (1 << prefix)-1, "monitor valid mask disagrees with IRQ evidence or latch")
    reject = valid != checked
    return Counter(monitored=1, checks=count, valid=prefix,
                   hit=int(reject and mismatch), correct_pass=int(not reject and not mismatch),
                   false_alarm=int(reject and not mismatch), missed=int(not reject and mismatch))


def trial(data, q, brr, start_tick, start_cycle, monitor=False):
    m = Meta(*WORDS.unpack_from(data))
    check((m.cap, m.delay, m.length, m.busy_begin, m.busy_end) == (512, 0, N, 0, 0),
          "wrong workload")
    check(m.count in (16, 17) and 1 <= m.reads <= m.count == m.wake_count and m.rx <= N,
          "trial counts")
    check((m.sr, m.dma, m.final_rx, m.final_tx, m.finished) == (208, 0xc000000, 125, 0, 1),
          "DMA or UART tail")
    check((m.cr1, m.cr3, m.tx_cr, m.rx_cr, m.brr) == (0x201c, 0xc8, 0x8000441, 0x801051f, brr),
          "peripheral setup")
    frame = brr*10
    check(m.start > start_cycle and m.duration == m.idle-m.start and
          abs(m.duration-(N+2)*frame) < 4096, "trial duration")
    check(start_tick <= m.tick_start <= m.tick_end and
          abs((m.tick_end-m.tick_start)*16000-m.duration) < 32000, "RTOS ticks")
    irq_end, read_end = 1156+20*m.count, 1496+12*m.reads
    irqs = list(IRQ.iter_unpack(data[1156:irq_end]))
    reads = list(READ.iter_unpack(data[1496:read_end]))
    actual = data[128:128+m.rx]
    check(not any(data[128+m.rx:1156]+data[irq_end:1496]+data[read_end:1712]+data[1760:]),
          "unused trial bytes")
    (quarters, edge, release, rem, left, status, pending, copied, pushed, systick,
     checked, valid) = Struct("<12I").unpack_from(data, 1712)
    check(quarters == q and systick < 16000 and pending == 1 << 26 and status in (1<<20, 3<<20),
          "gate setup or pending flags")
    check(abs(edge-m.start-65*frame) < 2*frame and
          0 < release-edge-q*frame//4 < 4096, "gate hold duration")
    gate_at = position(rem, left, release-m.start, frame)
    check(release < m.first_irq < copied < pushed < min(irqs[1][0], m.first_read),
          "gate / copy / push order")
    joined = irqs[0][1] == 3
    check([e[1] for e in irqs] == ([3] if joined else [1, 2])+[1, 2]*7+[4],
          "HT/TC/IDLE sequence")
    check(m.first_irq == irqs[0][0] and m.idle == irqs[-1][0] and
          m.first_read == reads[0][0] and m.last_read == reads[-1][0] >= m.idle,
          "trial endpoints")
    for rows in (irqs, reads):
        check(all(a[0] < b[0] for a, b in zip(rows, rows[1:])), "non-increasing timestamps")
    positions = []
    for i, (tick, flags, rem, left, packed) in enumerate(irqs):
        if flags == 4:
            check((rem, left) == (125, 0), "IDLE counters")
            at = N
        else:
            at = position(rem, left, tick-m.start, frame)
            if not i:
                # A lone HT can still sample NDTR after TC has occurred.
                check(64 <= gate_at <= at < 192 and (not joined or at >= 128), "first IRQ position")
                if status == 3 << 20:
                    check(joined and gate_at >= 127, "TC already pending at gate")
                else:
                    check(gate_at < 128, "missing TC at gate")
            else:
                boundary = 64*(i+1+joined)
                check(boundary <= at < boundary+64, "late DMA boundary")
        check(at <= N and (not positions or at >= positions[-1]), "backwards DMA sample")
        positions.append(at)
    expected, lost = replay(m, irqs, reads, positions, frame)
    check(actual == expected, "RX differs from reconstructed FIFO stream")
    bad = [i for i in range(N) if i >= len(actual) or actual[i] != TX[i]]
    check((m.mismatch, m.first) == (len(bad), bad[0] if bad else MASK), "first mismatch or count")
    stats = Counter(trials=1, exact=int(not bad), merged=int(joined), rx=m.rx,
                    split=int(not joined and positions[0] >= 128), lost=lost, dropped=m.dropped,
                    irqs=m.count, reads=m.reads, first_zero=int(m.first == 0))
    if monitor:
        stats.update(monitor_stats(irqs, checked, valid, bool(bad)))
    else:
        check(checked == valid == 0, "unexpected monitor masks in gate record")
    return stats, m.tick_end, m.last_read


def audit(raw):
    check(len(raw) == SIZE, "wrong UDR2 length")
    h = WORDS.unpack_from(raw)
    check(h[:6] == (0x32524455, 1, 2, 18, 0, 16000000), "incomplete UDR2")
    rate, brr, phase, monitor = h[6], h[7], h[30], h[31]
    check(monitor in (0, 1) and rate > 0 and brr == (16000000+rate//2)//rate, "mode or BRR")
    if monitor:
        check(rate in MONITOR_RATES and phase == 1, "monitor rate or phase")
    else:
        check(rate in RATES and phase in range(3), "gate rate or phase")
    check(h[8] & 4095 == 0x413 and h[9:12] == (SIZE, 0, 0) and not h[13],
          "device or run mode")
    check(h[16:24] == (96, 96, 4, 80, 1000, 0xb0200, 2, 7) and
          all(0 < w <= 256 for w in h[24:27]) and h[27:29] == (1, 1), "kernel or pin configuration")
    digest = 2166136261
    for byte in raw[128:]:
        digest = ((digest ^ byte)*16777619) & MASK
    check(digest == h[12], "payload checksum")
    check(raw[32384:48771] == TX and not any(raw[48771:]), "TX pattern or unused long records")
    stats = Counter(files=1)
    tick, cycle = h[14], 0
    for index, q in enumerate(QUARTERS):
        a = 128 + 1792*index
        try:
            counts, tick, cycle = trial(raw[a:a+1792], q, brr, tick, cycle, monitor)
        except ValueError as exc:
            raise ValueError(f"trial {index}, delay {q}/4: {exc}") from exc
        stats.update(counts)
    check(tick <= h[15] and cycle < h[29], "report completion time")
    return rate, phase, stats


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--monitor", action="store_true", help="check the three monitored runs")
    parser.add_argument("files", nargs="*", type=Path)
    args = parser.parse_args()
    root = Path(__file__).resolve().parent / ("monitor" if args.monitor else "gate")
    rates, phases = (MONITOR_RATES, (1,)) if args.monitor else (RATES, range(3))
    archive = {root/f"{b}-p{p}.bin": (b, p) for b in rates for p in phases}
    totals = Counter()
    path = root
    try:
        if not args.files:
            check(set(root.glob("*.bin")) == set(archive), f"expected {len(archive)} UDR2 captures")
        for path in args.files or archive:
            with path.open("rb") as f:
                baud, phase, counts = audit(f.read(SIZE+1))
            if not args.files:
                check((baud, phase) == archive[path], "name disagrees with baud or phase")
            if args.monitor:
                check(counts["monitored"], "expected monitor evidence")
            totals.update(counts)
            alignment = ""
            if counts["monitored"]:
                aligned = counts["hit"] + counts["correct_pass"]
                alignment = f" | MCU vs bytes {aligned}/{counts['monitored']}"
            print(f"{baud:7} p{phase} | exact {counts['exact']}/18 | HT+TC {counts['merged']} | "
                  f"HT sampled after TC {counts['split']} | lost {counts['lost']} B{alignment}")
    except (OSError, ValueError) as exc:
        print(f"FAIL {path}: {exc}", file=sys.stderr)
        return 1
    print(f"Verified {totals['files']} files, {totals['trials']} trials, "
          f"{totals['irqs']} IRQs, {totals['reads']} reads. "
          f"Exact {totals['exact']}, first difference at byte 0 in {totals['first_zero']}. "
          f"HT+TC {totals['merged']}, HT sampled after TC {totals['split']}. "
          f"RX {totals['rx']}/{N*totals['trials']} B, cursor loss {totals['lost']} B, "
          f"FIFO drops {totals['dropped']} B.")
    if totals["monitored"]:
        aligned = totals["hit"] + totals["correct_pass"]
        print(f"MCU {totals['checks']} non-IDLE checks, {totals['valid']} valid. "
              f"Aligned with bytes {aligned}/{totals['monitored']} trials, "
              f"correct passes {totals['correct_pass']}, detected {totals['hit']}, "
              f"false alarms {totals['false_alarm']}, missed {totals['missed']}.")
        return int(aligned != totals["monitored"])
    return 0


if __name__ == "__main__":
    sys.exit(main())
