"""Read verified lab archives. No serial transport, adapter or device execution."""
from engine import require


def _flags(value):
    return [name for bit, name in enumerate(("HT", "TC", "IDLE")) if value & (1 << bit)]


def _record(name, source, tx, events, *, fifo=512, baud=1000000, hz=16000000):
    return dict(schema="uart-dma/triage-v1", name=name, source=source, ring=128, fifo=fifo,
                tx=tx, baud=baud, tick_hz=hz, events=events)


def _queue(row, gate=False):
    """Join task and IRQ entries. Chunks belong to a pop, not its completion tick."""
    from bench.rtos_decode import pattern
    events = [dict(event="START", tick=0)]
    for j, irq in enumerate(row["events"]):
        flags = _flags(irq["flags"])
        rejected = irq.get("dropped", 0)
        e = dict(event=flags[0] if len(flags) == 1 else "DMA", flags=flags,
                 at=irq["at"], ndtr=irq["ndtr"], tick=int(irq["us"]*16),
                 queue=irq["depth"], accepted=irq["accepted"], rejected=rejected)
        if gate and j == 0:
            # No earlier consumer. The gated sweep cross-checks progress against
            # TXLEFT, time, the gate position and the full transmitted stream.
            e.update(read=0, latency_ticks=int((row["service_us"]+row["copy_us"])*16),
                     note=f"首次打点至复制完成。游标漏计 {row['lost_cursor']} B。")
        events.append(e)
    raw, offset = bytes.fromhex(row["rx_hex"]), 0
    for pop in row["reads"]:
        end = offset+pop["got"]
        events.append(dict(event="TASK", tick=int(pop["us"]*16), ndtr=pop["ndtr"],
                           out=raw[offset:end].hex(), count=pop["got"],
                           note=f"合并 {pop['signals']} 个通知。此处记录的是任务取数入口。"))
        offset = end
    require(offset == len(raw), "inconsistent queue byte count")
    events.sort(key=lambda item: item["tick"])
    if gate:
        return _record(f"中断延迟 · {row['hold']:g} 个字符时间",
                       f"KW407A · UDR2 · 相位 0 · 第 {row['trial']} 轮。"
                       "写入进度由计数、发送进度与时序约束复核。延迟从检测到边界起算，可能偏短。",
                       pattern(row["tx"]).hex(), events)
    slots = int(row["mode"][4:])
    return _record(f"队列 {slots} 槽 · 任务负载 {row['delay']}",
                   f"KW407A · UDR1 · 第 {row['repeat']} 轮。队列深度在中断后采样，任务时间为取数入口。",
                   row["tx_hex"], events, fifo=slots)


def _ore(row, raw):
    """Restore admission chunks and validated delivery timestamps from UDRL."""
    from bench import resilience_decode as ref
    start = 128+ref.STRIDE*row["trial"]
    frame = raw[start:start+ref.STRIDE]
    m = ref.Meta(*ref.WORDS.unpack_from(frame))
    rx = frame[ref.RX_OFF:ref.RX_OFF+m.rx]
    events = [dict(event="START", tick=0)]
    offset = 0
    resync = set()
    for fault in row["incidents"]:
        end = fault["admitted_before"]
        events.append(dict(event="GATE", tick=int(fault["trigger_us"]*16), out=rx[offset:end].hex(),
                           note="关闭 RX DMA，发送继续。字节为此前累计接纳的这一段。"))
        events.append(dict(event="UART", tick=int(fault["observed_us"]*16), uart_sr=fault["sr"],
                           note=f"发送流缺口 [{fault['gap_start']}, {fault['gap_end']})，"
                                f"恢复首帧为 #{fault['resume']}。"))
        events.append(dict(event="OPEN", tick=int(fault["armed_us"]*16), ndtr=fault["ndtr"],
                           note=f"接收重新使能，耗时 {fault['rearm_us']:.2f} µs。"))
        resync.add(fault["resume"])
        offset = end
    for i in range(m.count):
        stamp, seq, _ = ref.PACKET.unpack_from(frame, ref.PKT_OFF + i*ref.PACKET.size)
        events.append(dict(event="FRAME", tick=stamp-m.start, seq=seq,
                           note="缺口后恢复交付的第一帧。" if seq in resync else "已核对序号和载荷。"))
    events.append(dict(event="END", tick=m.end-m.start, out=rx[offset:].hex(),
                       note="本段原始字节截至本轮结束。"))
    events.sort(key=lambda item: item["tick"])
    return _record("串口过载 · 两次关停" if resync else "串口过载 · 无关停对照",
                   f"KW407A · UDRL · 轮次 ID {row['trial']}。原始字节按关停区间分段，"
                   "帧事件使用实际交付时刻。", ref.TX.hex(), events, fifo=256)


def f407_traces():
    import gate
    import lab
    import rtos
    queues = {r["mode"]: r for r in rtos.snapshot()[0]
              if (r["baud"], r["delay"], r["repeat"]) == (1000000, 736, 1)}
    gates = {r["trial"]: r for r in gate.archive() if (r["baud"], r["phase"]) == (1000000, 0)}
    live = {r["trial"]: r for r in lab.archive("live") if r["baud"] == 1000000}
    blob = (lab.DATA/"live"/"1000000.bin").read_bytes()
    return ([_queue(queues[m]) for m in ("fifo512", "fifo1024")] +
            [_queue(gates[j], True) for j in (18, 14, 1)] +
            [_ore(live[j], blob) for j in (47, 0)])


