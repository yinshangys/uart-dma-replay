"""Independent UDR3 audit. Run without arguments for the six archived captures."""
import argparse
from binascii import crc_hqx
from collections import Counter, namedtuple
from pathlib import Path
from struct import Struct, pack
import sys


SIZE, STRIDE, RUNS = 97928, 5120, 16
RING, WIRE, N = 128, 1066, 26
RATES = (115200, 230400, 460800, 500000, 921600, 1000000)
HEADER, IRQ, READ, PACKET = map(Struct, ("<32I", "<8I", "<4I", "<IHBB48s"))
Meta = namedtuple("Meta", """
    id capacity count reads start idle rx packets alerts refusals markers invalid
    wake peak sr dma final_rx final_tx rxcr txcr cr1 cr3 tick_start tick_end
    busy_start busy_end pending complete last_parse tx reserved0 reserved1
""")
# Injected delays in character times, indexed by trial and IRQ ordinal.
HOLDS = {1: {0: 32}, 2: {0: 64}, 3: {0: 80}, 4: {4: 80},
         5: {1: 80, 8: 80}, 6: {0: 144}, 12: {2: 80}}
BAD_CRC = {7: (12,), 8: (6, 7), 12: (15,), 13: (19,), 14: (4,)}
BAD_ZERO = {9: (12,), 14: (14,)}


def check(ok, message):
    if not ok:
        raise ValueError(message)


def payload(seq):
    return bytes((19 + 73*j + 31*seq) & 255 for j in range(33))


def transmit(trial):
    tx = bytearray()
    for seq in range(N):
        body = pack("<BHB", 0xa5, seq, 33) + payload(seq)
        raw = body + pack("<H", crc_hqx(body, 0xffff))
        for run in raw.split(b"\0"):
            tx.append(len(run)+1)
            tx.extend(run)
        if seq in BAD_CRC.get(trial, ()):
            tx[-1] ^= 1
        tx.append(int(seq in BAD_ZERO.get(trial, ())))
    return bytes(tx)


