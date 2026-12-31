"""Offline byte-stream and callback diagnostics with no target or adapter execution."""
import argparse
import csv
import json
from pathlib import Path
import sys

from device_csv import analyze
from engine import captured_drift, cli_utf8, first_early, integer, output_origin, read_json, require, validate


def _offset(a, b):
    """Common prefix length. Both input lengths may be zero."""
    return next((i for i, (x, y) in enumerate(zip(a, b)) if x != y), min(len(a), len(b)))


def diagnose_bytes(tx: bytes, rx: bytes, ring: int = 0) -> dict:
    """Describe an observable difference without assigning a physical cause.

    If deleting a single contiguous span from the longer stream suffices,
    all viable start offsets are given as an inclusive interval. Work is linear
    even on a long run of identical bytes. A zero ring means unknown capacity.
    """
    require(isinstance(tx, bytes) and isinstance(rx, bytes), "expected two byte streams")
    require(integer(ring, 0, 65535), "ring must be 0..65535")
    p = -1 if tx == rx else _offset(tx, rx)
    evidence = []
    result = dict(tx_len=len(tx), rx_len=len(rx), ring=ring, first_diff=p,
                  evidence=evidence, missing_laps=0, span_start_range=None)
    if p >= 0:
        def at(data):
            return f"0x{data[p]:02X}" if p < len(data) else "已结束"
        evidence.append(f"首差偏移 {p}，发送端 {at(tx)}，交付端 {at(rx)}。")

    def done(kind, summary, suggestion):
        return dict(result, kind=kind, summary=summary, next=suggestion)

    if not tx:
        return done("insufficient", "没有非空发送基准，无法判断业务数据是否收全。",
                    "采集同一时间窗内的已知发送流和应用实际交付流。")
    if p < 0:
        return done("pass", f"{len(tx)} B 逐字节一致。", "保留该工况作为回归对照。")

    delta = len(rx) - len(tx)
    if not delta:
        changes = sum(a != b for a, b in zip(tx, rx))
        return done("changed", f"总长度一致，{changes} 个偏移的内容不同。",
                    "核对首差附近的序号与校验值，同时检查是否存在等量的漏交与多交。")

    width = abs(delta)
    # A deletion at i requires a matching prefix of length i and a matching
    # suffix of length short_len-i. The matches may overlap on periodic input.
    suffix = _offset(tx[::-1], rx[::-1])
    lo = min(len(tx), len(rx)) - suffix
    if lo > p:
        return done("mixed", f"交付流比发送流{'多' if delta > 0 else '少'} {width} B，单个连续片段无法解释全部差异。",
                    "按帧序号分段对齐，区分多处漏交、插入和内容变化。")
    result["span_start_range"] = [lo, p]
    side = "发送流" if delta < 0 else "交付流"
    if lo == p:
        evidence.append(f"从{side}偏移 {p} 起去掉 {width} B，两条流完全对齐。")
    else:
        evidence.append(f"从{side}偏移 {lo} 到 {p} 之间任一点去掉 {width} B 均可对齐，"
                        "重复内容使起点无法唯一确定。")
    if delta < 0:
        if ring and width % ring == 0:
            result["missing_laps"] = width // ring
            evidence.append(f"差额等于 {width // ring} 圈，单看循环写指针可能看不到整圈进度。")
            return done("loss", f"交付流少 {width} B，差额为环长的整数倍。",
                        "核对独立累计写入量与相邻消费间隔，排查未及时取数和采集截断。")
        return done("loss", f"交付流少 {width} B，符合单段缺失。",
                    "检查首差两侧的帧序号、缓冲区边界和最后一段是否已取完。")
    # If a tandem repeat can be removed, the rightmost removable copy
    # also has an identical predecessor, even on periodic sequences.
    if p >= width and rx[p-width:p] == rx[p:p+width]:
        return done("duplicate", f"多交付 {width} B，与紧邻的前一段相同。",
                    "核对回调前后的读游标，确认同一片段是否被消费了两次。")
    return done("extra", f"多交付 {width} B，符合单段插入。",
                "核对多出片段的来源、缓冲区初值和上一圈的发送内容。")