def _idle(session):
    """Adapt the F103 tag stream after its log and raw memory were validated."""
    mode, events, admitted = session["mode"], [], 0
    wire = bytes.fromhex(session["wire_hex"])
    held, recovering = None, False
    group = session["case"].split("-")[0]
    name = {"tail30": "开启 IDLE", "blind30": "关闭 IDLE", "control": "中断对照",
            "delayed": "中断屏蔽", "clean": "协议对照", "damaged": "协议拒包"}.get(group, group)
    for event in session["events"]:
        tag, a, b, c = (event[k] for k in ("tag", "a", "b", "c"))
        row = {"tick": event["tick"]}
        if tag == 1:
            flags = _flags(a)
            result = (c >> 16) & 255
            if result == 2:
                # The F103 capture verifier allows this only for the gated window.
                require(mode == 2 and (a & 3) == 3, "unexpected idle rejection")
                flags.append("DMA_GAP")
            if result == 3:
                flags.append("STOPPED")
            row.update(event="UART" if c >> 24 == 53 else "DMA", flags=flags,
                       uart_sr=(a >> 16) & 1023, ndtr=(a >> 8) & 255, queue=c & 65535,
                       accepted=b-admitted, note=f"累计入队 {b} B。")
            if result == 2:
                row["note"] += "按已核对的发送向量，拒收首个 128 B 窗口。"
                recovering = True
            admitted = b
        elif tag == 2:
            row.update(event="TASK", queue=c, count=a, note=f"累计移出队列 {b} B。")
        elif tag == 3:
            row.update(event="FRAME", seq=a & 65535, note=f"载荷 {a >> 16} B。已解析 {b} B，已交付 {c} 帧。")
            if recovering:
                row["note"] += "这是缺口后重新同步的第一帧。"
                recovering = False
        elif tag == 4:
            row.update(event="ERROR", flags=["CRC" if a == 2 else "FORMAT"],
                       note=f"解析到第 {b} 字节时拒包。累计拒包 {c} 次。")
        elif tag == 5:
            # Distinguish a deferred gap marker from a second hardware incident.
            row.update(event="MARK", note=f"第 {b} 个入队字节携带第 {c} 个缺口标记。")
        elif tag in (6, 7):
            text = "屏蔽期间首次观察到 DMA 写入。" if tag == 6 else "解除屏蔽。"
            if tag == 7 and "mask_ticks" in session:
                text += f"首字节观测至解除屏蔽 {session['mask_ticks']/64:.3f} µs。"
            row.update(event="GATE" if tag == 6 else "OPEN", ndtr=a,
                       note=f"{text} DMA_ISR 掩码值 0x{b:05X}。")
        elif tag == 8:
            row.update(event="STOP", ndtr=a, note=f"停止 RX 时累计入队 {b} B。")
            if mode == 4:
                row.update(flags=["TAIL"], at=len(wire), read=0)
                if held is not None:
                    wait_ms = ((row["tick"]-held) & 0xffffffff) / 64000
                    row["note"] += f"等待 {wait_ms:.3f} ms 后，环内仍有 {len(wire)} B 未取。"
        elif tag == 9:
            row.update(event="END", note=f"累计处理 {b} B，交付 {a} 帧。")
        elif tag == 10:
            held = row["tick"]
            row.update(event="GATE", ndtr=a, note="等待尾段进入回调，IDLE 中断关闭。")
        else:
            raise ValueError("unexpected idle tag")
        # The checker binds each counter to a known TX vector. This is a
        # position in the reference stream, never reconstructed RX data.
        if tag in (1, 2, 3, 4, 5, 8, 10):
            boundary = len(wire) if mode == 4 else b + (128 if mode == 2 else 0)
            if boundary:
                row["tx_offset"] = boundary-1
                if tag == 4:
                    packet = wire.count(b"\x00", 0, boundary-1)
                    row["note"] += f"对应发送基准中的帧 #{packet}。"
        events.append(row)
    return _record(f"{name} · {len(session['wire_hex'])//2} B · {session['baud']:,} Bd",
                   f"F103 · USART1 RX · {session['case']}。已校验板端计数和摘要，共交付 {session['frames']} 帧。",
                   session["wire_hex"], events, baud=session["baud"], hz=64000000)


def idle_traces(folder=None, *, root=None):
    from bench.f103.idle.check import check_archive, check_case
    if folder is not None:
        return [_idle(check_case(folder))]
    rows = check_archive() if root is None else check_archive(root)
    # Put the six 1 MBd fault/control sessions next to each other before the matrix.
    main = ("blind30", "tail30", "delayed", "control", "damaged", "clean")
    order = {f"{name}-1000000-r1": i for i, name in enumerate(main)}
    rows = sorted(rows, key=lambda r: order.get(r["case"], len(order)))
    return [_idle(r) for r in rows]