def positions(m, irqs, frame):
    """Locate even a multi-lap sample without trusting the producer's decision."""
    prior, boundary = m.start, 64
    points = []
    for k, (enter, sample, flags, rem, left, *_) in enumerate(irqs):
        check(prior < enter < sample, f"IRQ {k} time order")
        prior = sample
        if k == len(irqs)-1:
            check(boundary == 1088 and (flags, rem, left, sample) == (4, 86, 0, m.idle),
                  "terminal IDLE or missing half-transfer")
            check(0 <= enter-m.start-(WIRE+2)*frame < 1024 and sample-enter < 512,
                  "IDLE wire time")
            points.append(WIRE)
            break
        hold = HOLDS.get(m.id, {}).get(k, 0)
        check(0 <= enter-m.start-(boundary+1)*frame < 1024 and
              0 < sample-enter-hold*frame < 512, f"IRQ {k} latency")
        # The transmitter has a shift register and a data register. TXLEFT
        # can advance once between the NDTR and TXLEFT register loads.
        sent = WIRE-left
        lead = (sent+rem) % RING
        at = sent-lead
        check(rem <= RING and lead in (2, 3) and boundary <= at < WIRE,
              f"IRQ {k} TXLEFT vs NDTR")
        skew = sample-m.start-(at+1)*frame  # initial transmitter idle character
        check(-32 <= skew < frame+64 and (lead != 3 or skew >= frame-64),
              f"IRQ {k} counter vs wire time")
        # Count actual crossed half-boundaries, including repeated flags.
        crossings = 1 + (at-boundary)//64
        expected = 3 if crossings > 1 else (1 if boundary % RING else 2)
        check(crossings == 1+hold//64 and flags == expected, f"IRQ {k} HT/TC flags")
        boundary += crossings*64
        points.append(at)
    return points


def reconstruct(m, irqs, reads, points, tx, packets):
    """Replay producer and consumer, allowing preemption during a FIFO copy."""
    stream = bytearray()
    spans = []  # RX start, original TX start of each uninterrupted fragment
    stats = Counter()
    depth = peak = gap = prior = i = wake = delivered = 0
    pending, snapshot = None, False
    previous = m.start

    def release():
        nonlocal depth, pending
        if pending is not None:
            check(snapshot, "read never matched a FIFO snapshot")
            depth -= pending
            pending = None

    for k, (tick, signals, got, start) in enumerate(reads):
        check(previous < tick < m.last_parse and start == delivered, f"read {k} time or offset")
        previous = tick
        # The previous pop has definitely released its tail by its first
        # packet delivery. Until then, IRQ depth can reveal an earlier release.
        first_packet = next((p[0] for p in packets if p[0] > reads[k-1][0]), tick) if k else tick
        earlier = i
        while i < len(irqs) and irqs[i][1] < tick:
            enter, sample, flags, _, _, event, accepted, after = irqs[i]
            if first_packet < enter or after-accepted != depth:
                release()
            check(after-accepted == depth, f"IRQ {i} FIFO release")
            at = points[i]
            length = at-prior
            check(length > 0, "backwards RX counter")
            # A trustworthy transfer has exactly one half-boundary, in
            # the expected half. IDLE closes the final, partial half.
            invalid = flags != 4 and at//64 != prior//64 + 1
            if invalid:
                gap |= 1
                decision = 1
                stats.update(alerts=1, dma_bytes=length)
            elif depth+length > m.capacity:
                gap |= 2
                decision = 2
                stats.update(refusals=1, fifo_bytes=length)
            else:
                check(length < RING, "whole lap accepted")
                decision = gap << 8
                if not spans or gap:
                    spans.append((len(stream), prior))
                stats["markers"] += int(bool(gap))
                gap = 0
                stream.extend(tx[prior:at])
                depth += length
            check((event, after) == (decision, depth), f"IRQ {i} decision, marker or admission")
            peak = max(peak, depth)
            if pending == depth:
                snapshot = True
            prior = at
            i += 1
        check(i and (i == len(irqs) or tick < irqs[i][0]), "read during IRQ")
        release()
        pending, snapshot = got, got == depth
        delivered += got
        wake += signals
        check(signals and earlier <= wake <= i, f"read {k} notifications")
    release()
    check(i == len(irqs) and not depth and not gap and wake == m.wake, "final drain or wake")
    check((m.rx, m.peak, m.alerts, m.refusals, m.markers) ==
          (delivered, peak, stats["alerts"], stats["refusals"], stats["markers"]),
          "FIFO counters")
    check(len(stream) == m.rx == WIRE-stats["dma_bytes"]-stats["fifo_bytes"],
          "byte accounting")
    return stream, spans, stats


def decode(chunk):
    """Decode an entire COBS block, independently of the MCU byte state machine."""
    if len(chunk) != 40:
        return None
    raw = bytearray()
    pos = 0
    while pos < len(chunk):
        end = pos+chunk[pos]
        if end <= pos or end > len(chunk):
            return None
        raw.extend(chunk[pos+1:end])
        if end < len(chunk):
            raw.append(0)
        pos = end
    if raw[0] != 0xa5 or raw[3] != 33 or crc_hqx(raw[:-2], 0xffff) != int.from_bytes(raw[-2:], "little"):
        return None
    return int.from_bytes(raw[1:3], "little"), raw[4:-2]


def frames(m, rx, spans, packets, reads, irqs):
    """Split at every real discontinuity, then at zeroes. Locate the completing read."""
    invalid = delivered = last_tick = recovered = 0
    need_recovery = False
    for index, (start, source) in enumerate(spans):
        stop = spans[index+1][0] if index+1 < len(spans) else len(rx)
        pos = start
        if source:
            check(not need_recovery, "second gap before recovery")
            # The marker is attached to this fragment's first byte. Even
            # an exactly aligned prefix is discarded through the first zero.
            pos = rx.find(b"\0", start, stop)+1
            check(pos > start, "gap never resynchronized")
            need_recovery = True
        while pos < stop:
            end = rx.find(b"\0", pos, stop)
            if end < 0:
                break  # unfinished tail invalidated by the next discontinuity
            result = decode(rx[pos:end])
            if result is None:
                invalid += 1
                need_recovery = True
            else:
                seq, body = result
                check(seq < N and seq*41 == source+pos-start and body == payload(seq),
                      "misaligned or unexpected frame")
                check(delivered < len(packets), f"missing packet {seq}")
                tick, actual_seq, size, pad, actual = packets[delivered]
                check((actual_seq, size, pad, actual) == (seq, 33, 0, body + bytes(15)),
                      f"packet {delivered} sequence, payload or padding")
                k = next(k for k, (_, _, n, off) in enumerate(reads) if off <= end < off+n)
                limit = reads[k+1][0] if k+1 < len(reads) else m.last_parse
                check(max(reads[k][0], last_tick) < tick < limit and
                      not any(a <= tick <= b for a, b, *_ in irqs), "packet delivery time")
                last_tick = tick
                delivered += 1
                recovered += int(need_recovery)
                need_recovery = False
            pos = end+1
    check(not need_recovery and delivered == m.packets and packets[-1][1] == N-1,
          "extra packet or incomplete recovery")
    check(invalid == m.invalid == len(BAD_CRC.get(m.id, ())) + len(BAD_ZERO.get(m.id, ())),
          "bad frame accounting")
    return recovered


def trial(data, index, frame, tick, cycle):
    m = Meta(*HEADER.unpack_from(data))
    cap = 256 if index in (10, 11, 13) else 512
    check((m.id, m.capacity, m.tx, m.complete, m.pending, m.reserved0, m.reserved1) ==
          (index, cap, WIRE, 1, 0, 0, 0), "trial setup")
    check(1 <= m.reads <= m.count == m.wake <= 17 and 0 < m.packets <= N and 0 < m.rx <= WIRE,
          "trial counts")
    check((m.sr, m.dma, m.final_rx, m.final_tx, m.rxcr, m.txcr, m.cr1, m.cr3) ==
          (208, 0xc000000, 86, 0, 0x801051f, 0x8000441, 0x201c, 0xc8), "DMA / UART state")
    # Lower-priority SysTicks may coalesce during a deliberate long IRQ hold.
    held = frame*sum(HOLDS.get(index, {}).values())
    delta = m.last_parse-m.start-16000*(m.tick_end-m.tick_start)
    check(cycle < m.start < m.idle < m.last_parse and tick <= m.tick_start < m.tick_end
          and -32000 < delta < held+32000, "trial timing")
    irq_end = 2264 + IRQ.size*m.count
    read_end = 3032 + READ.size*m.reads
    packet_end = 3416 + PACKET.size*m.packets
    irqs = list(IRQ.iter_unpack(data[2264:irq_end]))
    reads = list(READ.iter_unpack(data[3032:read_end]))
    packets = list(PACKET.iter_unpack(data[3416:packet_end]))
    tx = transmit(index)
    check(data[128:1194] == tx, "TX stimulus")
    rx = data[1196:1196+m.rx]
    check(not any(data[1194:1196] + data[1196+m.rx:2264] + data[irq_end:3032] +
                  data[read_end:3416] + data[packet_end:]), "unused trial bytes")
    if cap == 256:
        busy = (512 if index == 11 else 352)*frame
        check(irqs[0][1] < m.busy_start < m.busy_end < reads[0][0] and
              0 <= m.busy_end-m.busy_start-busy < 4096 and reads[0][1] == 1,
              "consumer stall")
    else:
        check(not m.busy_start and not m.busy_end, "unexpected consumer stall")
    pts = positions(m, irqs, frame)
    stream, spans, counts = reconstruct(m, irqs, reads, pts, tx, packets)
    check(rx == stream, "RX differs from independently reconstructed byte stream")
    recovered = frames(m, rx, spans, packets, reads, irqs)
    counts.update(trials=1, irqs=m.count, reads=m.reads, tx=WIRE, rx=m.rx, packets=m.packets,
                  invalid=m.invalid, recovered=recovered, clean=int(m.packets == N),
                  recovered_trials=int(recovered > 0))
    return counts, m.tick_end, m.last_parse


def audit(raw):
    """Validate one raw SRAM report or raise ValueError. Return (baud, counts)."""
    check(len(raw) == SIZE, "UDR3 length")
    h = HEADER.unpack_from(raw)
    check(h[:6] == (0x33524455, 1, 2, RUNS, 0, 16000000), "UDR3 header or completion")
    rate, brr = h[6:8]
    check(rate in RATES and brr == (16000000+rate//2)//rate, "baud or BRR")
    check(h[8] & 4095 == 0x413 and h[9:12] == (SIZE, RING, N) and not h[13]
          and h[16:24] == (96, 96, 4, 80, 1000, 0xb0200, 2, 7)
          and all(0 < w <= 384 for w in h[24:26]) and h[26:29] == (0, 1, 1)
          and h[30:] == (0, 0), "device, kernel or mode")
    digest = 2166136261
    for byte in raw[128:]:
        digest = ((digest ^ byte)*16777619) & 0xffffffff
    check(digest == h[12], "payload checksum")
    check(not any(raw[128+RUNS*STRIDE:]), "report padding")
    stats = Counter(files=1)
    tick, cycle = h[14], 0
    for index in range(RUNS):
        pos = 128 + index*STRIDE
        try:
            counts, tick, cycle = trial(raw[pos:pos+STRIDE], index, brr*10, tick, cycle)
        except ValueError as exc:
            raise ValueError(f"trial {index}: {exc}") from exc
        stats.update(counts)
    check(tick == h[15] and cycle < h[29], "report completion time")
    return rate, stats


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("files", type=Path, nargs="*")
    args = parser.parse_args()
    root = Path(__file__).resolve().parent / "recovery"
    archive = {root/f"{rate}.bin": rate for rate in RATES}
    total = Counter()
    path = root
    try:
        if not args.files:
            check(set(root.glob("*.bin")) == set(archive), "expected six UDR3 archives")
        for path in args.files or archive:
            with path.open("rb") as f:
                rate, counts = audit(f.read(SIZE+1))
            if not args.files:
                check(rate == archive[path], "file name vs nominal baud")
            total.update(counts)
            print(f"{rate:7} | RX {counts['rx']}/{counts['tx']} B | "
                  f"packets {counts['packets']}/{RUNS*N} | "
                  f"DMA alerts {counts['alerts']} | FIFO refusals {counts['refusals']} | "
                  f"markers {counts['markers']} | invalid blocks {counts['invalid']}")
    except (OSError, ValueError) as exc:
        print(f"FAIL {path}: {exc}", file=sys.stderr)
        return 1
    print(f"Verified {total['files']} reports, {total['trials']} trials, "
          f"{total['irqs']} IRQs, {total['reads']} reads. RX {total['rx']}/{total['tx']} B, "
          f"DMA discarded {total['dma_bytes']} B, FIFO refused {total['fifo_bytes']} B. "
          f"Delivered {total['packets']} verified packets. Full {total['clean']} trials, "
          f"recovered {total['recovered_trials']} trials after {total['recovered']} loss/error runs.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