def diagnose_trace(trace: dict) -> dict:
    """Join actual event payloads. Trace names and adapter paths remain inert."""
    case, tx, _ = validate(trace)
    n, rows = case.ring, trace["events"]
    rx = b"".join(bytes.fromhex(r["out"]) for r in rows)
    report = diagnose_bytes(tx, rx, n)
    origin = output_origin(trace)
    report.update(byte_kind=report["kind"], events=len(rows), signals={}, output_origin=origin)
    if "capture" in trace:
        report["capture"] = trace["capture"]
    if origin == "host-replay":
        report["evidence"].append("当前交付字节由主机适配器重算，DMA 环按发送流重建。")
    if "captured_result" in trace:
        drift = captured_drift(rows)
        report.update(captured_result=trace["captured_result"], capture_adapter=trace["capture_adapter"],
                      captured_drift=drift)
        report["evidence"].append("主机与原始记录的逐次交付一致。" if drift is None else
                                  f"主机与原始记录的交付首次在事件 {drift} 不同。")
    seen = report["signals"]
    first = report["first_diff"]
    early = first_early(rows)

    def note(key, message):
        if key not in seen:
            seen[key] = index
            report["evidence"].append(f"事件 {index}（{irq}）{message}")

    used = last_at = 0
    prev = None
    for index, row in enumerate(rows, 1):
        irq, at, pos = row["irq"], row["at"], row["pos"]
        chunk = bytes.fromhex(row["out"])
        raw = row.get("reported_size", pos)
        if index == early:
            note("early_delivery", f"累计交付 {used + len(chunk)} B，超过累计写入 {at} B，"
                 f"提前交付 {used + len(chunk) - at} B。")
            if report["byte_kind"] == "pass":
                report.update(kind="early_delivery", summary=f"最终字节一致，但事件 {index} 出现提前交付。",
                              next="核对该事件的写入计数与取数边界，确认没有读取尚未写入的槽位。")
        if (at-raw) % n:
            note("position_skew", f"上报位置 {raw} 与累计写入 {at} B 对应的位置 {at % n or n} 不同。")
        if at-last_at >= n:
            note("sample_gap", f"自上次记录或启动以来新增 {at-last_at} B，达到或超过一圈。")
        # Only extrapolate unconsumed depth while all previous output matches TX.
        if first < 0 or used <= first:
            depth = at-used
            if depth == n:
                note("full_ring", f"交付前累计写入比已交付多 {n} B，刚好一圈。")
            elif depth > n:
                note("overwrite_risk", f"交付前积压 {depth} B，若只用 {n} B 的 DMA 环保存，"
                     f"已有至少 {depth-n} B 超出容量。")
            if prev and at == last_at and chunk:
                if depth == 0:
                    note("extra_without_progress", f"没有新增写入，前面已交齐，却又交付 {len(chunk)} B。")
                elif depth >= len(chunk) and tx[used:used+len(chunk)] == chunk:
                    note("late_drain", f"没有新增写入，补交了此前尚未交付的 {len(chunk)} B。")
        if prev and prev["irq"] == "IDLE" and irq in ("HT", "TC") and at == last_at:
            note("idle_before_dma", f"在进度 {at} B 处先处理 IDLE，随后处理 {irq}。")
            boundary = n//2 if irq == "HT" else n
            lag = (at-boundary) % n
            if (used == at == first and prev["pos"] % n == at % n and
                    pos == raw == boundary and 0 < lag < n//2 and len(chunk) == n-lag):
                # The first lap may include uninitialised slots. Compare only slots
                # whose most recent value is independently known from TX.
                known = tx[max(0, at-n):at-lag]
                if known and chunk.endswith(known):
                    note("stale_boundary", f"写进度未变，位置却从 {prev['pos']} 变为 {pos}，"
                         f"交付长度符合环形前进 {n-lag} B，已写槽位的 {len(known)} B 全部吻合。")
                    report.update(kind="callback_order",
                                  summary=f"先处理 IDLE，随后 {irq} 又交付 {len(chunk)} B，符合过期位置引起的回绕模式。",
                                  next="核对中断优先级和回调串行化，在消费时重新采样 NDTR，并限制两次采样的间隔。")
        used += len(chunk)
        prev, last_at = row, at
    return report


def _read(path):
    with path.open("rb") as stream:
        data = stream.read(16*1024*1024+1)
    require(len(data) <= 16*1024*1024, "input exceeds 16 MiB")
    return data


def inspect(args):
    if args.trace is not None:
        require(args.rx is None and not args.ring, "JSON already contains the RX stream and ring")
        obj = read_json(args.trace)
        if args.case is not None:
            require(isinstance(obj, dict) and args.case in obj, "unknown trace key")
            obj = obj[args.case]
        return diagnose_trace(obj)
    require(args.case is None, "--case requires a trace collection")
    if args.csv is not None:
        require(args.rx is None and args.ring, "event CSV requires --ring and no --rx")
        meta, _ = analyze(args.csv, args.ring)
        return dict(kind="insufficient", first_diff=None, summary="CSV 仅记录事件，无法核对实际交付字节。",
                    evidence=[f"记录 {meta['events']} 个事件，{meta['cursor_skew']} 处位置与计数不同。"],
                    next="同时记录已知发送流和按顺序交付给应用的字节，再用 --tx 与 --rx 比对。", metadata=meta)
    require(args.rx is not None, "--tx requires --rx")
    return diagnose_bytes(_read(args.tx), _read(args.rx), args.ring)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("trace", nargs="?", type=Path, help="uart-dma/v1 JSON")
    source.add_argument("--tx", type=Path, help="raw transmitted bytes")
    source.add_argument("--csv", type=Path, help="event-only recorder CSV")
    parser.add_argument("--case", help="key inside a JSON trace collection")
    parser.add_argument("--rx", type=Path, help="raw bytes delivered to the application")
    parser.add_argument("--ring", type=int, default=0, help="ring size in bytes")
    parser.add_argument("--json", action="store_true", help="machine-readable output")
    args = parser.parse_args(argv)
    try:
        result = inspect(args)
    except (OSError, ValueError, RecursionError, csv.Error) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 2
    if args.json:
        print(json.dumps(result, sort_keys=True))
    else:
        print(f"[{result['kind']}] {result['summary']}")
        for line in result["evidence"]:
            print(" -", line)
        print("建议", result["next"])
    return {"pass": 0, "insufficient": 3}.get(result["kind"], 1)


if __name__ == "__main__":
    cli_utf8()
    sys.exit(main())
