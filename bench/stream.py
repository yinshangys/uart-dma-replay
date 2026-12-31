"""Decode the STM32F407 dual-DMA stress capture. Pure Python, offline."""
import csv
import itertools
import struct
from pathlib import Path

from bench.dump import checksum
from bench.stress_page import render
from engine import require

SIZE = 83840
BAUDS = (57600, 115200, 230400, 460800, 921600, 1000000)
HZ = 16000000
ERRORS = ("ok", "device", "clock", "DWT", "PB6 low", "DMA flags", "UART flags",
          "waiting for HT", "missing IDLE", "event capacity", "length", "fault", "early IDLE")


def schedule():
    for n in (20, 40, 80):
        h = n//2
        for d in (0, 1, h-2, h-1, h, h+1, n-1, n, 2*n, 15, 30):
            yield n, d, 243
    yield 20, 0, 16383


def budget(baud, latency_us, ring):
    """Strict service bound for even HT/TC rings and 8N1, no safety margin."""
    require(baud > 0 and latency_us >= 0, "need positive baud and nonnegative delay")
    require(2 <= ring <= 65534 and ring % 2 == 0, "need an even ring in 2..65534")
    minimum = 2*(baud*latency_us//10000000 + 1)
    return dict(minimum_even=minimum, fits=minimum <= ring,
                half_us=5000000*ring/baud)


def difference(tx, rx):
    return next((i for i, (a, b) in enumerate(itertools.zip_longest(tx, rx)) if a != b), -1)


def decode(data, repeat=1, baud=None):
    require(len(data) == SIZE, "expected an 83840-byte UD1A capture")
    h = struct.unpack_from("<32I", data)
    require(h[:2] == (0x41314455, 1), "unknown stress capture")
    if h[2] == 3:
        reason = ERRORS[h[4]] if h[4] < len(ERRORS) else "unknown"
        raise ValueError(f"firmware stopped after {h[3]} trials, code {h[4]} ({reason})")
    require(h[2:6] == (2, 34, 0, HZ), "incomplete stress capture")
    brr, chip, nominal, digest = h[6:10]
    require(chip & 0xfff == 0x413 and chip >> 16 != 0xfeed and nominal in BAUDS and
            (baud is None or nominal == baud) and brr == (HZ+nominal//2)//nominal,
            "wrong chip or baud divider")
    require(h[10:16] == (2, 1, 1, 7, 1, SIZE) and not any(h[16:]), "bad PB6 / DWT configuration")
    require(digest == checksum(data[128:]), "capture checksum mismatch")
    frame = 10*brr
    records, log = [], []
    last_tick = 0
    for j, (n, d, length) in enumerate(schedule()):
        a = 128+j*1536
        m = struct.unpack_from("<32I", data, a)
        long_run = j == 33
        space = 16384 if long_run else 256
        half = n//2
        at = half+d
        flag = 1 if at < n else 3
        count, start, edge, release = m[4:8]
        def check(value, message):
            require(value, f"trial {j} N={n} delay={d}: {message}")

        check(m[:3] == (n, d, length) and m[3] <= length, "bad trial or RX length")
        check(m[8:12] == (n-at%n, length-at-2, 1 << 26, flag << 20), "gate evidence")
        check(m[13:23] == (0xd0, 0, 0x0c000000, 0, n-length%n,
                            0x0801051f, 0x08000441, 0x201c, 0xc8, brr), "DMA / UART evidence")
        check(last_tick < start < edge <= release <= m[25] < m[12], "DWT order")
        check(abs((edge-start)-(half+1)*frame) < frame and
              abs((m[12]-start)-(length+2)*frame) < frame and
              0 <= release-edge-d*frame < frame and 0 <= m[25]-edge-d*frame < frame,
              "unexpected serial duration or gate interval")
        last_tick = m[12]
        check(m[26:30] == (n-at%n, flag, at%n, length-at-2), "first ISR snapshot")
        check(m[24] == int(at >= n) and m[23] > 0, "missing / extra coalesced flags")
        # The first IRQ can cover several half laps. Later boundaries keep coming.
        kinds = [flag] + [1 if k%2 else 2 for k in range(at//half+1, length//half+1)] + [4]
        check(count == len(kinds) and m[30:] == (sum(k & 1 for k in kinds),
              sum((k >> 1) & 1 for k in kinds)), "HT / TC / IDLE counts")
        tx = data[a+128:a+128+length]
        rx = data[a+128+space:a+128+space+m[3]]
        check(tx == bytes((19+73*i+13*(i>>8)) & 255 for i in range(length)), "TX pattern")
        check(not any(data[a+128+length:a+128+space]) and
              not any(data[a+128+space+m[3]:a+128+2*space]), "nonzero TX/RX padding")
        tail = a+128+2*space
        ring = bytearray(n)
        for i, v in enumerate(tx):
            ring[i % n] = v
        check(data[tail:tail+n] == ring and not any(data[tail+n:tail+128]), "final RX DMA ring")
        cursor = used = last_progress = slowest = 0
        previous = release
        if not long_run:
            for i, expected in enumerate(kinds):
                tick, irq, rem, left, copied, cycles = struct.unpack_from("<6I", data, a+768+24*i)
                check(irq == expected and previous < tick and cycles > 0, "event sequence / clock")
                # USART normally has a byte in the shift register and one in DR.
                # This is *verified* against RX NDTR and timestamps, not used by the C consumer.
                progress = length if irq == 4 else length-left-2
                check(last_progress < progress <= length and rem == n-progress%n, "TX vs RX position")
                if i == 0:
                    check((tick, rem, irq, copied, left) == tuple(m[25:30]), "first event mismatch")
                if irq == 4:
                    check(left == 0 and m[12] <= tick < m[12]+2*frame, "invalid tail")
                else:
                    boundary = (at//half+i)*half
                    check(boundary <= progress < boundary+half and
                          abs(tick-start-(progress+1)*frame) < 2*frame, "boundary / wire time")
                check(copied == (n-rem-cursor) % n, "cursor arithmetic")
                cursor = (n-rem) % n
                log.append(dict(baud=nominal, repeat=repeat, ring=n, delay=d, event=i,
                                tick=tick, flags=irq, rx_ndtr=rem, tx_ndtr=left, copied=copied,
                                cycles=cycles, progress=progress, offset=used,
                                payload=rx[used:used+copied].hex()))
                used += copied
                last_progress, previous, slowest = progress, tick+cycles, max(slowest, cycles)
            check(used == len(rx) and m[23] == slowest and not any(data[a+768+24*count:a+1536]),
                  "event totals or padding")
        row = dict(baud=nominal, brr=brr, repeat=repeat, ring=n, delay=d, tx=length, rx=len(rx),
                   irq_count=count, first_ndtr=m[26], first_copied=m[28], first_cycles=m[25]-edge,
                   first_flags=m[27], first_diff=difference(tx, rx), max_copy_cycles=m[23],
                   duration_cycles=m[12]-start, matches_model=rx == tx[at//n*n:])
        if not long_run:
            row.update(tx_hex=tx.hex(), rx_hex=rx.hex())
        records.append(row)
    return records[:-1], records[-1], log


def save(rows, long_runs, events, destination):
    dest = Path(destination)
    dest.mkdir(parents=True, exist_ok=True)
    for name, table in (("trials", rows), ("endurance", long_runs), ("events", events)):
        with (dest / (name+".csv")).open("w", encoding="utf8", newline="") as f:
            writer = csv.DictWriter(f, fieldnames=list(table[0]), lineterminator="\n")
            writer.writeheader()
            writer.writerows(table)
    (dest / "stress.html").write_bytes(render(rows, long_runs).encode("utf8"))
    keys = {(r["baud"], r["ring"], r["delay"]) for r in rows}
    failed = {(r["baud"], r["ring"], r["delay"]) for r in rows if r["first_diff"] >= 0}
    print(f"{len(rows)} short transfers, {len(keys)} unique settings, {len(failed)} with byte differences")
    print(f"{len(long_runs)} long transfers, {sum(r['tx'] for r in long_runs)} TX bytes, "
          f"{sum(r['first_diff'] >= 0 for r in long_runs)} with byte differences")
    print(f"Recorded IRQs: {sum(r['irq_count'] for r in rows+long_runs)}. Output: {dest}")
    good = all(r["matches_model"] for r in rows + long_runs)
    print("All handoffs concatenated per run match the wrap model." if good else "Observed bytes differ from wrap model.")
    return 0 if good else 1
