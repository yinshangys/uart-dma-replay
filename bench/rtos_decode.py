"""Decode the FreeRTOS capture and keep byte discrepancies distinct from bad evidence."""
import csv
import heapq
import itertools
import struct
from pathlib import Path
from bench.dump import checksum
from bench.rtos_page import render
from diagnose import diagnose_bytes
from engine import require

RATES = (115200, 460800, 1000000)
SIZE = 97928
DELAYS = (0, 32, 96, 224, 480, 736)
MODES = {0: "notify", 128: "fifo128", 512: "fifo512", 1024: "fifo1024"}
LONG = 16387
LENGTH = 1027
CLOCK = 16000000
ERRORS = ("ok", "chip", "clock", "DWT", "PB6 low", "DMA", "USART", "IRQ sequence",
          "timeout", "callback count", "capacity", "fault", "early IDLE",
          "FreeRTOS assert", "stack overflow", "scheduler failed", "NVIC priority")


def pattern(n, seed=0):
    return bytes((19+73*i+13*(i>>8)+37*seed) & 255 for i in range(n))


def delta(a, b):
    return (a-b) & 0xffffffff


def _fifo_order(events, reads, check):
    """Walk IRQs and task entries in DWT order (us is an exact multiple of 1/16).

    The task samples write_pos *after* logging its timestamp. During its copy
    more IRQs may append data, but the old read_pos remains visible until the
    whole pop completes. The next task entry implies that completion.
    """
    written = popped = released = 0
    sampled = True
    for row in heapq.merge(events, reads, key=lambda r: r["us"]):
        if "got" in row:
            check(sampled, "impossible read snapshot")
            released = popped
            popped += row["got"]
            sampled = popped == written
        else:
            written += row["accepted"]
            visible = written - row["depth"]
            check(visible == released or (sampled and visible == popped),
                  "consumer release order")
            released = visible
            # An IRQ between the task timestamp and its write_pos load can
            # supply the rest of this pop, but never a fraction of a push.
            sampled |= written == popped
    check(sampled and popped == written, "FIFO conservation")


def _task_reads(data, a, m, events, irq_ticks, frame, tx, check):
    reads = []
    expected = bytearray()
    used = signals = seen = position = 0
    previous_tick = m[26]
    # pdTRUE clears every pending notification. The consumer can first run
    # after the higher-priority load blocks. Later IRQs may interrupt the
    # consumer between its take and its timestamp.
    due = sum(t < m[9] for t in irq_ticks)
    for i in range(m[5]):
        stamp, pair, got = struct.unpack_from("<3I", data, a+1496+12*i)
        rem, count = pair & 65535, pair >> 16
        check(stamp > previous_tick and 0 < count <= 17 and rem <= 128, "task service order")
        check((i or stamp == m[28]) and (i != m[5]-1 or stamp == m[27]), "task times")
        while seen < len(irq_ticks) and irq_ticks[seen] < stamp:
            seen += 1
        signals += count
        check(due <= signals <= seen and stamp not in irq_ticks, "notification order")
        due = seen
        # Adjacent IRQ positions span less than a lap. Unwrap NDTR against
        # those observations, independently of whether this task uses it.
        lo = events[seen-1]["at"]
        hi = events[seen]["at"] if seen < len(events) else LENGTH
        at = lo + (-rem-lo) % 128
        check(position <= at <= hi, "task DMA position")
        elapsed = stamp - m[6]
        if at == LENGTH:
            # The initial TE idle adds one frame. Allow that entire frame
            # for sampling jitter, and allow a delayed read after IDLE.
            check(elapsed >= LENGTH*frame, "early tail sample")
        else:
            check(abs(elapsed-(at+1)*frame) < 2*frame, "task wire time")
        if not m[0]:
            check(got == (at-position) % 128, "notification cursor")
            expected.extend(tx[at-got:at])
        position = at
        used += got
        reads.append(dict(us=elapsed/16, got=got, ndtr=rem, signals=count))
        previous_tick = stamp
    check(used == m[3] and m[7] < m[27] <= m[7]+20000, "read totals or late tail")
    # IDLE can race with the last blocking take. Its notification then goes
    # to the nonblocking cleanup take, which has no separate read row.
    check(m[10]-signals in (0, 1), "unexplained task notifications")
    if m[0]:
        _fifo_order(events, reads, check)
    return reads, expected


