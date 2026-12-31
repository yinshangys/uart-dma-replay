"""Decode actual captured bytes. No rebuilding RX from the transmitter."""
import csv
import hashlib
import json
from pathlib import Path
import statistics
import struct

from engine import SCHEMA, pattern, require, validate, save_trace, verdict

LENGTHS = (10, 11, 12, 20, 21, 22, 31, 41)
ERRORS = (
    "none", "wrong device family", "unexpected clock tree", "TXE timeout",
    "RX timeout, check PB6 to PB7 jumper", "DMA error", "UART error",
    "both IRQs did not become pending", "IRQ service timeout",
    "unexpected flag or order", "capture full", "NDTR changed while sampling",
    "DMA data differs from sent byte", "CPU fault", "PB6 does not idle high"
)
BAUDS = (9600, 19200, 38400, 57600, 115200)
SIZE = 64 + 16 * 512
ORDERS = ("dma-first", "idle-first")
METHODS = ("size", "ndtr")
KINDS = {1: "HT", 2: "TC", 3: "IDLE"}


def checksum(data):
    value = 2166136261
    for b in data:
        value = (value ^ b) * 16777619 & 0xffffffff
    return value


def expected_events(n, order):
    # Before the last half-lap the firmware services each DMA boundary immediately.
    last = n // 10 * 10
    def dma(boundary, at):
        return (at, 1, 10) if boundary % 20 else (at, 2, 20)
    prefix = [dma(k, k) for k in range(10, last, 10)]
    pair = [dma(last, n), (n, 3, n % 20 or 20)]
    return prefix + (pair[::-1] if order else pair)


