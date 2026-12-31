"""Inspect one or more UART records without opening a probe, UART or compiler."""
import argparse
import csv
from fractions import Fraction
import json
from pathlib import Path
import re
import sys

import device_csv
import diagnose
import engine
from engine import require, integer, cli_utf8, read_json

SCHEMA = "uart-dma/triage-v1"
COLLECTION = "uart-dma/triage-set-v1"
REPORT = "uart-dma/diagnosis-v1"
MAX_UINT = 0xffffffff
MAX_EVENTS = 65535
MAX_BYTES = 2**20
EVENTS = "START HT TC IDLE DMA UART TASK MARK FRAME ERROR GATE OPEN STOP END".split()
SIGNALS = ["HT", "TC", "IDLE"]
# Codes are stable API values. A report may contain several on one event.
ERRORS = {
    "ORE": ("串口过载 ORE", "硬件报告接收数据未及时取走。", "先查 RX DMA 是否仍开启，再核对清错、重启时间与丢失区间。"),
    "PE": ("奇偶校验错误", "UART 报告奇偶校验失败。", "核对两端的字长与校验位。"),
    "FE": ("帧错误 FE", "UART 报告停止位异常。", "核对双方波特率、停止位设置及引脚波形。"),
    "NE": ("噪声标志 NE", "UART 报告接收噪声。", "检查电平、共地和线路干扰。"),
    "DMA_ERROR": ("DMA 传输错误", "接收 DMA 报告传输错误。", "检查通道、缓冲区地址、对齐和访问权限。"),
    "DMA_GAP": ("DMA 窗口被拒收", "接收组件声明丢弃了无法安全读取的窗口。", "核对 IRQ 延迟、HT/TC 合并及写入进度，单凭拒收不能断言物理覆盖。"),
    "FIFO_DROP": ("队列拒收", "接收队列未接纳本批数据。", "检查任务首次取数和读指针发布时间，先对照扩大 FIFO 的同负载记录。"),
    "CRC": ("帧校验失败", "解码器拒绝了 CRC 不匹配的帧。", "对照原始帧与校验范围，检查上游是否有丢字节或已知故障注入。"),
    "FORMAT": ("帧格式错误", "解码器拒绝了帧头、编码或长度异常的包。", "检查分隔符、帧长和重新同步后的首帧。"),
    "DECODE": ("解码拒包", "解码器报告拒包，未指明具体类别。", "采集帧头、长度和 CRC 检查结果。"),
    "SEQ": ("帧号异常", "应用层报告帧号不符。", "对照发送清单和此前拒包，区分缺失、重复及主动跳号。"),
    "TAIL": ("尾段未交付", "发送窗口结束时仍有未处理的 DMA 尾段。", "检查 IDLE、最后一批清空和结束前的任务唤醒。"),
    "STOPPED": ("接收已停止", "组件报告接收路径停止。", "核对错误处理和后续重新使能记录。"),
}
TOP = {"schema", "name", "source", "ring", "baud", "bits", "tick_hz", "dropped", "tx", "events", "fifo"}
COLUMNS = {"event", "flags", "tick", "at", "read", "ndtr", "pos", "uart_sr", "queue",
           "accepted", "rejected", "seq", "latency_ticks", "out", "note", "count", "tx_offset"}


def _hex(value):
    require(isinstance(value, str) and len(value) <= MAX_BYTES*2 and len(value) % 2 == 0
            and re.fullmatch("[0-9A-Fa-f]*", value), "expected hex stream up to 1 MiB")
    return bytes.fromhex(value)


def _natural(obj, key, maximum=MAX_UINT, minimum=0):
    if key in obj:
        require(integer(obj[key], minimum, maximum), f"invalid {key}")


