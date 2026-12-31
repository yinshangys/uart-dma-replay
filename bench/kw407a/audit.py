"""Offline, standard-library audit of the KW407A UDR9 single-wire captures.

Usage: python audit.py [19200-r1.bin 19200-r2.bin ...]
Without arguments, read all *-r*.bin files beside this script. Reconstruct
each byte independently from the experiment specification. A successful
audit checks internal consistency, not the provenance of the raw files.
"""
import argparse
from collections import Counter
from pathlib import Path
import re
from statistics import median
import struct
import sys


LENGTHS = (10, 11, 12, 20, 21, 22, 31, 41)
HT, TC, IDLE = 1, 2, 3
CLOCK = 16_000_000
HEADER = struct.Struct("<16I")
EVENT = struct.Struct("<10I")
ROW = 512
N = 20


def check(condition, message):
    if not condition:
        raise ValueError(message)


def fnv1a(data):
    value = 2166136261
    for byte in data:
        value = ((value ^ byte) * 16777619) & 0xffffffff
    return value


def expected_events(n, idle_first):
    """Use absolute byte offsets instead of reproducing the C cursor math."""
    boundary = n // 10 * 10
    for end in range(10, boundary, 10):
        yield (HT if end % N else TC), end, end
    final = [(HT if boundary % N else TC, n, boundary), (IDLE, n, n)]
    yield from (reversed(final) if idle_first else final)


def audit(raw, name=""):
    check(len(raw) == 64 + 16 * ROW, "wrong capture size")
    h = HEADER.unpack_from(raw)
    check(h[:6] == (0x39524455, 1, 2, 16, 0, CLOCK),
          "expected UDR9 v1, complete, no errors, 16 MHz")
    check(h[7] & 0xfff == 0x413 and h[7] >> 16 != 0xfeed, "unexpected chip marker")
    check(h[8] == 1 and h[10] > 0, "missing DWT baseline")
    check(fnv1a(raw[64:]) == h[9], "FNV-1a mismatch")
    baud = h[11]
    check(baud > 0, "missing baud")
    brr = (CLOCK + baud // 2) // baud
    check(16 <= brr <= 65535 and h[6] == brr, "invalid BRR")
    label = re.fullmatch(r"(\d+)-r\d+\.bin", name)
    check(not label or int(label[1]) == baud, "filename baud mismatch")
    check(h[12:] == (2, 1, 1, 7), "PB6 must be AF7, open drain with pull-up")

    counts = Counter(files=1)
    costs = ([], [])
    last_tick = last_cost = 0
    for i in range(16):
        start = 64 + ROW * i
        row = raw[start:start+ROW]
        words = HEADER.unpack_from(row)
        n, reverse = LENGTHS[i//2], i % 2
        schedule = list(expected_events(n, reverse))
        tag = f"trial {i+1}"
        check(words[:3] == (n, reverse, len(schedule)), tag + " input/order/count")
        # DMA2 Stream 2, USART1. No UART error or byte waiting in DR.
        flag = 1 << (20 if n//10 % 2 else 21)
        check(words[5:9] == (0x04000020, flag, 0xd0, N-n%N),
              tag + " IRQ pending mask, DMA flags, USART SR or pair NDTR")
        prio = (32, 16) if reverse else (16, 32)
        check(words[9:11] == prio, tag + " NVIC priorities")
        check(words[11:] == (0x201c, 0x48, 0x0800051f, brr, n),
              tag + " CR1/CR3, stream CR, BRR or per-byte checks")
        tx = bytes((19 + 73*(j%N) + 2*(j//N)) & 255 for j in range(n))
        check(row[64:112] == tx.ljust(48, b"\0"), tag + " TX")
        ring = bytearray(N)
        for j, byte in enumerate(tx):
            ring[j%N] = byte
        check(row[480:] == ring + bytes(12), tag + " final ring or padding")

        # Every early callback consumes a true boundary. Only the last pair
        # can move Size backwards. The DMA buffer is stable across that pair.
        previous_edge = previous_at = used_a = used_b = 0
        for j, (kind, at, edge) in enumerate(schedule):
            where = f"{tag}, event {j+1}"
            ev = EVENT.unpack_from(row, 240 + j*EVENT.size)
            tick, irq, progress, pos, rem, a, b, ca, cb, live = ev
            check((irq, progress, pos) == (kind, at, edge % N or N),
                  where + " order, progress or Size")
            check(rem == live == N-at%N, where + " NDTR")
            check(ca > h[10] and cb > h[10], where + " DWT cycle count")
            # A conservative 8 data-bit periods per newly sent byte also
            # distinguishes serial traffic from immediate RAM-only dispatch.
            check(tick > last_tick and tick-last_tick > last_cost and
                  tick-last_tick >= 8*brr*(at-previous_at),
                  where + " implausible DWT intervals")
            last_tick, last_cost = tick, ca+cb
            costs[0].append(ca)
            costs[1].append(cb)

            if edge < previous_edge:
                by_size = bytes(ring[k%N] for k in range(previous_edge, edge+N))
            else:
                by_size = tx[previous_edge:edge]
            by_ndtr = tx[previous_at:at]
            check((a,b) == (len(by_size), len(by_ndtr)), where + " handoff sizes")
            check(row[112+used_a:112+used_a+a] == by_size, where + " Size payload")
            check(row[176+used_b:176+used_b+b] == by_ndtr, where + " NDTR payload")
            used_a += a
            used_b += b
            previous_edge, previous_at = edge, at
        check(words[3:5] == (used_a, used_b) and used_b == n, tag + " totals")
        check(not any(row[112+used_a:176] + row[176+used_b:240] +
                      row[240+len(schedule)*EVENT.size:480]), tag + " unused slots")
        counts.update(trials=1, events=len(schedule), tx=n, size=used_a, ndtr=used_b)
        counts["idle_first" if reverse else "dma_first"] += int(row[112:112+used_a] != tx)
        counts["ndtr_diff"] += int(row[176:176+used_b] != tx)
    return baud, counts, costs


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("files", nargs="*", type=Path)
    paths = parser.parse_args().files or sorted(Path(__file__).resolve().parent.glob("*-r*.bin"))
    if not paths:
        parser.error("no *-r*.bin captures found")
    total = Counter()
    seen = set()
    contents = set()
    for path in paths:
        try:
            check(path.resolve() not in seen, "repeated input path")
            seen.add(path.resolve())
            with path.open("rb") as stream:
                raw = stream.read(64 + 16*ROW + 1)
                baud, counts, costs = audit(raw, path.name)
                contents.add(raw)
        except (OSError, ValueError) as exc:
            print(f"FAIL {path}: {exc}", file=sys.stderr)
            return 1
        total.update(counts)
        print(f"OK {path.name} {baud} baud | DWT raw median cycles "
              f"Size {median(costs[0]):g}, NDTR {median(costs[1]):g}")
    print(f"{total['files']} files, {total['trials']} trials, {total['events']} IRQs | "
          f"bytes TX {total['tx']}, Size {total['size']}, NDTR {total['ndtr']}")
    print(f"{len(contents)} byte-distinct captures. File totals include identical repeats.")
    half = total["trials"] // 2
    print(f"Byte differences | Size DMA-first {total['dma_first']}/{half}, "
          f"Size IDLE-first {total['idle_first']}/{half}, "
          f"NDTR {total['ndtr_diff']}/{total['trials']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
