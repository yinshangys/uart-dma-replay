"""Audit UDR4 restart reports independently of the portable C receiver."""
import argparse
from binascii import crc_hqx
from collections import Counter, namedtuple
import csv
from hashlib import sha256
from pathlib import Path
from struct import Struct, pack
import sys


SIZE, RUNS, STRIDE = 97928, 48, 2000
CLOCK, RING, FRAMES, WIDTH = 16000000, 128, 26, 41
RATES = (115200, 460800, 1000000)
WIRE = FRAMES*WIDTH
WORDS, FAULT, PACKET = Struct("<32I"), Struct("<16I"), Struct("<3I")
RX_OFF, PKT_OFF = 256, 1324
ARCHIVE = Path(__file__).resolve().parent / "rtos" / "resilience"
# Each row specifies the expected cause(s), independently of archived flags.
SCHEDULE = ((), (8,), (2,), (16,), (4,), (32,), (8, 2), (16, 8))
KINDS = {8: "ORE", 2: "FE", 16: "DMA", 4: "NE", 32: "TIMEOUT"}
SOURCES = {1: "register", 2: "silence", 3: "injected"}
Meta = namedtuple("Meta", """
    id seed start end n rx count errors markers alerts refusals incidents retries
    restarts failures pending irq peak tails pops dma sr tx final_ndtr
    tick_start tick_end watermark rx_hash tx_hash state cycles reserved
""")
Incident = namedtuple("Incident", """
    seq split cause before observed sr dr armed ndtr attempts dma_status flags
    discarded rxcr after source
""")


def _require(ok, message):
    if not ok:
        raise ValueError(message)


def _fnv(data):
    h = 2166136261
    for b in data:
        h = (h ^ b)*16777619 & 0xffffffff
    return h


def _payload(seq):
    return bytes((19+73*j+31*seq) & 255 for j in range(33))


def _frame(seq):
    msg = pack("<BHB", 0xa5, seq, 33) + _payload(seq)
    raw = msg + pack("<H", crc_hqx(msg, 0xffff))
    return b"".join(bytes([len(part)+1])+part for part in raw.split(b"\0"))+b"\0"


TX = b"".join(_frame(seq) for seq in range(FRAMES))
TX_HASH = _fnv(TX)
DIGESTS = [_fnv(_payload(seq)) for seq in range(FRAMES)]


def _next(state):
    state ^= (state << 13) & 0xffffffff
    state ^= state >> 17
    return state ^ ((state << 5) & 0xffffffff)


def _check_fault(e, seq, split, cause, attempts, period):
    _require((e.seq, e.split, e.cause, e.flags, e.attempts) ==
             (seq, split, cause, cause, attempts), "seeded injection or attempt budget")
    _require(e.ndtr == RING and e.rxcr == 0x801051f and not e.dma_status,
             "DMA flags at stop or restart")
    # Bit 8 (LBDF) can persist across trials after a break. Ignore it when
    # classifying a new fault. The low bits and actual DR still have to match.
    if cause == 8:
        source, sr, dr, minimum = 1, 0xe8, TX[split], 3*period
    elif cause == 2:
        source, sr, dr, minimum = 1, 0xf2, 0, 3*period
    else:
        source = 2 if cause == 32 else 3
        sr, dr = 0xc0, TX[split-1]
        minimum = CLOCK//200 if cause == 32 else 0
    _require(e.source == source and e.sr & ~0x100 == sr and e.dr == dr,
             "source vs observed USART SR/DR")
    _require(e.after in (0xc0, 0xd0, 0x1c0, 0x1d0) and
             e.sr & 0x100 == e.after & 0x100, "flags after re-arm")
    _require(e.discarded == (3 if cause == 8 else 0), "ORE byte count")
    _require(0 < e.observed - e.before - minimum < 2048, "fault observation timing")
    _require(0 < e.armed - e.observed - (attempts-1)*2*period < 2048, "re-arm timing")