def decode(data):
    require(len(data) == SIZE, "expected an 8256-byte SRAM capture")
    magic, version, state, completed, error, hz, brr, chip, dwt, digest, read_cost, *pad = \
        struct.unpack_from("<16I", data)
    single = magic == 0x39524455
    require((single or magic == 0x38524455) and version == 1, "invalid UDR8/UDR9 header")
    if state == 3:
        reason = ERRORS[error] if error < len(ERRORS) else "unknown"
        if single and error == 4:
            reason = "RX timeout on PB6 single-wire readback"
        raise ValueError(f"firmware error {error} after {completed} trials: {reason}")
    require((state, completed, error) == (2, 16, 0), "incomplete firmware run")
    require((chip & 0xfff) in (0x413, 0x421) and hz == 16000000, "unexpected board or clock")
    require(dwt in (0, 1), "invalid DWT flag")
    require(checksum(data[64:]) == digest, "payload checksum mismatch")
    simulated = chip >> 16 == 0xfeed
    origin = "ARM simulation" if simulated else "F4 SRAM capture"
    baud = None
    if single:
        baud = pad[0]
        require(not simulated and baud in BAUDS and pad[1:] == [2, 1, 1, 7],
                "bad PB6 mode, pull-up or alternate function")
        require(brr == (hz + baud//2)//baud, "wrong baud divider")
        origin = "USART1 PB6 single-wire / %d Bd" % baud
    else:
        require(brr == 833 and not any(pad), "bad UDR8 configuration")
    timing = bool(dwt and not simulated)
    rows, events, traces = [], [], {}
    last_tick = None
    for i in range(16):
        block = data[64+i*512:64+(i+1)*512]
        n, order, count, num_a, num_b, pending, dma, uart, rem, dp, up, *pad = \
            struct.unpack_from("<16I", block)
        require((n, order) == (LENGTHS[i//2], i%2), f"bad trial {i}")
        if single:
            require(pad == [0x201c, 0x48, 0x0800051f, brr, n], f"bad USART1 or DMA2 evidence {i}")
        else:
            require(not any(pad), f"non-zero UDR8 padding {i}")
        key = f"{n:02d}-{ORDERS[order]}"
        require((dp, up) == ((32, 16) if order else (16, 32)), f"bad priority {key}")
        require(pending == 0x4000020 and uart & 31 == 16 and
                dma == (1 << (20 if (n // 10) % 2 else 21)) and rem == 20 - n % 20,
                f"unconfirmed pending flags {key}")
        tx = block[64:64+n]
        expected = expected_events(n, order)
        require(count == len(expected) and max(num_a, num_b) <= 64, f"bad counts {key}")
        require(tx == pattern(n, 20), f"bad TX pattern {key}")
        ring = bytearray(20)
        for j, value in enumerate(tx):
            ring[j % 20] = value
        require(block[480:500] == ring, f"final DMA ring differs {key}")
        delivered = [block[112:112+num_a], block[176:176+num_b]]
        logs = [[], []]
        offset = [0, 0]
        for j in range(count):
            tick, irq, at, pos, ndtr, a, b, ca, cb, live = struct.unpack_from("<10I", block, 240+j*40)
            require((at, irq, pos) == expected[j], f"wrong IRQ sequence or position {key} event {j}")
            require(ndtr == live == 20 - at % 20 and a <= 20 and b <= 20,
                    f"inconsistent snapshot {key} event {j}")
            if timing and single:
                require(ca and cb and (last_tick is None or 0 < (tick - last_tick) % 2**32 < 2**31),
                        f"invalid DWT interval {key} event {j}")
                last_tick = tick
            for m, length in enumerate((a, b)):
                start = offset[m]
                offset[m] += length
                require(offset[m] <= len(delivered[m]), f"short RX buffer {key}")
                logs[m].append(dict(at=at, irq=KINDS[irq], pos=pos if m == 0 else 20-live or 20,
                                    ndtr=ndtr, reported_size=pos,
                                    out=delivered[m][start:offset[m]].hex()))
            events.append(dict(trial=key, index=j, irq=KINDS[irq], at=at, size=pos, ndtr=ndtr,
                               tick=tick if timing else None, size_bytes=a, ndtr_bytes=b,
                               size_cycles=ca if timing else None, ndtr_cycles=cb if timing else None))
        require(offset == [num_a, num_b], f"RX totals differ {key}")
        result = dict(trial=key, tx=n, irq_count=count, dma_priority=dp, uart_priority=up,
                      ispr1=pending, dma_lisr=dma, uart_sr=uart, pair_ndtr=rem)
        if single:
            result.update(cr1=pad[0], cr3=pad[1], dma_cr=pad[2], brr=pad[3], checked=pad[4])
        for m, method in enumerate(METHODS):
            decision = verdict(tx, delivered[m])
            label = key + "-" + method
            item = dict(schema=SCHEMA, name=origin + " / " + label, source=origin, ring=20,
                        adapter=method, bursts=[n], delay=0, ht_delay=0, tx=tx.hex(),
                        timing="observed", capture="UDR9" if single else "UDR8", events=logs[m], result=decision)
            validate(item)
            traces[label] = item
            result[method + "_rx"] = len(delivered[m])
            result[method + "_verdict"] = decision["kind"]
            result[method + "_first_difference"] = decision["offset"]
        rows.append(result)
    totals = {}
    for method in METHODS:
        totals[method + "_failures"] = sum(r[method + "_verdict"] != "pass" for r in rows)
        if timing:
            costs = [e[method + "_cycles"] for e in events]
            totals[method + "_cycles_median"] = statistics.median(costs)
            totals[method + "_cycles_max"] = max(costs)
    return dict(origin=origin, simulated=simulated, baud=baud, sha256=hashlib.sha256(data).hexdigest(),
                chip=hex(chip), hz=hz, brr=brr, timing=timing, read_cost=read_cost if timing else None,
                totals=totals, trials=rows, events=events, traces=traces)


def matches_reference(report):
    # Check every output handoff, not just the aggregate number of failed trials.
    for trace in report["traces"].values():
        tx = bytes.fromhex(trace["tx"])
        cursor = 0
        for e in trace["events"]:
            at = e["at"]
            if trace["adapter"] == "ndtr":
                expected = tx[cursor:at]
                cursor = at
            else:
                end = e["reported_size"]
                slots = range(cursor, end + (20 if end < cursor else 0))
                # Find the last written byte in each slot from the absolute TX index.
                ids = [at - 1 - ((at - 1 - j) % 20) for j in slots]
                expected = bytes(tx[j] if j >= 0 else 0 for j in ids)
                cursor = end
            if bytes.fromhex(e["out"]) != expected:
                return False
    return True


def export(report, dest):
    dest = Path(dest)
    dest.mkdir(parents=True, exist_ok=True)
    for group in ("events", "trials"):
        rows = report[group]
        with (dest / (group + ".csv")).open("w", newline="", encoding="utf8") as fp:
            writer = csv.DictWriter(fp, fieldnames=list(rows[0]), lineterminator="\n")
            writer.writeheader()
            writer.writerows(rows)
    for label, trace in report["traces"].items():
        save_trace(dest / "traces" / (label + ".json"), trace)
    from bench.page import render
    (dest / "replay.html").write_bytes(render(report).encode("utf8"))
    meta = {k: v for k, v in report.items() if k != "traces"}
    meta["matches_reference"] = matches_reference(report)
    (dest / "report.json").write_text(json.dumps(meta, indent=2) + "\n", encoding="utf8")
