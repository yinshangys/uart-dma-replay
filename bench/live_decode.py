"""Independent audit of continuous-TX ORE and restart evidence (UDRL).

Recover every gap from the actual RX data before checking packet delivery.
Only the standard library and the companion UDR4 reference data are used.
"""
import argparse
from collections import namedtuple
import csv
from hashlib import sha256
from pathlib import Path
import sys

if __package__:
    from . import resilience_decode as ref
else:
    import resilience_decode as ref

CLOCK, RING, RUNS, SIZE, STRIDE = ref.CLOCK, ref.RING, ref.RUNS, ref.SIZE, ref.STRIDE
TX, WIRE, WIDTH, FRAMES = ref.TX, ref.WIRE, ref.WIDTH, ref.FRAMES
RATES = (115200, 460800, 1000000)
ARCHIVE = Path(__file__).resolve().parent / "rtos" / "live"
Event = namedtuple("Event", """
    trigger_k admitted_before cause trigger observed sr dr armed ndtr attempts
    startleft oreleft armleft rxcr after rem_snapshot
""")


def _require(ok, message):
    if not ok:
        raise ValueError(message)


def _locate(stream, events):
    """Determine source intervals from the entire fragments, not lead bytes."""
    cuts = [0, *(e.admitted_before for e in events), len(stream)]
    starts = []
    for lo, hi in zip(cuts, cuts[1:]):
        _require(0 <= lo < hi <= len(stream), "RX admission order")
        chunk = stream[lo:hi]
        at = TX.find(chunk)
        _require(at >= 0 and TX.find(chunk, at+1) == -1, "ambiguous or mismatched RX fragment")
        _require(not starts or at > starts[-1][1], "overlapping or absent gap")
        starts.append((at, at+len(chunk)))
    _require(starts[0][0] == 0 and starts[-1][1] == WIRE, "missing RX prefix or tail")
    return starts


