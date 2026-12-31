"""Generate an offline report of the verified CH340 to STM32F103 captures."""
from html import escape
from pathlib import Path
from statistics import median

from ..stream.check import CLOCK, RING


OUT = Path(__file__).resolve().parents[3] / "build" / "lab" / "external.html"
HALF = RING // 2
MIB = 1024 * 1024


def amount(nbytes):
    return f"{nbytes/MIB:g} MiB" if nbytes >= MIB else f"{nbytes/1024:g} KiB"


def us(cycles):
    return cycles * 1_000_000 / CLOCK


def rate(rows):
    return median(r["bytes_per_s"] for r in rows)


def selector(baud, runs, scale):
    measured = rate(runs)
    return f"""<label for="b{baud}">
<span>{baud:,}</span>
<span class="track" aria-hidden="true"><i style="width:{measured/scale:.5%}"></i>
<em style="left:{baud/10/scale:.5%}"></em></span>
<b>{measured:,.1f}</b>
</label>"""


def panel(baud, rows):
    n = max(r["bytes"] for r in rows)
    runs = [r for r in rows if r["bytes"] == n]
    other = [r for r in rows if r["bytes"] != n]
    speed = rate(runs)
    ref = baud / 10
    slowest = max(r["max_dt"] for r in runs)
    elapsed = median(r["elapsed_s"] for r in runs)
    extra = ""
    for size in sorted({r["bytes"] for r in other}):
        group = [r for r in other if r["bytes"] == size]
        extra += f'<p class="short">另测 {amount(size)} × {len(group)} 轮，接收速率中位数 {rate(group):,.1f} B/s。</p>'
    return f"""<section class="panel p{baud}" aria-label="{baud:,} Bd 测量结果">
<h3>{baud:,} Bd <span>{amount(n)} × {len(runs)} 轮</span></h3>
<p class="ratio"><strong>{speed/ref:.2%}</strong> 标称连续速率</p>
<p>实测 <b>{speed:,.1f}</b> B/s，8N1 参考值 <b>{ref:,.0f}</b> B/s。</p>
<dl>
<div><dt>每轮核对帧数</dt><dd>{runs[0]["frames"]:,}</dd></div>
<div><dt>首末中断间隔</dt><dd>{elapsed:.4f} s</dd></div>
<div><dt>最长半环间隔</dt><dd>{us(slowest):,.2f} µs</dd></div>
<div><dt>队列峰值</dt><dd>{max(r["peak_slots"] for r in runs)} / 512 槽</dd></div>
</dl>{extra}</section>"""


def ledger(rows):
    body = []
    for r in rows:
        body.append(f"""<tr><th scope="row">{escape(r["case"])}</th>
<td>{r["frames"]:,}</td><td>{r["timed_bytes"]:,}</td><td>{r["cycles"]:,}</td>
<td>{r["bytes_per_s"]:,.2f}</td><td>{us(r["min_dt"]):,.2f} – {us(r["max_dt"]):,.2f}</td>
<td>{r["peak_slots"]}</td><td>通过</td></tr>""")
    return "".join(body)


def timing(edges, rates):
    if edges is None:
        return ""
    if ({r["baud"] for r in edges} != set(rates)
            or len({(r["baud"], r["run"]) for r in edges}) != len(edges)):
        raise ValueError("Incomplete or repeated timing groups")
    captures = {r["captures"] for r in edges}
    counts = [r["byte_count"] for r in edges]
    if len(captures) != 1 or min(counts) <= 0:
        raise ValueError("Inconsistent edge sample size")
    count = str(min(counts)) if min(counts) == max(counts) else f"{min(counts)}–{max(counts)}"
    columns = ("ticks_per_bit", "ticks_per_byte", "gap_bits")
    values = {}
    for baud in rates:
        group = [r for r in edges if r["baud"] == baud]
        values[baud] = [median(r[key] for r in group) for key in columns]
    heading = "每字节占用多少个位时间？"
    if 1_000_000 in values and values[1_000_000][2] >= 0.01:
        heading = f"1 MBd 档，相邻字节的起始位平均相隔 {us(values[1_000_000][1]):.2f} µs"
    scale = 10 + max(0.2, max(v[2] for v in values.values()))
    lines = []
    for baud, (bit, byte, gap) in values.items():
        label = f"{gap:+.4f}" if abs(gap) >= 0.00005 else "≈ 0"
        lines.append(f"""<div class="edges">
<b>{baud:,}</b><div class="bits" aria-hidden="true">
<i style="width:{min(10,10+gap)/scale:.5%}"></i><em style="width:{max(0,gap)/scale:.5%}"></em>
</div><span>{bit:,.2f}</span><span>{byte:,.2f}</span><b>{label}</b></div>""")
    return f"""<section class="timing">
<div class="top"><h2>{heading}</h2>
<small>另测 {len(edges)} 轮 · PA10 输入捕获</small></div>
<div class="edges headings"><span>设置 · Bd</span><div>8N1 共 10 位 <span>＋ 额外间隔</span></div>
<span>位宽<small>周期</small></span><span>字节间距<small>周期</small></span>
<span>额外间隔<small>位时间</small></span></div>
{"".join(lines)}
<p class="note">TIM1 通道 3 在每轮开头锁存 {next(iter(captures))} 个下降沿的时间戳，程序据此分析 {count} 个完整字节。
时间按 64 MHz 折算。每轮以平均字节间距除以位宽，再减去 10，得到额外间隔。各列分别取中位数，接近零的负值可能来自采样误差。</p>
</section>"""


