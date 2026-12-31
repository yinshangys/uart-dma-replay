"""Frame-by-frame disposition of a validated UDR3 report, using absolute TX offsets."""
from bench.rtos import recovery_audit as abi
from bench.rtos_decode import _fifo_order
from engine import require
from serial_link import make_stream, decode_frame, WIRE_BYTES

RATES, SIZE = abi.RATES, abi.SIZE
CLEAN = make_stream()
CASES = (
    "起始对照", "首次中断延迟 32", "首次中断延迟 64", "首次中断延迟 80",
    "中段中断延迟 80", "两次中断延迟 80", "首次中断延迟 144", "单帧 CRC 错误",
    "连续两帧 CRC 错误", "分隔符损坏", "任务停顿 352", "任务停顿 512",
    "中断延迟与 CRC 错误", "任务停顿与 CRC 错误", "CRC 与分隔符损坏", "末尾对照",
)


def _trace(data, m, period):
    # Infer the lap nearest the DWT wire time, separately from TXLEFT in the audit.
    events, reads = [], []
    before = 0
    for k in range(m.count):
        enter, sample, flags, rem, left, event, n, depth = abi.IRQ.unpack_from(data, 2264+32*k)
        estimate = (sample-m.start)/period-1
        pos = (-rem) % abi.RING
        at = pos + abi.RING*round((estimate-pos)/abi.RING)
        require(before < at <= m.tx and (abs(estimate-at) < 2 or flags == 4), "RX lap")
        action = ("accept", "dma", "fifo")[event & 255]
        require(n == (at-before if action == "accept" else 0), "admission vs wire time")
        events.append(dict(irq=k, enter_us=(enter-m.start)/16, us=(sample-m.start)/16,
                           flags=("","HT","TC","HT+TC","IDLE")[flags], ndtr=rem, tx_left=left,
                           start=before, end=at, action=action, marker=event >> 8,
                           accepted=n, depth=depth))
        before = at
    for k in range(m.reads):
        tick, signals, got, start = abi.READ.unpack_from(data, 3032+16*k)
        reads.append(dict(read=k, us=(tick-m.start)/16, signals=signals, got=got, offset=start))
    _fifo_order(events, reads, require)
    return events, reads


def _frames(data, m, events):
    # Independent oracle: paint rejected TX intervals, then mask the post-gap
    # fragment up to and including the first received delimiter. No task state.
    tx = data[128:128+m.tx]
    states = ["ok"]*abi.N
    for e in events:
        if e["action"] != "accept":
            for seq in range(e["start"]//WIRE_BYTES, (e["end"]-1)//WIRE_BYTES+1):
                states[seq] = e["action"]
        if e["marker"]:
            end = tx.index(b"\0", e["start"])
            for seq in range(e["start"]//WIRE_BYTES, end//WIRE_BYTES+1):
                if states[seq] == "ok":
                    states[seq] = "sync"
    frames = []
    delivered = 0
    for seq in range(abi.N):
        start, stop = WIRE_BYTES*seq, WIRE_BYTES*(seq+1)
        if tx[stop-1]:
            states[seq:seq+2] = ["delimiter"]*2
        elif tx[start:stop] != CLEAN[start:stop]:
            states[seq] = "crc"
        time = None
        if states[seq] == "ok":
            expected, body = decode_frame(tx[start:stop-1])
            tick, got, length, _, packet = abi.PACKET.unpack_from(data, 3416+56*delivered)
            require(got == expected == seq and packet[:length] == body, "wrong application frame")
            time = (tick-m.start)/16
            delivered += 1
        frames.append(dict(seq=seq, state=states[seq], start=start, end=stop, us=time))
    require(delivered == m.packets and states[-1] == "ok", "delivery or final recovery")
    return frames


def _recoveries(frames, events):
    # Locate the first valid sequence AFTER each affected range. An older
    # packet waiting in the FIFO may be logged after the alarm timestamp.
    gaps = []
    start = None
    for f in frames:
        if f["state"] != "ok":
            if start is None:
                start = f["seq"]
        elif start is not None:
            alarm = next((e for e in events if e["action"] != "accept" and
                          start*WIRE_BYTES <= e["start"] < f["start"]), None)
            t = alarm["us"] if alarm else None
            lag = f["us"]-t if alarm else None
            require(lag is None or lag > 0, "packet before alarm")
            backlog = sum(p["us"] is not None and p["us"] > t for p in frames[:start]) if alarm else 0
            gaps.append(dict(first=start, last=f["seq"]-1, resume=f["seq"],
                             alarm_us=t, resume_us=f["us"], latency_us=lag, backlog=backlog))
            start = None
    return gaps


def decode(blob, expected_baud=None):
    baud, stats = abi.audit(blob)
    require(expected_baud in (None, baud), "unexpected UDR3 baud")
    div = abi.HEADER.unpack_from(blob)[7]
    rows = []
    for index, case in enumerate(CASES):
        a = 128+index*abi.STRIDE
        data = blob[a:a+abi.STRIDE]
        m = abi.Meta(*abi.HEADER.unpack_from(data))
        events, reads = _trace(data, m, div*10)
        frames = _frames(data, m, events)
        gaps = _recoveries(frames, events)
        dma, fifo = (sum(e["end"]-e["start"] for e in events if e["action"] == why)
                     for why in ("dma", "fifo"))
        require(m.rx+dma+fifo == m.tx, "byte conservation")
        rows.append(dict(baud=baud, brr=div, trial=index, case=case, capacity=m.capacity,
                         peak=m.peak, tx=m.tx, rx=m.rx, dma_bytes=dma, fifo_bytes=fifo,
                         alerts=m.alerts, refusals=m.refusals, markers=m.markers, invalid=m.invalid,
                         packets=m.packets, omitted=abi.N-m.packets, recoveries=len(gaps),
                         elapsed_us=(m.last_parse-m.start)/16, events=events, reads=reads,
                         frames=frames, gaps=gaps))
    for k in ("tx", "rx", "packets", "dma_bytes", "fifo_bytes", "markers", "invalid"):
        require(sum(r[k] for r in rows) == stats[k], "audit mismatch: "+k)
    require(sum(r["recoveries"] for r in rows) == stats["recovered"], "recovery count")
    return rows