def _packet_times(data, m, segments, events, period):
    """A gap poisons all bytes through the next zero, even if frame-aligned."""
    stamps = {}
    cursor, last = ref.PKT_OFF, m.start
    for i, (start, end) in enumerate(segments):
        begin = start
        if i:
            stop = TX.find(b"\0", start, end)
            _require(stop >= 0, "no delimiter after gap")
            begin = stop+1
        _require(begin % WIDTH == 0, "unexpected framing")
        for seq in range(begin//WIDTH, end//WIDTH):
            tick, number, digest = ref.PACKET.unpack_from(data, cursor)
            cursor += ref.PACKET.size
            _require((number, digest) == (seq, ref.DIGESTS[seq]), "packet sequence or payload")
            pos = (seq+1)*WIDTH
            _require(max(last, m.start+pos*period) < tick < m.end, "packet time or order")
            boundary = min(end, start+((pos-start+63)//64)*64)
            _require(tick < m.start + boundary*period + 32000, "late delivery")
            _require(not any(e.observed <= tick <= e.armed for e in events),
                     "delivery overlaps USART ISR")
            if i:
                _require(tick > events[i-1].armed, "delivery before re-arm")
            stamps[seq] = tick
            last = tick
    _require(len(stamps) == m.count and not any(data[cursor:]), "packet count or padding")
    return stamps


def _check_ore(m, e, period, start, end, next_start, prev_k):
    # TXE may toggle while DMA feeds DR. No IDLE/TC belongs in a live IRQ.
    _require(e.cause == 8 and e.sr in (0x28, 0xa8) and e.after in (0, 0x20, 0x80, 0xa0),
             "expected ORE+RXNE during transfer and no error afterwards")
    _require(e.ndtr == RING and e.rxcr == 0x801051f and e.attempts == 1, "DMA re-arm")
    _require((end-start+e.rem_snapshot) % RING == 0 and 0 <= e.rem_snapshot <= RING and
             (end-start)//64 == e.trigger_k-prev_k, "RX counter at fault boundary")
    _require(m.start < e.trigger < e.observed < e.armed < m.end and
             period <= e.observed-e.trigger < 3*period+512 and
             e.armed-e.observed < 1024, "ORE timing order")
    _require(0 < e.armleft <= e.oreleft < e.startleft < WIRE, "TX stopped or invalid TXLEFT")
    # Two bytes can be staged in the TX shift register and data register.
    # A new TX request may advance TXLEFT between the paired samples.
    stopped_at = WIRE-e.startleft-2
    _require(end <= stopped_at < next_start and e.dr == TX[stopped_at],
             "fault DR vs TX position")
    _require(WIRE-e.armleft-next_start in (2, 3), "first resumed byte vs TXLEFT")
    for stamp, left in ((e.trigger, e.startleft), (e.observed, e.oreleft), (e.armed, e.armleft)):
        skew = stamp-m.start-(WIRE-left-1)*period
        _require(-64 <= skew <= period+128, "TX progress vs wire time")


def _trial(data, j, seed, last, ticks, water, baud, period):
    m = ref.Meta(*ref.WORDS.unpack_from(data))
    n = j % 3
    _require((m.id, m.seed, m.n, m.tx, m.tx_hash, m.reserved) ==
             (j, seed, n, WIRE, ref.TX_HASH, 0), "trial identity or TX digest")
    _require((m.incidents, m.markers, m.restarts, m.retries, m.tails) ==
             (n, n, n, 0, 1), "restart or marker counters")
    _require(not (m.errors or m.alerts or m.refusals or m.pending or m.failures or m.state),
             "unrecovered or unexpected error")
    _require(0 < m.watermark <= water and last < m.start < m.end and
             ticks <= m.tick_start < m.tick_end and m.cycles == m.end - m.start and
             abs(m.cycles-(m.tick_end-m.tick_start)*16000) < 32000, "trial timing or task watermark")
    _require(m.sr in (0xd0, 0x1d0) and m.dma == 0xc000000, "terminal UART or DMA flags")
    _require(0 < m.cycles-WIRE*period < 32000, "wire duration")
    events = []
    for index in range(n):
        seed = ref._next(seed)
        k = (9 if index else 2) + seed % 3
        e = Event(*ref.FAULT.unpack_from(data, 128+index*ref.FAULT.size))
        _require(e.trigger_k == k and k <= m.irq, "seeded trigger")
        events.append(e)
    _require(0 < m.rx <= WIRE and not any(data[128+n*ref.FAULT.size:ref.RX_OFF]) and
             not any(data[ref.RX_OFF+m.rx:ref.PKT_OFF]), "unused event or RX data")
    stream = bytes(data[ref.RX_OFF:ref.RX_OFF+m.rx])
    _require(m.rx_hash == ref._fnv(stream), "RX digest")
    segments = _locate(stream, events)
    _require(m.final_ndtr == RING - (WIRE-segments[-1][0]) % RING and
             m.irq == sum((hi-lo)//64 for lo, hi in segments), "final NDTR or DMA boundaries")
    _require(0 < m.pops <= m.irq+1 and 64 <= m.peak <= 256 and m.pops*m.peak >= m.rx,
             "task wake or FIFO depth")
    stamps = _packet_times(data, m, segments, events, period)
    incidents = []
    for number, e in enumerate(events):
        start, end = segments[number]
        next_start = segments[number+1][0]
        prev_k = events[number-1].trigger_k if number else 0
        _check_ore(m, e, period, start, end, next_start, prev_k)
        first, resume = end//WIDTH, next_start//WIDTH+1
        _require(first-1 in stamps and resume in stamps and resume > first, "unresolved gap")
        # Pre-gap bytes may already be queued when the ORE IRQ arrives.
        backlog = sum(seq < first and tick > e.observed for seq, tick in stamps.items())
        resumed = stamps[resume]
        incidents.append(dict(number=number, kind="ORE", source="register", trigger_k=e.trigger_k,
                              first=first, last=resume-1, resume=resume, lost_bytes=next_start-end,
                              gap_start=end, gap_end=next_start, admitted_before=e.admitted_before,
                              attempts=e.attempts, sr=e.sr, dr=e.dr, after=e.after, ndtr=e.ndtr,
                              startleft=e.startleft, oreleft=e.oreleft, armleft=e.armleft, backlog=backlog,
                              trigger_us=(e.trigger-m.start)/16, observed_us=(e.observed-m.start)/16,
                              armed_us=(e.armed-m.start)/16, resume_us=(resumed-m.start)/16,
                              rearm_us=(e.armed-e.observed)/16, latency_us=(resumed-e.observed)/16))
    _require(sum(e["lost_bytes"] for e in incidents) == WIRE-m.rx and
             sum(e["resume"]-e["first"] for e in incidents) == FRAMES-m.count,
             "loss accounting")
    row = dict(baud=baud, trial=j, seed=m.seed, tx=m.tx, rx=m.rx, packets=m.count,
               retries=m.retries, restarts=m.restarts, markers=m.markers, irq=m.irq,
               peak=m.peak, pops=m.pops, final_ndtr=m.final_ndtr, elapsed_us=m.cycles/16,
               incidents=incidents)
    return row, seed, m.end, m.tick_end, m.watermark


def decode(blob, expected_baud=None):
    """Return the 48 trials of a verified, completed UDRL sweep."""
    _require(len(blob) == SIZE, "UDRL report length")
    h = ref.WORDS.unpack_from(blob)
    _require(h[:6] == (0x4c524455, 1, 2, RUNS, 0, CLOCK), "UDRL header or completion")
    baud = h[6]
    seed = 0x407a1501 ^ baud
    _require(baud in RATES and expected_baud in (None, baud) and
             h[7] == (CLOCK+baud//2)//baud and h[30:] == (seed, 0), "baud, BRR or seed")
    _require((h[8] & 4095) == 0x413 and h[9:12] == (SIZE, RING, FRAMES) and not h[13]
             and h[16:24] == (96, 96, 4, 80, 1000, 0xb0200, 2, 7)
             and all(0 < w <= 384 for w in h[24:26]) and h[26:29] == (0, 1, 1),
             "device, kernel or GPIO mode")
    _require(ref._fnv(blob[128:]) == h[12] and not any(blob[128+RUNS*STRIDE:]), "body FNV or padding")
    last, ticks, water = 0, h[14], 384
    rows = []
    for j in range(RUNS):
        base = 128 + STRIDE*j
        try:
            row, seed, last, ticks, water = _trial(blob[base:base+STRIDE], j, seed, last,
                                                   ticks, water, baud, h[7]*10)
        except ValueError as exc:
            raise ValueError(f"trial {j}: {exc}") from exc
        rows.append(row)
    # The final watermark scan and RX digest precede end_ticks. The body
    # checksum is then computed before the final DWT timestamp.
    _require(last < h[29] and 0 <= h[15]-ticks <= 4 and h[25] == water, "report end")
    return rows


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("files", type=Path, nargs="*")
    args = parser.parse_args(argv)
    archive = {ARCHIVE/f"{b}.bin": b for b in RATES}
    rows = []
    try:
        if not args.files:
            _require(set(ARCHIVE.glob("*.bin")) == set(archive), "incomplete UDRL matrix")
            with (ARCHIVE/"sessions.csv").open(encoding="utf8", newline="") as stream:
                records = list(csv.DictReader(stream))
            digests = {r["session"]: r["capture_sha256"] for r in records}
            _require(len(records) == len(archive) and set(digests) == set(map(str, RATES)),
                     "UDRL manifest")
        for path in args.files or archive:
            with path.open("rb") as stream:
                raw = stream.read(SIZE+1)
            if not args.files:
                _require(sha256(raw).hexdigest() == digests[path.stem], f"{path.name}: digest")
            group = decode(raw, None if args.files else archive[path])
            rows.extend(group)
            print(f"{group[0]['baud']:7} Bd | {len(group)} trials | "
                  f"{sum(r['packets'] for r in group)} verified frames | "
                  f"{sum(r['restarts'] for r in group)} restarts")
    except (OSError, ValueError, KeyError, csv.Error) as exc:
        print(f"UDRL audit failed: {exc}", file=sys.stderr)
        return 1
    events = [e for r in rows for e in r["incidents"]]
    print(f"Validated {len(rows)} trials, {len(events)} incidents, "
          f"{sum(r['packets'] for r in rows)} frames and {sum(r['rx'] for r in rows)} received bytes.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