def _check(record):
    require(isinstance(record, dict) and record.get("schema") == SCHEMA, "unknown triage schema")
    require(not (set(record) - TOP), "unexpected triage fields")
    require(engine._text(record.get("name")) and
            ("source" not in record or engine._text(record["source"])), "invalid name or source")
    n = record.get("ring")
    require(integer(n, 2, 65534) and n % 2 == 0, "DMA ring must be even, 2..65534 B")
    for key, limit in (("baud", 10**9), ("bits", 64), ("tick_hz", MAX_UINT), ("fifo", 2**30)):
        _natural(record, key, limit, 1)
    _natural(record, "dropped")
    rows = record.get("events")
    require(isinstance(rows, list) and 0 < len(rows) <= MAX_EVENTS, "expected 1..65535 events")
    tx_len = len(_hex(record.get("tx", "")))
    ticks, known, total = None, {}, 0
    for index, row in enumerate(rows, 1):
        require(isinstance(row, dict) and not (set(row)-COLUMNS) and row.get("event") in EVENTS,
                f"invalid event #{index}")
        if ticks is None:
            ticks = "tick" in row
        require(("tick" in row) == ticks, "timestamps must be present on every event or none")
        flags = row.get("flags", [])
        require(isinstance(flags, list) and all(isinstance(x, str) and
                (x in SIGNALS or x in ERRORS) for x in flags) and len(set(flags)) == len(flags),
                f"invalid event flags #{index}")
        require("note" not in row or engine._text(row["note"]), "invalid event note")
        for key in ("tick", "at", "read", "seq", "latency_ticks", "count", "rejected", "accepted"):
            _natural(row, key)
        _natural(row, "queue", record.get("fifo", MAX_UINT))
        _natural(row, "uart_sr", 0xffff)
        _natural(row, "tx_offset", tx_len-1)
        for key in ("pos", "ndtr"):
            _natural(row, key, n)
        for key in ("read", "at"):
            if key in row:
                require(row[key] >= known.get(key, 0), f"{key} counter reversed at #{index}")
                known[key] = row[key]
        if "at" in row:
            require(known.get("read", 0) <= row["at"], "read exceeds DMA writes")
        if "out" in row:
            total += len(_hex(row["out"]))
            require(total <= MAX_BYTES, "combined RX exceeds 1 MiB")


