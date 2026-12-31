"""Check the continuous 1 MBd test, including independent TX and payload digests."""
from struct import unpack_from
from bench.dump import checksum
from engine import require
from serial_link import _encode_frame, decode_frame

WIRE = 41984
RUNS = 256
HALF = 64
HALVES = WIRE // HALF
# USART_SR[9:4] may vary. The low four bits are errors and the high bits reserved.
SR_ALLOWED = 0x3f0
MAGIC = {"soak": 0x53524455, "port": 0x41524455}


def reference():
    # Intentionally flip an encoded CRC bit and replace a delimiter. Derive
    # application output from the resulting stream, not the firmware counters.
    tx = bytearray()
    for seq in range(1024):
        encoded = bytearray(_encode_frame(seq))
        if seq in (8, 268, 269):
            encoded[-1] ^= 1
        tx.extend(encoded)
        tx.append(int(seq == 718))
    good, invalid, resumed, gap = [], 0, [], False
    digest = 2166136261
    for raw in tx.split(b"\0")[:-1]:
        try:
            seq, data = decode_frame(raw)
        except ValueError:
            invalid += 1
            gap = True
            continue
        if gap:
            resumed.append(seq)
        gap = False
        good.append(seq)
        for u in (seq, *data):
            digest = ((digest ^ u) * 16777619) & 0xffffffff
    require(len(tx) == WIRE and len(good) == 1019 and invalid == 4
            and resumed == [9, 270, 720], "unexpected reference stimulus")
    return tx, checksum(tx), digest


def decode(blob, expected_baud=1000000, *, kind="soak"):
    require(len(blob) == 97928, "wrong continuous report size")
    h = unpack_from("<32I", blob)
    require(kind in MAGIC and h[:8] == (MAGIC[kind], 1, 2, RUNS, 0, 16000000, 1000000, 16)
            and h[6] == expected_baud, "wrong image, line rate or partial run")
    require(h[8] & 0xfff == 0x413 and h[9:12] == (len(blob), 128, 1024)
            and h[12] == checksum(blob[128:]) and h[13] == 0, "device, FNV or assertion")
    require(h[16:24] == (96, 96, 4, 80, 1000, 0xb0200, 2, 7)
            and all(0 < v <= 384 for v in h[24:26]) and h[26:29] == (0, 1, 1)
            and h[30:] == (0, 0), "RTOS, stack or GPIO state")
    tx, wire_digest, app_digest = reference()
    require(blob[128:128+WIRE] == tx, "TX differs from test vector")
    end = 128+WIRE+RUNS*64
    m = unpack_from("<16I", blob, end)
    require(not any(blob[end+64:]), "soak padding")
    require(m[2:6] == (0x801051f, 0x8000541, 0x200c, 0xc8) and m[6] in (0, 1 << 20, 1 << 21)
            and m[7] == 0xc000000 and m[11] == WIRE*RUNS and not (m[13] & ~SR_ALLOWED)
            and not m[15], "peripheral state or mismatches")
    require(m[0] < m[1] < h[29] and abs((h[15]-h[14])*16000-(m[1]-m[0])) < 32000,
            "DWT vs scheduler")
    # The circular transmitter can run ahead of the completed RX snapshot.
    # Its guard tail is outside the measured prefix. Check both DMA counters.
    extra = m[1]-m[0]-WIRE*RUNS*160
    require(0 < m[8] <= 128 and 0 < m[9] <= WIRE and m[14] == (WIRE-m[9]) % WIRE
            and 0 < m[14] < 512 and abs(m[14]*160-extra) < 1600
            and (m[14]+m[8]) % 128 in range(1, 9), "invalid trailing progress")
    # RX NDTR is sampled just before the status flags, after disabling RX
    # requests. Allow one last in-flight byte to set the next boundary flag.
    # No IRQ on this path can advance by two halves without an alert.
    tail_rx = m[14] - (m[14]+m[8]) % 128
    served = m[10] - RUNS*HALVES
    pending = int(m[6] != 0)
    next_flag = 1 << (20 + (served & 1))
    require(0 <= served and (not pending or m[6] == next_flag)
            and tail_rx//HALF <= served+pending <= (tail_rx+pending)//HALF,
            "trailing IRQ boundaries or flags")
    prev_tick, prev_irq, prev_pops, peak = m[0], 0, 0, 0
    rows = []
    for k in range(RUNS):
        s = unpack_from("<16I", blob, 128+WIRE+k*64)
        require(s[0] == k and s[2:9] == (WIRE, 1019, 4, 3, 0, wire_digest, app_digest)
                and s[12:15] == (0, 0, 0) and not (s[15] & ~SR_ALLOWED), f"period {k}: stream or frame result")
        ticks = s[1]-m[0]-(k+1)*WIRE*160
        require(prev_tick < s[1] < m[1] and 0 <= ticks < 512*160,
                f"period {k}: wire time")
        # Every nonempty read is bounded by the producer's high-water mark.
        # Within a period, a read drains all available bytes or completes the
        # period. Only the first read can draw on an earlier IRQ snapshot.
        pops = s[10] - prev_pops
        require(prev_irq < s[9] <= m[10] and s[9] >= (k+1)*HALVES
                and max(peak, HALF) <= s[11] <= m[12] <= 512
                and pops*s[11] >= WIRE and pops <= s[9]-prev_irq+int(k > 0)
                and abs((s[9]-(k+1)*HALVES)*HALF - ticks/160) < 80,
                f"period {k}: IRQ or queue progress")
        rows.append(dict(path=kind, period=k, bytes=s[2], frames=s[3], rejected_blocks=s[4],
                         recovered=s[5], byte_mismatches=s[6], raw_hash=s[7], frame_hash=s[8],
                         irq=s[9]-prev_irq, reads=s[10]-prev_pops, peak_slots=s[11],
                         elapsed_us=(s[1]-prev_tick)/16, elapsed_total_us=(s[1]-m[0])/16,
                         guard_bytes=m[14] if k == RUNS-1 else 0))
        prev_tick, prev_irq, prev_pops, peak = s[1], s[9], s[10], s[11]
    require(0 <= m[10]-prev_irq <= 1 and m[12] == peak and m[1]-prev_tick < 4096,
            "unexplained tail")
    return rows