def render(rows, edges=None):
    """Accept rows already checked by the external archive auditor."""
    rows = sorted(rows, key=lambda r: (-r["baud"], -r["bytes"], r["run"]))
    if (not rows or len({r["case"] for r in rows}) != len(rows)
            or any(r["mode"] != "external" or r["tx_ticks"] or r["uart_errors"]
                   or r["dma_errors"] or r["host_bytes"] != r["bytes"]
                   or r["frames"] * 32 != r["bytes"] or r["irqs"] * HALF != r["bytes"]
                   or r["timed_bytes"] != r["bytes"] - HALF for r in rows)):
        raise ValueError("Expected verified external RX cases")
    rates = sorted({r["baud"] for r in rows}, reverse=True)
    n = max(r["bytes"] for r in rows)
    runs = {b: [r for r in rows if r["baud"] == b and r["bytes"] == n] for b in rates}
    if not all(runs.values()):
        raise ValueError("All baud rates need the same comparison size")
    scale = max(max(b / 10, rate(group)) for b, group in runs.items()) * 1.035
    controls, selectors, cards, styles = [], [], [], []
    for i, baud in enumerate(rates):
        controls.append(f'<input type="radio" id="b{baud}" name="baud" aria-label="{baud:,} Bd"'
                        + (" checked>" if not i else ">"))
        selectors.append(selector(baud, runs[baud], scale))
        cards.append(panel(baud, [r for r in rows if r["baud"] == baud]))
        styles.append(f"""#b{baud}:checked~.chart [for=b{baud}]{{background:#dff4ed;color:#085a4b}}
#b{baud}:checked~.chart [for=b{baud}] i{{background:#008573}}
#b{baud}:focus-visible~.chart [for=b{baud}]{{outline:3px solid #216c9a}}
#b{baud}:checked~.p{baud}{{display:block}}""")
    values = {
        "COUNT": len(rows), "SIZE": amount(n), "CLOCK": CLOCK // 1_000_000,
        "TOTAL": f"{sum(r['bytes'] for r in rows):,}",
        "FRAMES": f"{sum(r['frames'] for r in rows):,}",
        "STYLES": "\n".join(styles), "RADIOS": "".join(controls),
        "LABELS": "".join(selectors), "PANELS": "".join(cards),
        "LEDGER": ledger(rows), "TIMING": timing(edges, rates),
    }
    result = HTML
    for key, value in values.items():
        result = result.replace("@@" + key + "@@", str(value))
    return result


