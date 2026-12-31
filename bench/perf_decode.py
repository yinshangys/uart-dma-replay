"""Decode and audit the UDRP performance sweep using only the standard library.

The receiver's measured byte shortfall is an experimental outcome. Inconsistent
provenance, counters, durations and framing claims are errors.
"""
import argparse
import csv
from binascii import crc_hqx
from collections import defaultdict, namedtuple
from hashlib import sha256
from pathlib import Path
from statistics import median
from struct import Struct, pack, unpack_from
import sys


CLOCK, SIZE, STRIDE = 16_000_000, 97928, 6400
RATES = (115200, 460800, 1000000)
MODES = ("poll", "rxne", "notify", "fifo", "framed")
REPEATS = 3
RUNS = REPEATS*len(MODES)
RING, FRAMES, PAYLOAD = 128, 26, 33
WIRE = FRAMES*(PAYLOAD+8)
HEADER = Struct("<32I")
META = Struct("<40I")
TX_OFF, RX_OFF, IRQ_OFF = 160, 1228, 2296
ARCHIVE = Path(__file__).resolve().parent / "rtos" / "perf"


def _require(ok, reason):
    if not ok:
        raise ValueError(reason)


def _fnv(data):
    value = 2166136261
    for b in data:
        value = ((value ^ b) * 16777619) & 0xffffffff
    return value


def _encoded(seq):
    """Produce one reference packet, independently of the firmware encoder."""
    payload = bytes((19+73*j+31*seq) & 255 for j in range(PAYLOAD))
    msg = pack("<BHB", 0xa5, seq, PAYLOAD) + payload
    raw = msg + pack("<H", crc_hqx(msg, 0xffff))
    return b"".join(bytes([1+len(run)]) + run for run in raw.split(b"\0"))


REFERENCE = {_encoded(seq): seq for seq in range(FRAMES)}
TX = b"".join(packet + b"\0" for packet in REFERENCE)


def _sequences(rx):
    """Only count complete, delimited packets with every wire byte correct.

    Ignore an incomplete tail. A duplicate or an out-of-order packet must
    never increase the in-order goodput.
    """
    result = []
    for chunk in bytes(rx).split(b"\0")[:-1]:
        seq = REFERENCE.get(chunk)
        if seq is not None and (not result or seq > result[-1]):
            result.append(seq)
    return result


def _first_difference(rx):
    if rx == TX:
        return None
    return next((i for i, (a, b) in enumerate(zip(TX, rx)) if a != b), min(len(rx), WIRE))


def _offsets(rx):
    """Unique placement under a deletion-only model, or None if ambiguous."""
    if rx == TX or not rx:
        return None

    def locations(indices, received):
        skipped = []
        pos = 0
        for offset in indices:
            if pos < len(received) and TX[offset] == received[pos]:
                pos += 1
            else:
                skipped.append(offset)
        return skipped if pos == len(received) else None

    first = locations(range(WIRE), rx)
    if first is None:
        return None
    last = locations(reversed(range(WIRE)), rx[::-1])
    if last is None or first != last[::-1]:
        return None
    return " ".join(map(str, first))


Meta = namedtuple("Meta", """
    id mode repeat tx rx start end idle_iterations
    irq_count irq_sum irq_max uart_irqs dma_irqs reads wake peak
    errors ore_count dma_errors dropped packets invalid markers timeout
    sr dma final_rx final_tx rxcr txcr cr1 cr3
    tick_start tick_end ram_bytes complete idle_tick fifo_capacity alerts reserved
""")
PACKET = Struct("<HB33s")
PACKET_OFF = 4536
BUFFER_BYTES = (0, 0, RING, RING + 512, RING + 2*512 + 2*512)


def _interrupts(data, m):
    _require(m.irq_count == m.uart_irqs + m.dma_irqs <= 1120, "interrupt counts")
    durations = unpack_from(f"<{m.irq_count}H", data, IRQ_OFF)
    _require(all(durations) and sum(durations) == m.irq_sum <= m.end - m.start
             and max(durations, default=0) == m.irq_max, "interrupt durations")
    _require(not any(data[IRQ_OFF+2*m.irq_count:PACKET_OFF]), "unused durations")
    return durations


