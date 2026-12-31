"""Offline, independent verifier for UDR1 FreeRTOS captures.

The first 18 transfers are reconstructed from receipt times, both DMA counts,
and the salt-zero transmit pattern. For the later blocks only the last TX and
RX buffers are retained. Earlier long blocks have on-target summaries only.
"""
import argparse
from bisect import bisect_left
from collections import Counter, namedtuple
from itertools import accumulate
from pathlib import Path
from struct import Struct
import sys


WORDS, IRQ, READ, SEG = map(Struct, ("<32I", "<5I", "<3I", "<16I"))
SIZE, SHORT, LONG, MASK = 97928, 1027, 16387, 0xffffffff
TRIAL_BYTES = 1792
TX = 128 + 18*TRIAL_BYTES
RX = TX + LONG + 1
HISTORY = RX + LONG + 1
RATES = (115200, 460800, 1000000)
Meta = namedtuple("Meta", """
    cap delay length rx count reads start idle busy_begin busy_end wake_count peak
    dropped sr dma final_rx final_tx duration finished mismatch first cr1 cr3 tx_cr
    rx_cr brr first_irq last_read first_read tick_start tick_end first_drop
""")


def check(condition, message):
    if not condition:
        raise ValueError(message)


def pattern(n, block=0):
    return bytes((19 + 73*i + 13*(i//256) + 37*block) % 256 for i in range(n))


def checksum(payload):
    h = 2166136261
    for b in payload:
        h = ((h ^ b)*16777619) & MASK
    return h


def interval(duration, size, frame, start, end):
    # Initial TE idle and terminal IDLE, plus ISR entry and possible tail work.
    check(abs(duration - (size+2)*frame) < 10000, "wire duration")
    check(end >= start and abs((end-start)*16000-duration) <= 32000, "RTOS vs DWT clock")


def samples(m, events, reads, frame):
    check(m.first_irq == events[0][0] and m.idle == events[-1][0], "IRQ timestamps")
    check(m.first_read == reads[0][0] and m.last_read == reads[-1][0], "read timestamps")
    check(m.start < m.first_irq <= m.first_read <= m.last_read and m.last_read >= m.idle,
          "task scheduling order")
    if m.delay:
        check(m.first_irq < m.busy_begin < m.busy_end <= m.first_read, "busy interval")
        check(0 <= m.busy_end-m.busy_begin-m.delay*frame < 10000, "busy duration")
    else:
        check(m.busy_begin == m.busy_end == 0, "unexpected busy task")

    irq_ticks = [e[0] for e in events]
    positions = []
    for i, (tick, kind, rem, left, packed) in enumerate(events):
        check(tick > (irq_ticks[i-1] if i else m.start), "IRQ ordering")
        check(kind == (4 if i == 16 else 1+(i % 2)), "HT, TC or IDLE")
        check(0 <= rem <= 128 and left <= SHORT, "DMA counter")
        # A serviced DMA boundary may be late by less than half a ring.
        edge = (i+1)*64
        at = SHORT if kind == 4 else edge + (-rem-edge) % 128
        check(at <= SHORT and at % 128 == -rem % 128, "IRQ position")
        if at == SHORT:
            check(tick >= m.start + SHORT*frame, "early IRQ tail")
        if kind == 4:
            check(left == 0, "incomplete TX")
        else:
            check(at-edge < 64, "ambiguous IRQ")
            check(left == max(0, SHORT-at-2), "TX shift register and DR evidence")
            check(abs(tick-m.start-(at+1)*frame) < 2*frame, "IRQ wire time")
        positions.append(at)

    last, notified = 0, 0
    seen = bisect_left(irq_ticks, m.busy_end)
    sampled = []
    for tick, packed, got in reads:
        rem, signals = packed & 65535, packed >> 16
        check(0 <= rem <= 128 and signals > 0 and tick > last and tick not in irq_ticks, "task read")
        check(tick <= m.idle + 20000, "late tail")
        count = bisect_left(irq_ticks, tick)
        notified += signals
        # An interrupt can intervene between ulTaskNotifyTake and the log.
        check(seen <= notified <= count, "notification order")
        seen, last = count, tick
        lo = positions[count-1] if count else 0
        hi = positions[count] if count < len(positions) else SHORT
        possible = [k for k in range((-rem) % 128, SHORT+1, 128) if lo <= k <= hi]
        check(len(possible) == 1, "ambiguous task DMA position")
        at = possible[0]
        if at == SHORT:
            # Startup sends one idle frame. Discount it for sampling skew
            # and scheduling jitter. NDTR stays put after the last byte.
            check(tick >= m.start + SHORT*frame, "early tail sample")
        else:
            check(abs(tick-m.start-(at+1)*frame) < 2*frame, "read wire time")
        check(at >= (sampled[-1] if sampled else 0), "backwards DMA")
        sampled.append(at)
    # The final, nonblocking take may include a notification racing with IDLE.
    check(notified in (m.count, m.count-1) and m.wake_count == m.count, "notification sum")
    return positions, sampled


def replay_fifo(m, events, reads, positions, tx):
    """Validate atomic admissions and the consumer's all-available snapshot.

    A read's timestamp precedes the copy. Its read index is only published
    AFTER the copy. An interrupt in that interval still sees the old depth.
    Infer the published index from producer depth and require that it is a
    possible complete prefix of earlier pops. Check every pop byte separately.
    """
    times = [r[0] for r in reads]
    consumed = [0] + list(accumulate(r[2] for r in reads))
    accepted = bytearray()
    total = [0]
    prior = published = peak = dropped = 0
    first_drop = MASK
    for e, at in zip(events, positions):
        tick, packed = e[0], e[4]
        take, depth = packed & 65535, packed >> 16
        earlier = bisect_left(times, tick)
        released = len(accepted) + take - depth
        check(published <= released <= len(accepted) and
              released in consumed[max(0, earlier-1):earlier+1], "consumer release order")
        published = released
        chunk = tx[prior:at]
        expected = len(chunk) if len(accepted)-released+len(chunk) <= m.cap else 0
        check(take == expected and depth <= m.cap, "non-atomic admission or excess depth")
        if take:
            accepted.extend(chunk)
        elif chunk:
            dropped += len(chunk)
            first_drop = min(first_drop, prior)
        peak = max(peak, depth)
        prior = at
        total.append(len(accepted))
    check((peak, dropped, first_drop) == (m.peak, m.dropped, m.first_drop), "FIFO accounting")
    check(len(accepted)+dropped == SHORT and consumed[-1] == len(accepted), "FIFO conservation")

    irq_ticks = [e[0] for e in events]
    for i, (tick, _, got) in enumerate(reads):
        lo = bisect_left(irq_ticks, tick)
        hi = bisect_left(irq_ticks, times[i+1]) if i+1 < len(times) else len(events)
        check(consumed[i+1] in total[lo:hi+1], "impossible read snapshot")
    return bytes(accepted)


def trial(data, index, brr, third):
    m = Meta(*WORDS.unpack_from(data))
    cap, delay = (0, 128, third)[index % 3], (0, 32, 96, 224, 480, 736)[index//3]
    check((m.cap, m.delay, m.length, m.count, m.finished) == (cap, delay, SHORT, 17, 1),
          "unexpected test")
    check(m.rx <= SHORT and 1 <= m.reads <= 17, "invalid counts")
    check((m.sr, m.dma, m.final_rx, m.final_tx) == (0xd0, 0xc000000, 125, 0), "USART/DMA tail")
    check((m.cr1, m.cr3, m.tx_cr, m.rx_cr, m.brr) ==
          (0x201c, 0xc8, 0x8000441, 0x801051f, brr), "USART/DMA configuration")
    check(m.duration == m.idle-m.start, "DWT duration")
    interval(m.duration, SHORT, 10*brr, m.tick_start, m.tick_end)
    out = data[128:128+m.rx]
    events = list(IRQ.iter_unpack(data[1156:1496]))
    reads = list(READ.iter_unpack(data[1496:1496+m.reads*12]))
    check(not any(data[128+m.rx:1156] + data[1496+m.reads*12:]), "unused slots")
    positions, sampled = samples(m, events, reads, 10*brr)
    tx = pattern(SHORT)
    if cap:
        expected = replay_fifo(m, events, reads, positions, tx)
    else:
        check((m.peak, m.dropped, m.first_drop) == (0, 0, MASK) and
              not any(e[4] for e in events), "FIFO active during notification baseline")
        expected = bytearray()
        previous = 0
        for row, at in zip(reads, sampled):
            n = (at-previous) % 128
            check(row[2] == n, "notification cursor length")
            expected.extend(tx[at-n:at])
            previous = at
    check(out == expected, "RX byte sequence")
    bad = [i for i, b in enumerate(tx) if i >= len(out) or out[i] != b]
    check(m.mismatch == len(bad) and m.first == (bad[0] if bad else MASK), "mismatch evidence")
    return m, Counter(trials=1, tx=SHORT, rx=len(out), dropped=m.dropped,
                      irqs=m.count, reads=m.reads, **{f"diff{cap}": int(bool(bad))})


def segment(data, i, frame, previous):
    (rx, count, calls, peak, dropped, mismatch, duration, signals, busy, latency,
     flags, sr, rleft, tleft, start, end) = SEG.unpack_from(data, HISTORY+i*64)
    check((flags, sr, rleft, tleft) == (0xc000000, 0xd0, 125, 0), "DMA/USART status")
    check(count == signals == LONG//64+1 and 1 <= calls <= count, "notification accounting")
    check(rx + dropped == LONG and dropped <= mismatch <= LONG, "FIFO conservation or mismatch count")
    check(0 < peak <= min(rx, 512), "impossible FIFO peak")
    check(calls >= (rx+peak-1)//peak, "impossible pop count for recorded peak")
    check(not (dropped or mismatch), "long block lost or changed bytes")
    check(0 <= busy-224*frame < 10000 and 0 < latency-busy < 20000, "preemption timing")
    # Before the first pop all DMA boundaries already served must remain in the
    # FIFO. Each transfer ending in a complete half may itself run slightly late.
    lower = 64 * (1 + (latency//frame)//64)
    check(min(lower, 256) <= peak, "impossible initial FIFO depth")
    check(previous <= start, "tick order")
    interval(duration, LONG, frame, start, end)
    return end, count


def audit(data):
    check(len(data) == SIZE, "wrong length")
    h = WORDS.unpack_from(data)
    check(h[:6] == (0x31524455, 1, 2, 18, 0, 16000000), "incomplete or invalid UDR1")
    baud, brr, chip, size, loops, checked, digest, line, start, finish = h[6:16]
    check(baud in RATES and brr == (16000000+baud//2)//baud, "baud / BRR")
    check(chip & 0xfff == 0x413 and chip >> 16 != 0xfeed and size == SIZE, "chip / report")
    check(1 <= loops == checked <= 512 and not line, "unfinished long test")
    check(h[16:24] == (0x60, 0x60, 4, 0x50, 1000, 0xb0200, 2, 7), "IRQ / kernel / AF")
    check(all(0 < w <= 256 for w in h[24:27]) and h[27:29] == (1, 1), "stack / PB6")
    check(not any(h[30:]) and finish > start, "header padding / ticks")
    check(0 < ((h[29]-(finish-start)*16000) & MASK) < 4000000, "global DWT clock")
    check(checksum(data[128:]) == digest, "payload checksum")
    stats = Counter(files=1, long_runs=loops, long_bytes=loops*LONG, last_bytes=LONG)
    third = WORDS.unpack_from(data, 128+2*TRIAL_BYTES)[0]
    check(third in (512, 1024), "unsupported third queue capacity")
    previous, last = start, 0
    for i in range(18):
        a = 128+i*TRIAL_BYTES
        try:
            m, result = trial(data[a:a+TRIAL_BYTES], i, brr, third)
            check(previous <= m.tick_start and last < m.start, "trial ordering")
            previous, last = m.tick_end, m.last_read
            stats.update(result)
            if m.cap == 1024:
                stats.update({"extra_"+k: v for k, v in result.items()})
                stats["peak1024"] = max(stats["peak1024"], m.peak)
        except ValueError as exc:
            raise ValueError(f"trial {i}: {exc}") from exc
    last_tx = pattern(LONG, loops-1)
    check(data[TX:RX] == last_tx+b"\0", "last TX block or salt")
    check(data[RX:HISTORY] == last_tx+b"\0", "last RX block")
    for i in range(loops):
        try:
            previous, interrupts = segment(data, i, brr*10, previous)
            stats["long_irqs"] += interrupts
        except ValueError as exc:
            raise ValueError(f"segment {i}: {exc}") from exc
    # Firmware still compares 16,387 bytes between tick_end and finish.
    check(not any(data[HISTORY+loops*64:]) and previous <= finish <= previous+100,
          "unused segment slots / final tick")
    return baud, stats


def controls(raw):
    """Common 0 and 128 B cases, excluding timing and scheduling metadata."""
    result = []
    for i in range(18):
        if i % 3 != 2:
            start = 128+i*TRIAL_BYTES
            m = Meta(*WORDS.unpack_from(raw, start))
            result.append((m.dropped, m.first_drop, raw[start+128:start+128+m.rx]))
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("files", type=Path, nargs="*")
    args = parser.parse_args()
    root = Path(__file__).resolve().parent
    expected = {root/folder/f"{b}-r{r}.bin": (b, 1, cap)
                for folder, cap in (("captures", 512), ("capacity", 1024))
                for b in RATES for r in (1, 2, 3)}
    expected[root/"captures"/"1000000-soak.bin"] = (1000000, 512, 512)
    paths = args.files or list(expected)
    totals, extra = Counter(), Counter()
    seen, references = set(), {}
    path = root
    try:
        if not args.files:
            actual = {p for folder in ("captures", "capacity") for p in (root/folder).glob("*.bin")}
            delta = sorted(str(p.relative_to(root)) for p in actual ^ set(expected))
            check(not delta, f"archive difference {delta}")
        for path in paths:
            check(path.resolve() not in seen, "duplicate file")
            seen.add(path.resolve())
            with path.open("rb") as f:
                raw = f.read(SIZE+1)
            baud, counts = audit(raw)
            third = 1024 if counts["extra_trials"] else 512
            if not args.files:
                check(expected[path] == (baud, counts["long_runs"], third), "capture name vs settings")
            differences = "/".join(str(counts[f"diff{cap}"]) for cap in (0, 128, third))
            print(f"OK {path.name} {baud} Bd | short mismatches (notify/128/{third}) "
                  f"{differences} | FIFO dropped {counts['dropped']} B | "
                  f"long segments {counts['long_runs']}")
            if not args.files and path.name.endswith("-soak.bin"):
                print(f"Soak separately: {counts['long_bytes']} B checked by firmware, "
                      f"last {LONG} B verified on host.")
            elif not args.files and third == 1024:
                # The 12 control runs and the 512 B long segment are checked
                # again but contribute no new cases to the comparison.
                check(controls(raw) == references[path.name], "control delivery differs between builds")
                extra.update({k[6:]: v for k, v in counts.items() if k.startswith("extra_")})
                extra["peak"] = max(extra["peak"], counts["peak1024"])
            else:
                if not args.files:
                    references[path.name] = controls(raw)
                totals.update(counts)
    except (OSError, ValueError) as exc:
        print(f"FAIL {path}: {exc}", file=sys.stderr)
        return 1
    label = "Explicit files (all trials)" if args.files else "Base matrix (all repeats, excluding soak)"
    print(f"{label}: {totals['files']} files, {totals['trials']} short runs, "
          f"{totals['tx']} TX, {totals['rx']} RX, {totals['irqs']} IRQs")
    print(f"Long blocks {totals['long_runs']}, {totals['long_irqs']} IRQs, "
          f"{totals['long_bytes']} bytes checked on board, "
          f"{totals['last_bytes']} retained RX bytes independently verified")
    if not args.files:
        print(f"1024 B cases only: {extra['trials']} short runs, {extra['tx']} TX, "
              f"{extra['rx']} RX, {extra['dropped']} dropped, peak {extra['peak']} B")
        totals.update(extra)
        diff = "/".join(str(totals[f"diff{cap}"]) for cap in (0, 128, 512, 1024))
        print(f"Combined matrix (repeat controls excluded): {totals['trials']} short runs, "
              f"mismatches notify/128/512/1024 = {diff}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