def decode(data, repeat=1, baud=None, loops=None, capacity=None):
    require(len(data) == SIZE, "wrong UDR1 capture length")
    h = struct.unpack_from("<32I", data)
    require(h[:2] == (0x31524455, 1), "not a FreeRTOS UDR1 report")
    if h[2] == 3:
        description = ERRORS[h[4]] if h[4]<len(ERRORS) else "unknown firmware error"
        raise ValueError(f"{description} after {h[3]} short and {h[11]} long transfers, line {h[13]}")
    rate, brr, blocks = h[6], h[7], h[10]
    require(h[2:6] == (2,18,0,CLOCK) and h[9] == SIZE and h[8]&4095==0x413 and
            h[8]>>16 != 0xfeed, "incomplete capture or wrong target")
    require(rate in RATES and brr == (CLOCK+rate//2)//rate and
            (baud is None or rate == baud), "wrong baud or divider")
    require(1 <= blocks <= 512 and blocks == h[11] and
            (loops is None or blocks == loops), "incomplete segmented run")
    require(h[13]==0 and h[15]>h[14] and h[16:24] == (96,96,4,80,1000,0x0b0200,2,7)
            and all(0 < water < 256 for water in h[24:27]) and h[27:29]==(1,1)
            and not any(h[30:]), "priority, stack, tick, GPIO or kernel mismatch")
    require(checksum(data[128:]) == h[12], "report checksum mismatch")
    frame = 10*brr
    rows, segments = [], []
    last_tick = h[14]
    tx = pattern(LENGTH)
    recorded, = struct.unpack_from("<I", data, 128+2*1792)
    require(recorded in (512,1024) and (capacity is None or recorded==capacity), "wrong FIFO build")
    for j,(delay,cap) in enumerate(itertools.product(DELAYS, (0,128,recorded))):
        a = 128+1792*j
        m = struct.unpack_from("<32I", data, a)
        tag = f"{rate} {MODES[cap]} {delay}"
        def check(ok, message):
            require(ok, f"{tag}: {message}")
        check(m[:3]==(cap,delay,LENGTH) and m[3]<=LENGTH and m[4]==17 and
              0<m[5]<=17 and m[10]==17, "trial definition or task counts")
        check(m[13:17] == (208,0x0c000000,125,0) and m[18]==1 and
              m[21:26] == (0x201c,0xc8,0x8000441,0x801051f,brr), "DMA/USART state")
        check(m[17]==delta(m[7],m[6]) and abs(m[17]-(LENGTH+2)*frame)<4096 and
              last_tick<=m[29]<=m[30]<=h[15] and abs((m[30]-m[29])*16000-m[17])<32000,
              "duration or RTOS ticks")
        last_tick=m[30]
        if delay:
            check(m[26]<=m[8]<m[9]<=m[28] and 0<=m[9]-m[8]-delay*frame<8192,
                  "higher priority workload")
        else:
            check(m[8]==m[9]==0, "unexpected busy task")
        rx = data[a+128:a+128+m[3]]
        check(not any(data[a+128+m[3]:a+1156]) and not any(data[a+1496+12*m[5]:a+1792]),
              "unused slots not empty")
        verdict = diagnose_bytes(tx, rx, 128)
        check(m[20]==verdict["first_diff"]&0xffffffff and
              m[19]==sum(x!=y for x,y in itertools.zip_longest(tx,rx)), "byte comparison")
        events, irq_ticks = [], []
        offered = bytearray()
        prior = lost = high = 0
        first_drop = 0xffffffff
        previous_tick=m[6]
        for i in range(17):
            stamp, kind, rem, left, packed = struct.unpack_from("<5I",data,a+1156+20*i)
            accepted, depth = packed&65535, packed>>16
            edge = (i+1)*64
            at = LENGTH if i==16 else edge+(128-rem-edge)%128
            check(previous_tick < stamp and 0 <= rem <= 128 and
                  kind == (4 if i==16 else 1+i%2), "IRQ order")
            if i==16:
                check((stamp, rem, left)==(m[7],125,0), "IDLE tail")
            else:
                check(at <= LENGTH and edge <= at < edge+64 and
                      0 <= LENGTH-left-at <= 2 and abs(stamp-m[6]-(at+1)*frame)<2*frame,
                      "live counters or IRQ timestamp")
            if not i:
                check(stamp==m[26], "first IRQ")
            if at == LENGTH:
                check(stamp-m[6] >= LENGTH*frame, "early IRQ tail")
            irq_ticks.append(stamp)
            previous_tick=stamp
            size=at-prior
            check(0<=size<128, "unobserved lap in ISR")
            dropped=0
            if cap:
                check(accepted in (0,size) and accepted<=depth<=cap and depth<=high+size,
                      "non-atomic admission or impossible occupancy")
                high=max(high,depth)
                if accepted:
                    offered.extend(tx[prior:at])
                elif size:
                    check(depth+size>cap, "refusal despite space")
                    dropped=size
                    lost+=size
                    if first_drop==0xffffffff:
                        first_drop=prior
            else:
                check(packed==0,"queue active in notify mode")
            events.append(dict(at=at, us=(stamp-m[6])/16, accepted=accepted,
                               depth=depth, dropped=dropped, flags=kind, ndtr=rem, tx_left=left))
            prior=at
        check((high,lost,first_drop)==(m[11],m[12],m[31]),"queue/drop counters")
        reads, expected = _task_reads(data, a, m, events, irq_ticks, frame, tx, check)
        if cap:
            faithful = offered == rx
        else:
            faithful = expected == rx
        if not faithful:
            summary="回读内容与中断及任务记录无法对齐，请检查原始数据。"
        elif lost:
            summary=f"从偏移 {first_drop} 起出现队列空间不足。累计拒绝 {lost} B，和收发差额一致。"
        elif rx!=tx and rx == tx[LENGTH-len(rx):]:
            summary=f"共收到 {m[10]} 次通知，任务首次取数时已错过 {(LENGTH-len(rx))//128} 圈。没有队列溢出计数。"
        elif rx!=tx:
            summary=f"共收到 {m[10]} 次通知，任务取数时累计错过 {(LENGTH-len(rx))//128} 圈。没有队列溢出计数。"
        elif cap:
            summary=f"全部 {LENGTH:,} B 收齐。队列峰值 {high} B，剩余 {cap-high} B。"
        else:
            summary=verdict["summary"]
        rows.append(dict(baud=rate,brr=brr,repeat=repeat,delay=delay,mode=MODES[cap],tx=LENGTH,rx=len(rx),
                         irq_count=m[4],peak=high,dropped=lost,first_diff=verdict["first_diff"],
                         tx_hex=tx.hex(),rx_hex=rx.hex(),summary=summary,events=events,reads=reads,
                         first_wait_us=(m[28]-m[26])/16,busy_us=(m[9]-m[8])/16,
                         diagnosis=verdict["kind"],explained=faithful))
    last_tx = pattern(LONG, blocks-1)
    require(data[32384:48771]==last_tx and data[48771]==0,"last TX mismatch")
    for i in range(blocks):
        s = struct.unpack_from("<16I",data,65160+i*64)
        require(s[0]<=LONG and s[1]==s[7]==257 and 0<s[2]<=257 and
                0<s[3]<=512 and s[4]<=LONG and s[5]<=LONG and
                s[10:14]==(0x0c000000,208,125,0),f"long segment {i} counts")
        rx_count, _, calls, peak, dropped, mismatch = s[:6]
        require(peak <= rx_count <= calls*peak, f"long segment {i} impossible pop count or peak")
        require(rx_count+dropped == LONG and mismatch >= dropped,
                f"long segment {i} FIFO conservation or mismatch count")
        require(abs(s[6]-(LONG+2)*frame)<4096 and
                0<=s[8]-224*frame<8192 and s[8]<s[9]<s[6] and
                last_tick<=s[14]<=s[15]<=h[15] and abs((s[15]-s[14])*16000-s[6])<32000,
                f"long segment {i} timing")
        last_tick=s[15]
        segments.append(dict(baud=rate,repeat=repeat,segment=i+1,tx=LONG,rx=s[0],
                             irq_count=s[1],dropped=s[4],peak=s[3],errors=s[5],
                             duration_us=s[6]/16,delay=224,calls=s[2],first_wait_us=s[9]/16,
                             start_ms=s[14],end_ms=s[15]))
    require(not any(data[65160+blocks*64:]),"unused segment data")
    last_rx=data[48772:48772+segments[-1]["rx"]]
    require(sum(x!=y for x,y in itertools.zip_longest(last_tx,last_rx))==segments[-1]["errors"],
            "last long result disagrees with firmware")
    return rows, segments


def export(rows, segments, target):
    target=Path(target)
    target.mkdir(parents=True,exist_ok=True)
    (target/"index.html").write_bytes(render(rows,segments).encode("utf8"))
    cases=[{k:v for k,v in r.items() if k not in ("events","reads")} for r in rows]
    tables={"trials":cases,"segments":segments}
    for name in ("events","reads"):
        tables[name]=[dict(baud=r["baud"],repeat=r["repeat"],delay=r["delay"],mode=r["mode"],**item)
                      for r in rows for item in r[name]]
    for key,records in tables.items():
        with (target/(key+".csv")).open("w",encoding="utf8",newline="") as f:
            writer=csv.DictWriter(f,fieldnames=list(records[0]),lineterminator="\n")
            writer.writeheader()
            writer.writerows(records)
    print("mode      exact / runs   missing   counted drops")
    for mode in MODES.values():
        group=[r for r in rows if r["mode"]==mode]
        if not group:
            continue
        exact=sum(r["first_diff"]==-1 for r in group)
        print(f"{mode:9} {exact:5} /{len(group):4} {sum(r['tx']-r['rx'] for r in group):9} "
              f"{sum(r['dropped'] for r in group):15}")
    bad=sum(bool(s["errors"] or s["dropped"] or s["rx"]!=s["tx"]) for s in segments)
    print(f"Long transfers: {len(segments)} segments, {sum(s['tx'] for s in segments):,} B sent, "
          f"{bad} mismatched. Output: {target}")
    return int(bool(bad) or not all(r["explained"] for r in rows))