HTML = """<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>CH340 外接实测 · STM32F103 | UART DMA Replay v1.8</title>
<style>
*{box-sizing:border-box}body{margin:0;background:#f5f7f8;color:#122d3f;font:15px/1.65 system-ui,"Microsoft YaHei",sans-serif;font-variant-numeric:tabular-nums}
header,main,footer{max-width:1040px;width:92%;margin:auto}header,footer,.top,h3{display:flex;align-items:center;justify-content:space-between;gap:10px;flex-wrap:wrap}
header{border-bottom:1px solid #cfdddf;padding:18px 0}
.brand{display:flex;align-items:center;gap:10px;font:700 17px Consolas,monospace}
small,footer,.note,.axis,.key{color:#4a626f;font-size:13px}
small{letter-spacing:.03em}p,h1,h2,h3,dl,dd{margin:0}h1{font-size:clamp(24px,3.4vw,36px);letter-spacing:-.03em;line-height:1.3}
h1 span{color:#007463;white-space:nowrap}h2,h3{font-size:18px}.lead{margin:26px 0 20px}.lead p{margin-top:10px;color:#385463}
.pass{color:#006b56;font-weight:700;border-bottom:3px solid #61cdb3;padding:2px 0}
.route{display:flex;flex-wrap:wrap;align-items:center;gap:4px 11px;font-size:14px;color:#31596a;margin-top:11px}
.route i{font-style:normal;color:#008573}.route span{white-space:nowrap}
article{display:grid;grid-template-columns:1.12fr 1fr;border:1px solid #d3e0e2;border-radius:14px;overflow:hidden;background:white;position:relative}
.chart,.panel{padding:24px 26px;min-width:0}input{position:absolute;opacity:0;width:1px;height:1px}
.axis,label{display:grid;grid-template-columns:87px 1fr 87px;align-items:center;gap:10px;padding:0 10px}
.axis{margin:15px 0 7px}.axis span:last-child{grid-column:3}.axis span:last-child,label b{text-align:right}
label{cursor:pointer;min-height:45px;border-radius:6px;font-size:14px;font-weight:600;margin:3px 0}label:hover{background:#edf4f7}
.track{position:relative;background:#e8eff2}.track i{height:11px;background:#62899b;display:block}
.track em{display:block;position:absolute;top:-4px;height:19px;width:2px;background:#152f43}
.key{display:flex;flex-wrap:wrap;gap:4px 20px;margin-top:14px}
.key span:before{display:inline-block;content:"";background:#008573;vertical-align:middle;margin-right:6px;width:20px;height:9px}
.key span+span:before{width:2px;height:14px;background:#152f43}
.panel{display:none;background:#123344;color:#f6fffd;font-size:14px}
h3 span,.short,dt{color:#c1d7df;font-size:13px;font-weight:400}
.ratio{color:#bce5dc;margin:8px 0 4px;line-height:1.3}
strong{font-size:36px;letter-spacing:-.025em;color:#85ebcb;margin-right:4px}
dl{display:grid;grid-template-columns:1fr 1fr;gap:12px 16px;border-top:1px solid #476171;padding:14px 0 0;margin-top:14px}
dd{font-size:18px;font-weight:650}.short{margin-top:12px}
@@STYLES@@
.note{margin:11px 0 18px}details{border-block:1px solid #cddbdd}
.timing{margin:22px 0}.timing .top{margin-bottom:9px}.edges{display:grid;align-items:center;gap:12px;grid-template-columns:90px 1fr 110px 120px 105px;text-align:right;font-size:14px;padding:6px 0;border-bottom:1px solid #dae3e6}
.edges>:first-child,.headings div{text-align:left}.headings,.headings small{font-size:13px;color:#45606e}.headings small{display:block;font-size:12px}
.headings div span,.edges b:last-child{color:#9a420a}.bits{display:flex}.bits i,.bits em{height:11px}
.bits i{background:linear-gradient(to right,#62899b calc(100% - 2px),transparent 0) 0/10% 100%}
.bits em{background:#be5813}
summary{cursor:pointer;padding:14px 0;font-size:16px;font-weight:650}
.scroll{overflow:auto;max-height:410px;scrollbar-color:#8aa6ac #edf2f2}
table{border-collapse:collapse;width:100%;font-size:13px;white-space:nowrap}
th,td{font-weight:500;text-align:right;padding:7px 9px;border-bottom:1px solid #d5e1e2}th:first-child{text-align:left}
thead th{background:#e5eeed;position:sticky;top:0}tbody th{font-family:Consolas,monospace}td:last-child{color:#006656}
.notes{display:grid;grid-template-columns:1fr 1fr;gap:24px 44px;margin:24px auto}
.notes p{color:#405d6b;font-size:14px;margin-top:6px}footer{padding:14px 0 24px;border-top:1px solid #cfdddf}
code{overflow-wrap:anywhere}
@media(max-width:950px){.chart,.panel{padding:20px}.axis,label{grid-template-columns:74px 1fr 76px;gap:7px;padding:0 7px}}
@media(max-width:790px){article,.notes{grid-template-columns:1fr}.lead{margin:18px 0}.route{font-size:13px;gap:3px 8px}.notes{gap:16px}
.edges{grid-template-columns:1.1fr 1fr 1fr 1fr;font-size:13px;gap:4px}.edges div{display:none}.headings,.headings small{font-size:12px}
header{padding:12px 0}.brand{font-size:15px}.chart,.panel{padding:17px}.axis{margin:9px 0 4px}label{min-height:40px}.key{margin-top:8px}
h2,h3{font-size:16px}dl{gap:9px}dd{font-size:17px}.lead p{font-size:14px}.ratio strong{font-size:30px}}
@media(max-width:420px){.chart,.panel{padding:14px 12px}.axis,label{grid-template-columns:69px 1fr 71px;font-size:13px;gap:5px;padding:0 5px}
small{font-size:12px}.key{gap:4px 12px;font-size:12px}.pass{font-size:14px}dd{font-size:15px}h1{font-size:23px}}
@media print{article{display:block}.panel{display:block;color:#122d3f;background:white;break-inside:avoid}.panel *{color:#122d3f}.scroll{max-height:none;overflow:visible}table{font-size:9px}th,td{padding:3px}}
</style></head>
<body>
<header><div class="brand"><svg aria-hidden="true" width="32" height="22" viewBox="0 0 32 22">
<path d="M0 17H6V5H15V17H24V5H32" fill="none" stroke="#008573" stroke-width="3"/></svg>
UART DMA Replay</div><small>v1.8　/　STM32F103C8T6</small></header>
<main><section class="lead">
<div class="top"><h1>外接 CH340，逐帧核对 <span>@@FRAMES@@ 帧</span></h1>
<div class="pass">@@COUNT@@ / @@COUNT@@ 轮通过</div></div>
<p>主机发送 @@TOTAL@@ B，板端全部接收。每轮的帧序号、载荷和 CRC 均匹配，未记录数据缺口、串口或 DMA 错误。</p>
<div class="route"><span>CH340 发送</span><i>→</i><span>PA10 · USART1 接收</span><i>→</i><span>DMA1 通道 5 · 128 B 环形缓冲</span><i>→</i><span>C11 逐帧校验</span></div>
</section>
<article aria-label="按波特率切换测量结果">
@@RADIOS@@
<section class="chart"><h2>选择波特率，查看 @@SIZE@@ 实测</h2>
<div class="axis"><span>设置 · Bd</span><span>实测 · B/s</span></div>
@@LABELS@@
<div class="key"><span>接收速率</span><span>8N1 参考值 · 波特率 ÷ 10</span></div></section>
@@PANELS@@
</article>
<p class="note">同档同长度的速率和用时取中位数，最长间隔和队列峰值取最大值。8N1 每字节占 10 位，参考值假设字节间无额外停顿。板端按标称时钟换算，实测值可略高于参考值。</p>
@@TIMING@@
<details><summary>查看 @@COUNT@@ 轮原始计数与核对结果</summary>
<div class="scroll" tabindex="0" role="region" aria-label="逐轮数据，可横向滚动">
<table><thead><tr><th>采集目录</th><th>帧数</th><th>计时字节</th><th>DWT 周期</th>
<th>接收 B/s</th><th>半环间隔范围 · µs</th><th>峰值槽数</th><th>复核</th></tr></thead>
<tbody>@@LEDGER@@</tbody></table></div>
<p class="note">每轮对照主机发送回执、接收固件及其 SRAM 回读、调试日志和板端报告。板端保留最后 128 B 供独立比对。</p></details>
<div class="notes">
<section><h2>为什么接收慢一些，帧仍然齐全？</h2>
<p>板内测试用同一时钟循环发送 4 帧。这次 CH340 和单片机使用独立时钟，每轮从序号 0 递增。字节间的停顿会拉低平均速率，板端根据序号和数据检查是否缺帧。短时采样只反映该窗口的节奏，无法单独确定停顿来源。</p></section>
<section><h2>如何计时？</h2>
<p>每收满半环 64 B 触发一次 DMA 中断。用首末中断之间的 DWT 周期数除以标称 @@CLOCK@@ MHz，得到用时。速率用总字节数扣除首个 64 B 后除以用时。每帧 32 B，含 24 B 应用载荷。</p></section>
</div></main>
<footer><span>在仓库根目录离线复核</span><code>python -m bench.f103.external.audit</code></footer>
</body></html>
"""


def main():
    from .audit import check_archive
    from .timing import check_archive as timing_archive
    result = render(check_archive(), timing_archive())
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_bytes(result.encode("utf-8"))
    print(OUT)


if __name__ == "__main__":
    main()