def _verify_packets(data, m, segments, period):
    """A tagged gap suppresses the current frame through its next delimiter.

    Only whole frames contained in one DMA segment may be delivered. The
    supervisor drains the RX task before it can start the next incident.
    """
    result = {}
    cursor, last = PKT_OFF, m.start
    for start, end, begin_tick, finish_tick in segments:
        length = end-start
        _require(0 < finish_tick-begin_tick-length*period < 32000, "segment timing")
        for seq in range((start+WIDTH-1)//WIDTH, end//WIDTH):
            stamp, actual, checksum = PACKET.unpack_from(data, cursor)
            cursor += PACKET.size
            _require(actual == seq and checksum == DIGESTS[seq], "frame sequence or payload digest")
            # DMA releases the next half-ring (or the final tail). IRQ sampling
            # can include an extra byte, so use wire completion as lower bound.
            offset = (seq+1)*WIDTH - start
            boundary = min(length, ((offset+63)//64)*64)
            _require(max(last, begin_tick+offset*period) < stamp < finish_tick and
                     stamp < begin_tick+boundary*period+32000, "packet delivery timing")
            result[seq] = stamp
            last = stamp
    _require(len(result) == m.count and not any(data[cursor:]), "packet count or padding")
    return result


def _trial(data, j, seed, last, ticks, water, baud, period):
    m = Meta(*WORDS.unpack_from(data))
    causes = SCHEDULE[j % len(SCHEDULE)]
    n = len(causes)
    retries = 2 if j % 8 == 7 else 0
    _require((m.id, m.seed, m.n, m.tx, m.tx_hash, m.reserved) ==
             (j, seed, n, WIRE, TX_HASH, 0), "trial identity or TX digest")
    _require((m.incidents, m.markers, m.restarts, m.retries, m.tails, m.count) ==
             (n, n, n, retries, n+1, FRAMES-n), "restart or frame counters")
    _require(not (m.errors or m.alerts or m.refusals or m.pending or m.failures or m.state),
             "unrecovered or unexpected error")
    _require(0 < m.watermark <= water and last < m.start < m.end and
             ticks <= m.tick_start < m.tick_end and m.cycles == m.end - m.start and
             abs(m.cycles-(m.tick_end-m.tick_start)*16000) < 32000, "trial timing or task watermark")
    _require(m.sr in (0xd0, 0x1d0) and m.dma == 0xc000000, "terminal UART or DMA flags")
    start, begin = 0, m.start
    segments, events = [], []
    for index, cause in enumerate(causes):
        seed = _next(seed)
        seq = (14 if index else 2) + seed % 6
        seed = _next(seed)
        split = seq*WIDTH + 1 + seed % 35
        e = Incident(*FAULT.unpack_from(data, 128+index*FAULT.size))
        _check_fault(e, seq, split, cause, 1 if index else 1+retries, period)
        segments.append((start, split, begin, e.before))
        start, begin = split+e.discarded, e.armed
        events.append(e)
    segments.append((start, WIRE, begin, m.end))
    expected_rx = b"".join(TX[lo:hi] for lo, hi, _, _ in segments)
    _require(not any(data[128+n*FAULT.size:RX_OFF]) and not any(data[RX_OFF+m.rx:PKT_OFF]),
             "unused event or RX data")
    _require(m.rx == len(expected_rx) and data[RX_OFF:RX_OFF+m.rx] == expected_rx
             and m.rx_hash == _fnv(expected_rx), "RX bytes or digest")
    _require(m.final_ndtr == RING - (WIRE-start) % RING and
             m.irq == sum((hi-lo)//64 for lo, hi, _, _ in segments), "final NDTR or DMA boundaries")
    _require(m.pops == m.irq + m.tails and 64 <= m.peak <= 256, "task wake or FIFO depth")
    stamps = _verify_packets(data, m, segments, period)
    incidents = []
    for number, e in enumerate(events):
        resumed = stamps[e.seq+1]
        incidents.append(dict(number=number, kind=KINDS[e.cause], source=SOURCES[e.source],
                              seq=e.seq, split=e.split, resume=e.seq+1, attempts=e.attempts,
                              sr=e.sr, dr=e.dr, flags=e.flags, after=e.after, ndtr=e.ndtr,
                              dma_status=e.dma_status, discarded=e.discarded,
                              before_us=(e.before-m.start)/16, observed_us=(e.observed-m.start)/16,
                              armed_us=(e.armed-m.start)/16, resume_us=(resumed-m.start)/16,
                              stimulus_us=(e.observed-e.before)/16, rearm_us=(e.armed-e.observed)/16,
                              latency_us=(resumed-e.observed)/16))
    row = dict(baud=baud, trial=j, seed=m.seed, tx=m.tx, rx=m.rx, packets=m.count,
               retries=m.retries, restarts=m.restarts, markers=m.markers, irq=m.irq,
               peak=m.peak, pops=m.pops, final_ndtr=m.final_ndtr, elapsed_us=m.cycles/16,
               incidents=incidents)
    return row, seed, m.end, m.tick_end, m.watermark


def decode(blob, expected_baud=None):
    """Return the 48 trials of a verified, completed UDR4 sweep."""
    _require(len(blob) == SIZE, "UDR4 report length")
    h = WORDS.unpack_from(blob)
    _require(h[:6] == (0x34524455, 1, 2, RUNS, 0, CLOCK), "UDR4 header or completion")
    baud = h[6]
    seed = 0x407a1301 ^ baud
    _require(baud in RATES and expected_baud in (None, baud) and
             h[7] == (CLOCK+baud//2)//baud and h[30:] == (seed, 0), "baud, BRR or seed")
    _require((h[8] & 4095) == 0x413 and h[9:12] == (SIZE, RING, FRAMES) and not h[13]
             and h[16:24] == (96, 96, 4, 80, 1000, 0xb0200, 2, 7)
             and all(0 < w <= 384 for w in h[24:26]) and h[26:29] == (0, 1, 1),
             "device, kernel or GPIO mode")
    _require(_fnv(blob[128:]) == h[12] and not any(blob[128+RUNS*STRIDE:]), "body FNV or padding")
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
            _require(set(ARCHIVE.glob("*.bin")) == set(archive), "incomplete UDR4 matrix")
            with (ARCHIVE/"sessions.csv").open(encoding="utf8", newline="") as stream:
                records = list(csv.DictReader(stream))
            digests = {r["session"]: r["capture_sha256"] for r in records}
            _require(len(records) == len(archive) and set(digests) == set(map(str, RATES)),
                     "UDR4 manifest")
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
        print(f"UDR4 audit failed: {exc}", file=sys.stderr)
        return 1
    events = [e for r in rows for e in r["incidents"]]
    for (source, kind), count in sorted(Counter((e["source"], e["kind"]) for e in events).items()):
        print(f"{source:9} | {kind:7} {count}")
    print(f"Validated {len(rows)} trials, {len(events)} incidents, "
          f"{sum(r['packets'] for r in rows)} frames and {sum(r['rx'] for r in rows)} received bytes.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