def _packets(data, m, seqs):
    _require(m.packets <= FRAMES, "packet count")
    end = PACKET_OFF + m.packets*PACKET.size
    _require(not any(data[end:]), "trailing packet data")
    if m.mode != 4:
        _require(not (m.packets or m.invalid or m.markers or m.alerts), "unexpected frame stats")
        return
    delivered = []
    for seq, size, payload in PACKET.iter_unpack(data[PACKET_OFF:end]):
        _require(seq < FRAMES and size == PAYLOAD and
                 payload == bytes((19+73*j+31*seq) & 255 for j in range(PAYLOAD)), "packet content")
        _require(not delivered or seq > delivered[-1], "packet order")
        delivered.append(seq)
    # A tagged discontinuity may suppress an otherwise valid encoded block.
    # No unmarked stream may drop such a packet or invent one.
    _require(delivered == seqs if not m.markers else all(i in seqs for i in delivered),
             "application packets vs wire")
    _require(m.markers <= m.alerts and m.invalid <= FRAMES,
             "framing diagnostics")
    if m.rx == WIRE and seqs == list(range(FRAMES)):
        _require(not (m.markers or m.invalid or m.alerts), "clean framing diagnostics")


def _trial(data, h, number, prev_end, prev_ticks):
    m = Meta(*META.unpack_from(data))
    mode, repeat = number % len(MODES), number // len(MODES)
    _require((m.id, m.mode, m.repeat, m.tx, m.complete, m.reserved) ==
             (number, mode, repeat, WIRE, 1, 0), "trial identity or completion")
    dma = mode >= 2
    _require(m.ram_bytes == BUFFER_BYTES[mode] and m.fifo_capacity == (512 if mode >= 3 else 0),
             "working storage")
    _require(0 <= m.peak <= m.fifo_capacity and m.rx <= WIRE and m.rx + m.dropped <= WIRE,
             "RX length, rejected bytes or peak depth")
    _require(not m.dropped or mode >= 3, "unexpected queue rejection")
    if mode == 4:
        _require(m.dropped == WIRE - m.rx and m.alerts <= m.irq_count,
                 "tagged admission accounting")
    if mode >= 3 and not m.timeout:
        _require(m.peak <= m.rx and bool(m.peak) == bool(m.rx), "queue depth")
    _require(m.timeout in (0, 1) and prev_end < m.start < m.end < h[29] and
             prev_ticks <= m.tick_start <= m.tick_end <= h[15], "time order")
    span = m.end - m.start
    frame = 10*h[7]
    _require(not m.idle_tick or m.start < m.idle_tick <= m.end, "IDLE timestamp")
    _require((m.rxcr, m.txcr, m.cr1, m.cr3) ==
             (0x801051f if dma else 0, 0x8000441,
              (0x200c, 0x203c, 0x201c, 0x201c, 0x201c)[mode], 0xc8 if dma else 0x88),
             "RX/TX configuration")
    _require(m.errors <= 15 and bool(m.errors & 8) == bool(m.ore_count)
             and m.ore_count <= WIRE and not (m.dma_errors & ~0xd0000), "error counters")
    _require(m.final_rx <= RING and m.final_tx <= WIRE and not (m.sr & ~0x3ff)
             and (m.sr & 15) == (m.sr & m.errors), "hardware counters")
    if not dma:
        _require(not (m.dma_irqs or m.dma_errors or m.reads or m.wake or m.final_rx),
                 "DMA activity in CPU mode")
    if not dma and m.ore_count:
        _require(m.ore_count <= WIRE-m.rx, "ORE count vs missing bytes")
    if mode == 1:
        _require(m.rx <= m.uart_irqs <= WIRE+1, "RXNE interrupts")
    if not mode:
        _require(not m.irq_count and not m.idle_iterations, "unexpected polling activity")
    if m.timeout:
        _require(span >= (WIRE+4)*frame + 3*16000, "premature timeout")
    else:
        _require(m.sr & 0xd0 == 0xd0 and m.dma == 0xc000000 and not m.final_tx,
                 "missing UART or TX completion")
        _require((WIRE+1)*frame <= m.idle_tick-m.start <= (WIRE+3)*frame+32000,
                 "IDLE vs wire time")
        # Short IRQs allow SysTick to run. Allow quantization at both ends,
        # except when RXNE saturation or timeout can coalesce timer ticks.
        if mode != 1:
            _require(abs(span-16000*(m.tick_end-m.tick_start)) <= 32000,
                     "DWT vs RTOS ticks")
        if dma:
            _require(m.wake == m.irq_count and 0 < m.reads <= m.wake, "DMA notification accounting")
            if not (m.errors or m.dma_errors):
                _require(m.final_rx == (-WIRE) % RING and m.uart_irqs == 1 and
                         0 < m.dma_irqs <= WIRE//(RING//2), "DMA completion")
    _require(data[TX_OFF:TX_OFF+WIRE] == TX and not any(data[TX_OFF+WIRE:RX_OFF]),
             "transmit vector")
    rx = data[RX_OFF:RX_OFF+m.rx]
    _require(not any(data[RX_OFF+m.rx:IRQ_OFF]), "unused RX bytes")
    durations = _interrupts(data, m)
    seqs = _sequences(rx)
    _packets(data, m, seqs)
    # Background-loop utilization is an estimate, unlike the IRQ cycle samples.
    idle = m.idle_iterations * h[30] / h[26]
    _require(idle + m.irq_sum < span*1.05, "impossible background/task budget")
    cpu_raw = 100*(1-idle/span)
    is_exact = rx == TX
    trial = dict(baud=h[6], brr=h[7], trial=number, repeat=repeat, mode_id=mode, mode=MODES[mode],
                 exact=is_exact, first_diff=_first_difference(rx), tx_bytes=WIRE, rx_bytes=m.rx,
                 missing_bytes=WIRE-m.rx, deletion_offsets=_offsets(rx), valid_frames=len(seqs),
                 app_frames=m.packets if mode == 4 else None,
                 elapsed_us=span/16, goodput_Bps=round(len(seqs)*PAYLOAD*CLOCK/span, 3),
                 raw_Bps=round(m.rx*CLOCK/span, 3), irq_count=m.irq_count,
                 irq_cycles=m.irq_sum, irq_max_cycles=m.irq_max, irq_max_us=m.irq_max/16,
                 irq_median_us=median(durations)/16 if durations else None,
                 irq_pct=round(100*m.irq_sum/span, 6), uart_irqs=m.uart_irqs, dma_irqs=m.dma_irqs,
                 reads=m.reads, cpu_pct=round(max(0, cpu_raw), 6), cpu_raw_pct=round(cpu_raw, 6),
                 idle_iterations=m.idle_iterations, calibration_cycles=h[30], calibration_loops=h[26],
                 buffer_bytes=m.ram_bytes, fifo_capacity=m.fifo_capacity, peak=m.peak,
                 dropped_bytes=m.dropped, uart_errors=m.errors, ore_count=m.ore_count,
                 dma_errors=m.dma_errors, invalid=m.invalid, alerts=m.alerts, markers=m.markers,
                 timeout=m.timeout)
    return trial, m.end, m.tick_end


def decode(blob, expected_baud=None, *, fast=False):
    """Return the fifteen trial records of one internally consistent UDRP capture."""
    _require(len(blob) == SIZE, "UDRP size")
    h = HEADER.unpack_from(blob)
    _require(h[:6] == (0x46524455 if fast else 0x50524455, 1, 2, RUNS, 0, CLOCK), "UDRP completion")
    rate = h[6]
    _require(rate in RATES and expected_baud in (None, rate)
             and h[7] == (CLOCK+rate//2)//rate, "nominal baud or BRR")
    _require(h[8] & 0xfff == 0x413 and h[9:12] == (SIZE, RING, FRAMES)
             and not h[13] and h[16:24] == (96, 96, 4, 80, 1000, 0xb0200, 2, 7)
             and all(0 < w <= 384 for w in h[24:26]) and h[26:29] == (8192, 1, 1)
             and not h[31], "device, kernel or mode")
    _require(h[26] <= h[30] <= 64*h[26] and h[30] < h[29], "background calibration")
    _require(_fnv(blob[128:]) == h[12], "capture checksum")
    _require(not any(blob[128+RUNS*STRIDE:]), "report padding")
    rows = []
    cycle, ticks = 0, h[14]
    for j in range(RUNS):
        start = 128+j*STRIDE
        try:
            row, cycle, ticks = _trial(blob[start:start+STRIDE], h, j, cycle, ticks)
        except ValueError as exc:
            raise ValueError(f"trial {j}: {exc}") from exc
        rows.append(row)
    _require(0 <= h[15]-ticks <= 1, "report end tick")
    return rows


def summarize(rows):
    """Group complete, nonduplicated sweeps. Count bytes/frames, take trial medians."""
    groups = defaultdict(list)
    for row in rows:
        groups[row["baud"], row["mode_id"]].append(row)
    rates = {rate for rate, _ in groups}
    _require(rates and set(groups) == {(b, i) for b in rates for i in range(len(MODES))},
             "incomplete mode matrix")
    result = []
    for (rate, mode), batch in sorted(groups.items()):
        _require(sorted(t["repeat"] for t in batch) == list(range(REPEATS))
                 and all(t["mode"] == MODES[mode] for t in batch), "repeat matrix")
        item = dict(baud=rate, brr=batch[0]["brr"], mode_id=mode, mode=MODES[mode],
                    repeats=len(batch), buffer_bytes=BUFFER_BYTES[mode],
                    irq_max_us=max(t["irq_max_us"] for t in batch),
                    app_frames=sum(t["app_frames"] for t in batch) if mode == 4 else None,
                    fifo_peak=max(t["peak"] for t in batch))
        for key in ("exact", "tx_bytes", "rx_bytes", "missing_bytes", "valid_frames",
                    "ore_count", "dropped_bytes", "timeout", "invalid", "alerts"):
            item[key] = sum(t[key] for t in batch)
        for key in ("cpu_pct", "irq_count", "irq_pct", "elapsed_us", "goodput_Bps", "raw_Bps"):
            values = [t[key] for t in batch]
            item[key] = median(values)
            item[key+"_min"], item[key+"_max"] = min(values), max(values)
        result.append(item)
    return result


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("files", type=Path, nargs="*")
    args = parser.parse_args(argv)
    archive = {ARCHIVE/f"{b}.bin": b for b in RATES}
    rows = []
    try:
        if not args.files:
            _require(set(ARCHIVE.glob("*.bin")) == set(archive), "incomplete UDRP archive")
            with (ARCHIVE/"sessions.csv").open(encoding="utf8", newline="") as stream:
                records = list(csv.DictReader(stream))
            digests = {r["session"]: r["capture_sha256"] for r in records}
            _require(len(records) == len(archive) and set(digests) == set(map(str, RATES)),
                     "UDRP manifest")
        for path in args.files or archive:
            with path.open("rb") as stream:
                raw = stream.read(SIZE+1)
            if not args.files:
                _require(sha256(raw).hexdigest() == digests[path.stem], f"{path.name}: digest")
            rows.extend(decode(raw, None if args.files else archive[path]))
        stats = summarize(rows)
    except (OSError, ValueError, csv.Error, KeyError) as exc:
        print(f"UDRP audit failed: {exc}", file=sys.stderr)
        return 1
    print("   baud  mode    exact   bytes RX/TX   frames IRQ med   max us   busy %")
    for r in stats:
        print(f"{r['baud']:7}  {r['mode']:<6}  {r['exact']:2}/{r['repeats']}"
              f"    {r['rx_bytes']:4}/{r['tx_bytes']:4}   {r['valid_frames']:2}/{r['repeats']*FRAMES}"
              f"   {r['irq_count']:5}   {r['irq_max_us']:6.2f}   {r['cpu_pct']:6.2f}")
    print(f"Validated {len(rows)} trial records. "
          f"Exact byte streams {sum(r['exact'] for r in rows)}/{len(rows)}, "
          f"timeouts {sum(r['timeout'] for r in rows)}.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
