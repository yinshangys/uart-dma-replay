"""Decode UDR2. The isolated gate delays RX DMA IRQ #1, never the TX DMA."""
import struct

from bench.dump import checksum
from bench.rtos_decode import _task_reads, pattern
from engine import require


QUARTERS = (0, 4, 64, 128, 192, 240, 244, 248, 249, 250, 251, 252, 253, 254, 255, 256, 260, 320)
SHORT, SIZE, RING = 1027, 97928, 128
MASK = 0xffffffff
RATES = (115200, 460800, 1000000)
MONITOR_RATES = (230400, 500000, 921600)


def decode(data, baud=None, phase=None):
    require(len(data) == SIZE, "wrong UDR2 length")
    h = struct.unpack_from("<32I", data)
    rate, brr, shift = h[6], h[7], h[30]
    require(h[:6] == (0x32524455, 1, 2, 18, 0, 16000000) and
            h[8] & 0xfff == 0x413 and h[9:12] == (SIZE, 0, 0) and not h[13],
            "incomplete UDR2 run or invalid MCU")
    monitored = rate in MONITOR_RATES
    require((rate in RATES or (monitored and shift == 1)) and brr == (16000000+rate//2)//rate and shift in range(3) and
            (baud is None or baud == rate) and (phase is None or phase == shift),
            "wrong IRQ delay build or phase")
    require(h[16:24] == (96, 96, 4, 80, 1000, 0xb0200, 2, 7) and
            all(0 < w < 256 for w in h[24:27]) and h[27:29] == (1, 1) and h[31] == int(monitored),
            "FreeRTOS, stack or GPIO configuration")
    require(h[15] > h[14] and abs(h[29]-(h[15]-h[14])*16000) < 4000000, "global ticks")
    require(checksum(data[128:]) == h[12], "UDR2 checksum")
    tx = pattern(16387)
    require(data[32384:48771] == tx and not any(data[48771:]), "TX or unused SRAM changed")
    frame, prev_end, prev_tick = 10*brr, 0, h[14]
    rows = []
    for j, q in enumerate(QUARTERS):
        def check(ok, reason):
            require(ok, f"{rate} Bd p{shift} trial {j+1}: {reason}")

        base = 128 + j*1792
        m = struct.unpack_from("<32I", data, base)
        g = struct.unpack_from("<20I", data, base+1712)
        _, edge, release, before, txleft, status, pending, copied, pushed, systick = g[:10]
        check(m[:3] == (512, 0, SHORT) and m[3] <= SHORT and m[4] in (16, 17) and
              1 <= m[5] <= m[4] == m[10] and m[8:10] == (0, 0), "fixed load, counts")
        check(m[13:17] == (0xd0, 0xc000000, 125, 0) and m[18] == 1 and
              m[21:26] == (0x201c, 0xc8, 0x8000441, 0x801051f, brr), "device state")
        check(prev_end < m[6] < m[7] < h[29] and m[17] == m[7]-m[6] and
              abs(m[17]-(SHORT+2)*frame) < 4096 and prev_tick <= m[29] <= m[30] <= h[15]
              and abs((m[30]-m[29])*16000-m[17]) < 32000, "duration or ticks")
        prev_end, prev_tick = m[7], m[30]
        check(g[0] == q and systick < 16000 and not any(g[12 if monitored else 10:]) and
              status in (1<<20, 3<<20) and pending == 1<<26, "pending RX interrupt")
        check(0 <= edge-m[6]-65*frame < 2*frame and 0 <= release-edge-q*frame//4 < 2*frame
              and 0 < m[26]-release < 2*frame, "gate timing")
        gate_at = 64+(64-before) % RING
        check(before <= RING and SHORT-txleft-gate_at in (2, 3) and
              abs(4*(gate_at-64)-q) <= 8 and (gate_at < RING or status == 3<<20),
              "counter at unmask")
        ticks, events, delivered = [], [], bytearray()
        previous, peak, dropped, first_drop = 0, 0, 0, MASK
        merged = m[4] == 16
        for i in range(m[4]):
            tick, flags, rem, left, record = struct.unpack_from("<5I", data, base+1156+20*i)
            accepted, depth = record & 65535, record >> 16
            check((ticks[-1] if i else release) < tick and rem <= RING, "IRQ timestamp or NDTR")
            if i == m[4]-1:
                check((tick, flags, rem, left) == (m[7], 4, 125, 0), "IDLE")
                at = SHORT
            else:
                # First sample is in [64, 192) by construction. The remaining
                # IRQs service their own half, including any separately pending TC.
                boundary = (i+1+int(i > 0 and merged))*64
                expected = 3 if not i and merged else (1 if boundary % RING else 2)
                at = boundary + (-rem-boundary) % RING
                check(flags == expected and (not i or at-boundary < 64) and
                      previous <= at <= SHORT, "HT/TC sequence")
                check(0 <= SHORT-left-min(SHORT, at+2) <= 1 and
                      abs(tick-m[6]-(at+1)*frame) < 2*frame, "TXLEFT or wire time")
                if not i:
                    check(m[26] == tick and gate_at <= at <= gate_at+3 and
                          (not merged or at >= RING) and (status == 1<<20 or merged),
                          "first observation")
            # NDTR alone aliases an entire lap. Reconstruct exactly what was
            # presented to the queue, retaining a separate count for refusals.
            offered = (at-previous) % RING
            check(accepted in (0, offered) and accepted <= depth <= 512, "FIFO admission")
            if accepted:
                delivered.extend(tx[at-accepted:at])
            elif offered:
                check(depth+offered > 512, "unnecessary FIFO refusal")
                dropped += offered
                first_drop = min(first_drop, at-offered)
            peak = max(peak, depth)
            events.append(dict(at=at, flags=flags, ndtr=rem, tx_left=left, depth=depth,
                               accepted=accepted, us=(tick-m[6])/16))
            ticks.append(tick)
            previous = at
        check(ticks[0] < copied < pushed < min(ticks[1], m[28]), "first ISR copy and queue timing")
        alarm = None
        if monitored:
            # A one in valid_mask means that this and all prior checks passed.
            checks = (1 << (m[4]-1))-1
            check(g[10] == checks and g[11] <= checks and not (g[11] & (g[11]+1)),
                  "incomplete or non-latching monitor")
            alarm = g[11] != checks
        check((peak, dropped, first_drop) == (m[11], m[12], m[31]), "queue counters")
        check(not any(data[base+1156+20*m[4]:base+1496]) and
              not any(data[base+1496+12*m[5]:base+1712]) and
              not any(data[base+128+m[3]:base+1156]), "unused event or RX data")
        reads, _ = _task_reads(data, base, m, events, ticks, frame, tx, check)
        rx = data[base+128:base+128+m[3]]
        bad = [k for k in range(SHORT) if k >= len(rx) or tx[k] != rx[k]]
        check(m[19] == len(bad) and m[20] == (bad[0] if bad else MASK), "firmware comparison")
        first = events[0]
        lap = first["at"] >= RING
        check(len(delivered) == m[3] and m[3]+dropped+RING*lap == SHORT, "byte accounting")
        reason = ("copy_difference" if rx != delivered else "fifo" if dropped else
                  "joined" if merged else "split" if lap else "exact")
        rows.append(dict(baud=rate, phase=shift, trial=j+1, hold=q/4, frame_us=frame/16,
                         alarm=alarm, first_alarm=(g[11].bit_count()+1 if alarm else None),
                         systick=systick, gate_at=gate_at, gate_flags=status>>20,
                         service_us=(ticks[0]-edge)/16, release_us=(release-edge)/16,
                         copy_us=(copied-ticks[0])/16, push_us=(pushed-copied)/16,
                         first_at=first["at"], flags=first["flags"], ndtr=first["ndtr"],
                         first_bytes=first["accepted"], peak=peak, dropped=dropped,
                         tx=SHORT, rx=m[3], first_diff=bad[0] if bad else -1,
                         lost_cursor=RING*lap, outcome=reason, irq_count=m[4], read_count=m[5],
                         events=events, reads=reads, rx_hex=rx.hex()))
    return rows