def budget(record):
    """A half-ring must remain intact until the copy finishes. No guessed times."""
    n = record["ring"]
    baud, clock = record.get("baud"), record.get("tick_hz")
    bits = record.get("bits", 10)
    rows = record["events"]
    result = {"ring": n, "baud": baud, "bits": bits, "tick_hz": clock, "margin_pct": 10}
    depth = [e["queue"] for e in rows if "queue" in e]
    if depth:
        result["peak_queue"] = max(depth)
    if "fifo" in record:
        result["fifo"] = record["fifo"]
    need = [r["queue"]+r["rejected"] for r in rows if "queue" in r and r.get("rejected", 0)]
    if need:
        result["single_push_slots"] = max(need)
        result["fifo_trial_slots"] = 1 << (max(need)-1).bit_length()
    if not baud:
        return result
    result["half_us"] = n*bits*500000/baud
    result["lap_us"] = 2*result["half_us"]
    observed = [(r["latency_ticks"], index) for index, r in enumerate(rows, 1)
                if "latency_ticks" in r]
    if not observed or not clock:
        return result
    duration, index = max(observed, key=lambda x: x[0])
    width = Fraction(baud*duration, clock*bits)
    lower = 2*(width.numerator//width.denominator+1)
    protected = 2*(int(width*Fraction(11, 10))+1)
    candidate = n if n >= protected else min(65534, 1 << (protected-1).bit_length())
    result.update(measurements=len(observed), max_ticks=duration, event=index,
                  latency_us=duration*1_000_000/clock, min_ring=lower, protected=protected,
                  suggested=candidate if candidate >= protected else None)
    return result


def _from_legacy(record):
    """Preserve reported callback bytes and the distinction between import and replay."""
    summary = diagnose.diagnose_trace(record)  # also validates v1 fields and stored verdicts
    source = {"host-replay": "主机重放", "capture": "设备采集", "trace": "事件轨迹"}
    rows = []
    for e in record["events"]:
        row = {k: e[k] for k in ("at", "ndtr", "out", "tick", "pos") if k in e}
        row["event"] = e["irq"]
        if "reported_size" in e:
            row["note"] = f"HAL 上报 Size={e['reported_size']}，回放使用 pos={e['pos']}。"
        rows.append(row)
    obj = dict(schema=SCHEMA, name=record["name"], ring=record["ring"], tx=record["tx"],
               source=f"{source[summary['output_origin']]} · {record['source']}"[:512], events=rows)
    return obj, summary


def from_csv(path, ring):
    """Read the existing C recorder format without manufacturing delivered bytes."""
    meta, data, counters = device_csv._read_events(path, ring, None)
    rows = []
    for (at, irq, pos), (tick, ndtr, _) in zip(data, counters):
        e = dict(event=engine.NAMES[irq], tick=tick, pos=pos, ndtr=ndtr)
        if at is not None:
            e["at"] = at
        rows.append(e)
    return dict(schema=SCHEMA, name=path.name, source="C 事件记录器 · 仅元数据",
                ring=ring, dropped=meta["dropped"] or 0, events=rows)


def analyze(record, *, baud=None, tick_hz=None):
    """Analyze a trace. Nothing named in the trace is loaded or executed."""
    legacy = {}
    if isinstance(record, dict) and record.get("schema") == engine.SCHEMA:
        record, legacy = _from_legacy(record)
    require(isinstance(record, dict), "expected trace object")
    record = dict(record)
    for key, option in (("baud", baud), ("tick_hz", tick_hz)):
        if option is not None:
            require(key not in record or record[key] == option, f"conflicting {key}")
            record[key] = option
    _check(record)
    n = record["ring"]
    tx = _hex(record["tx"]) if "tx" in record else None
    out_complete = any("out" in e for e in record["events"])
    rx = b"".join(_hex(e.get("out", "")) for e in record["events"])
    lost = record.get("dropped", 0)
    comparison = (diagnose.diagnose_bytes(tx, rx, n) if tx and out_complete and not lost else None)
    rows, findings, limits = [], [], []
    if lost:
        limits.append(f"记录器丢弃了 {lost} 个事件，不能用残缺的交付流判定线路丢字节。")
    if not tx:
        limits.append("缺少非空发送基准。")
    if not out_complete:
        limits.append("缺少逐次交付的原始字节，只分析已记录的计数与标志。")
    if legacy.get("output_origin") == "host-replay":
        limits.append("交付字节来自主机重放，不能用来证明设备的实际接收结果。")
    if "captured_result" in legacy:
        drift = legacy["captured_drift"]
        limits.append("主机与原始记录的逐次交付一致。" if drift is None else
                      f"主机与原始记录在事件 #{drift} 首次出现交付差异。")
    if not any("at" in e and "read" in e for e in record["events"]):
        limits.append("缺少同一时刻的累计写入与移出计数，不能直接判定 DMA 覆盖。")
    sizes = budget(record)
    if "latency_us" not in sizes:
        limits.append("未提供边界至复制结束的延迟和时钟组合。相邻 IRQ 间隔不能代替该延迟。")
    last_tick, ticks, prev_at, delivered = None, 0, None, 0
    signals = legacy.get("signals", {})
    early_seen = False
    byte_diff = comparison["first_diff"] if comparison else -1
    for i, event in enumerate(record["events"], 1):
        flags = list(event.get("flags", []))
        if event["event"] in SIGNALS and event["event"] not in flags:
            flags.insert(0, event["event"])
        for bit, code in enumerate(("PE", "FE", "NE", "ORE")):
            if event.get("uart_sr", 0) & (1 << bit) and code not in flags:
                flags.append(code)
        if event.get("rejected", 0) and "FIFO_DROP" not in flags:
            flags.append("FIFO_DROP")
        if event["event"] == "ERROR" and not set(flags).intersection(("CRC", "FORMAT", "DECODE", "SEQ")):
            flags.append("DECODE")
        row = dict(event, flags=flags, index=i)
        row.pop("out", None)
        row["signals"] = []
        rows.append(row)

        def add(code, level, title, reason, action):
            findings.append(dict(index=i, code=code, level=level, title=title,
                                 reason=reason, action=action))
            row["signals"].append(len(findings)-1)

        tick = event.get("tick")
        if tick is not None:
            if last_tick is not None:
                delta = (tick-last_tick) & MAX_UINT
                require(delta < (1 << 31), "ambiguous or reversed tick order")
                ticks += delta
            last_tick = tick
            row["elapsed_ticks"] = ticks
            if "tick_hz" in record:
                row["elapsed_us"] = ticks*1_000_000/record["tick_hz"]
        for code, (title, reason, action) in ERRORS.items():
            if code in flags:
                if code == "FIFO_DROP" and event.get("rejected"):
                    reason += f"本次拒收 {event['rejected']} B。"
                add(code, "fault", title, reason, action)
        at, read, ndtr, pos = (event.get(x) for x in ("at", "read", "ndtr", "pos"))
        inconsistent = at is not None and ndtr is not None and (at+ndtr) % n != 0
        if inconsistent:
            add("INCONSISTENT", "check", "写入观测不一致", "累计写入与 NDTR 对应的位置不同。",
                "确认采样是否同一时刻，核实初始化和重装。")
        elif at is not None and read is not None:
            depth = at-read
            row["pending"] = depth
            if depth > n:
                add("OVERWRITE", "fault", "DMA 环发生覆盖",
                    f"未移出 {depth} B，超过 {n} B 环长，至少 {depth-n} B 已超出保存窗口。",
                    "缩短最坏服务延迟或增大 DMA 环，队列扩容无法找回已覆盖数据。")
            elif depth == n:
                add("FULL", "check", "未读数据恰好一圈", "环已满，写游标与读游标重合。",
                    "用独立计数判断满空。下一字节到来前取出未读数据。")
        if "HT" in flags and "TC" in flags:
            add("MERGED", "check", "HT 与 TC 同次观测", "两个边界标志同时挂起，无法由标志还原先后或圈数。",
                "查看独立写入量、消费计数和字节对照。")
        if at is not None:
            if prev_at is not None and at-prev_at >= n:
                add("LAP", "check", "写入跨度达到一圈", f"两次进度采样相隔 {at-prev_at} B。",
                    "补充读指针和转移计数，区分正常搬运与进度混叠。")
            prev_at = at
        live = (-ndtr) % n if ndtr is not None else at % n if at is not None else None
        if pos is not None and live is not None and live != pos % n:
            add("CURSOR", "check", "回调位置和采样位置有差异",
                f"回调位置 {pos}，采样对应环内偏移 {live}。延迟回调可产生这种差异。",
                "在实际消费时读取 NDTR，核对重复的 IDLE、HT 与 TC 边界。")
        elif signals.get("position_skew") == i:
            add("REPORTED", "check", "回调上报边界与实际进度有差异",
                "上报的 Size 已落后或偏离当前写入位置，本条回放位置与进度相符。",
                "分别保留上报值和实时 NDTR，核对实际取数时使用的游标。")
        if signals.get("overwrite_risk") == i:
            add("RISK", "check", "未交付的数据量超出环长",
                "若只有 DMA 环保存未交付数据，部分字节已超出容量。",
                "补充 DMA 移出计数，检查是否已由队列或其他缓存接管。")
        if legacy.get("captured_drift") == i:
            add("DRIFT", "check", "主机重放和原采集首次偏离",
                "本事件的交付片段与原记录不同。当前字节比较使用主机重放结果。",
                "对照原记录的 captured_out 与主机 out，核实实际设备行为。")
        amount = len(event.get("out", ""))//2
        early = (not inconsistent and at is not None and delivered+amount > at)
        if signals.get("stale_boundary") == i:
            add("STALE", "fault", "迟到的边界重复交付", legacy["summary"], legacy["next"])
        elif early and not early_seen:
            add("EARLY", "fault", "交付超过累计写入",
                f"本窗口累计交付 {delivered+amount} B，已记录的累计写入为 {at} B。",
                "核对指针更新顺序、采样时刻和发送与交付的统计窗口。")
        early_seen = early_seen or early
        if out_complete:
            row.update(offset=delivered, length=amount)
        if 0 <= byte_diff and delivered <= byte_diff < delivered+amount:
            add("DIFF", "fault", "首次字节差异", f"交付流偏移 {byte_diff} 首次偏离发送基准。",
                comparison["next"])
        delivered += amount
    if byte_diff == delivered:
        add("SHORT", "fault", "记录结束时交付不足",
            f"首个缺少的偏移为 {byte_diff}。只能在窗口结束时确认，缺失发生时刻未知。",
            comparison["next"])
    first = next((f for f in findings if f["level"] == "fault"), None)
    status = ("fault" if first else "incomplete" if not comparison else
              "check" if findings else "match")
    return dict(name=record["name"], source=record.get("source", "导入记录"), status=status,
                sizing=sizes, first_fault=first, findings=findings, limits=limits, events=rows,
                comparison=comparison, tx=None if tx is None else tx.hex(),
                rx=rx.hex() if out_complete else None, dropped_events=lost)


def _cases(obj):
    if isinstance(obj, dict) and obj.get("schema") == COLLECTION:
        require(set(obj).issubset({"schema", "records", "defaults"}) and
                isinstance(obj.get("records"), list) and isinstance(obj.get("defaults", {}), dict) and
                set(obj.get("defaults", {})).issubset({"baud", "tick_hz"}),
                "invalid trace collection")
        return obj["records"]
    return [obj]


def run(args):
    from triage_sources import f407_traces, idle_traces
    from triage_view import render
    defaults = {}
    require(not args.idle_root or args.idle_all or args.all,
            "--idle-root requires --idle-all or --all")
    if args.idle or args.idle_all or args.all:
        from bench.f103.idle.check import DATA
        archive = args.idle or args.idle_root or DATA
        require(not args.out.resolve().is_relative_to(archive.resolve()),
                "write the report outside the IDLE archive")
    if args.idle:
        records = idle_traces(args.idle)
    elif args.idle_all or args.all:
        records = (f407_traces() if args.all else []) + idle_traces(root=args.idle_root)
    elif args.input:
        if args.input.suffix.lower() == ".csv":
            require(args.ring is not None, "CSV requires --ring")
            records = [from_csv(args.input, args.ring)]
        else:
            require(args.ring is None, "--ring only applies to recorder CSV")
            obj = read_json(args.input)
            records = _cases(obj)
            if isinstance(obj, dict) and obj.get("schema") == COLLECTION:
                defaults.update(obj.get("defaults", {}))
    else:
        records = f407_traces()
    require(0 < len(records) <= 256, "expected 1..256 records")
    for field in ("baud", "tick_hz"):
        supplied = getattr(args, field)
        if supplied is not None:
            require(defaults.get(field, supplied) == supplied, f"conflicting {field}")
            defaults[field] = supplied
        if field in defaults:
            require(integer(defaults[field], 1, MAX_UINT), f"invalid default {field}")
    results = [analyze(r, **defaults) for r in records]
    payload = dict(schema=REPORT, records=results)
    files = {"report.json": json.dumps(payload, ensure_ascii=False, indent=2, allow_nan=False),
             "index.html": render(payload)}
    # Store source records separately, keeping the measured metadata and raw v1 origin.
    files["traces.json"] = json.dumps(dict(schema=COLLECTION, records=records, defaults=defaults),
                                      ensure_ascii=False, separators=(",", ":"))
    require(len(files["traces.json"].encode()) <= engine.TRACE_LIMIT, "combined trace exceeds 16 MiB")
    if args.input:
        require(all((args.out / k).resolve() != args.input.resolve() for k in files),
                "choose a separate output folder to preserve the input")
    args.out.mkdir(parents=True, exist_ok=True)
    for name, data in files.items():
        (args.out/name).write_bytes(data.encode("utf8"))
    for r in results:
        entry = r["first_fault"]
        detail = f"#{entry['index']} {entry['title']}" if entry else "无已定位故障"
        print(f"[{r['status']}] {r['name']} · {detail}")
    print(args.out/"index.html")
    if args.strict:
        if any(r["first_fault"] for r in results):
            return 1
        if any(r["status"] != "match" for r in results):
            return 3
    return 0


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    src = p.add_mutually_exclusive_group()
    src.add_argument("input", type=Path, nargs="?", help="trace JSON or recorder CSV")
    src.add_argument("--idle", type=Path, metavar="FOLDER", help="one checked F103 idle capture")
    src.add_argument("--idle-all", action="store_true", help="all checked F103 idle captures")
    src.add_argument("--all", action="store_true", help="all bundled diagnosis examples")
    p.add_argument("--idle-root", type=Path, help="checked F103 matrix for --all or --idle-all")
    p.add_argument("--ring", type=int, help="DMA ring for recorder CSV")
    p.add_argument("--baud", type=int, help="nominal rate if missing")
    p.add_argument("--tick-hz", type=int, help="timestamp frequency if missing")
    p.add_argument("--out", type=Path, default=Path("build/triage"))
    p.add_argument("--strict", action="store_true", help="exit 1 on fault, 3 if data require review")
    args = p.parse_args(argv)
    try:
        if not args.input:
            require(all(v is None for v in (args.baud, args.tick_hz, args.ring)),
                    "only imported traces accept overrides")
        return run(args)
    except (ValueError, OSError, csv.Error, RecursionError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    cli_utf8()
    sys.exit(main())
