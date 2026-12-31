"""Render a standalone, script-free v1.7 report after auditing the complete archive."""
from pathlib import Path
from statistics import median

from .check import CASES, CLOCK, RING, check_archive


OUT = Path(__file__).resolve().parents[3] / "build" / "lab" / "continuous.html"
SHORT, LONG, EXTENDED = 32_768, 1_048_576, 10_747_904


def mid(rows, key):
    return median(r[key] for r in rows)


def group(rows, baud, size, offset=0):
    return sorted((r for r in rows if r["baud"] == baud and r["bytes"] == size and
                   r["tx_ticks"] - r["brr"] == offset), key=lambda r: r["run"])


def comparison(rows):
    rates = [115200, 250000, 500000, 1000000]
    groups = [group(rows, b, SHORT) for b in rates]
    scale = max(mid(g, "bytes_per_s") for g in groups)
    result = []
    for baud, runs in zip(rates, groups):
        speed = mid(runs, "bytes_per_s")
        result.append(f"""<div class="line"><b>{baud:,}</b>
<div class="track"><i style="width:{speed/scale*100:.3f}%"></i></div>
<b>{speed:,.1f}</b><span>{len(runs)}/{len(runs)}</span></div>""")
    return "".join(result)


def offset_group(rows, baud, delta):
    runs = group(rows, baud, SHORT, delta)
    sample = runs[0]
    diff = (sample["brr"] / sample["tx_ticks"] - 1) * 100
    name = "发送稍快" if diff > 0 else "发送稍慢" if diff < 0 else "分频一致"
    pct = f"{diff:+.3f}%" if diff else "0.000%"
    return f"""<div class="offset"><small>{name}</small><b>{pct}</b>
<span>周期 {sample['tx_ticks']}</span><span>{mid(runs,'bytes_per_s'):,.1f} B/s</span>
<span>{len(runs)} 轮通过</span></div>"""


def panel(rows, baud, size=LONG):
    long = group(rows, baud, size)
    row = long[0]
    step = 1 if baud == 1000000 else 11
    offsets = "".join(offset_group(rows, baud, i) for i in (step, 0, -step))
    prefix = "三轮测试，速率和计时取中位数" if len(long) == 3 else "单轮实测"
    key = "extra" if size > LONG else f"rate{baud}"
    return f"""<section class="panel {key}" aria-label="{baud:,} Bd · {size/LONG:g} MiB 实测">
<div class="stats">
<div><small>接收速率 · B/s</small><strong>{mid(long,'bytes_per_s'):,.1f}</strong></div>
<div><small>计时区间 · s</small><strong>{mid(long,'elapsed_s'):.5f}</strong></div>
<div><small>每轮交付帧数</small><strong>{row['frames']:,}</strong></div>
<div><small>每轮 DMA 中断</small><strong>{row['irqs']:,}</strong></div>
</div>
<p class="note">{baud:,} Bd · 每轮 {size/LONG:g} MiB · {prefix}。每轮计时覆盖 {row['timed_bytes']:,} B，
最长相邻中断间隔 {max(r['max_dt'] for r in long):,} 个周期，FIFO 峰值 {max(r['peak_slots'] for r in long)} / 512 槽。</p>
<h3>固定接收分频值 {row['brr']}，改变发送速度</h3>
<div class="offsets">{offsets}</div>
<p class="note">各档每轮 32 KiB，速率取三轮中位数。偏差按接收分频值 ÷ 发送位周期 − 1 计算。
中间一列复用下方四档基准数据。</p></section>"""


def ledger(rows):
    def line(r):
        return f"""<tr><th scope="row">{r['case']}</th><td>{r['cycles']:,}</td>
<td>{r['timed_bytes']:,}</td><td>{r['bytes_per_s']:,.3f}</td>
<td>{r['min_dt']:,} – {r['max_dt']:,}</td><td>{r['peak_slots']}</td></tr>"""
    return "".join(line(r) for r in rows)


def render(rows):
    extra = group(rows, 1000000, EXTENDED)
    extended_case = f"local-1000000-{EXTENDED}-64-r1"
    expected = set(CASES) - {extended_case}
    if extra:
        expected.add(extended_case)
    if (len(rows) != 28+int(bool(extra)) or sorted(r["case"] for r in rows) != sorted(expected)
            or any(r["mode"] != "local" or r["timed_bytes"] != r["bytes"]-RING//2
                   or r["uart_errors"] or r["dma_errors"] for r in rows)):
        raise ValueError("Expected the complete local v1.7 archive")
    largest = max(r["bytes"] for r in rows)
    choices = [("fast", 1000000, LONG), ("base", 115200, LONG)]
    if extra:
        choices.insert(0, ("wide", 1000000, EXTENDED))
    controls = "".join(f'<input type="radio" name="speed" id="{key}"'
                       + (' checked>' if i == 0 else '>') for i, (key, _, _) in enumerate(choices))
    labels = "".join(f'<label for="{key}">{"1 MBd" if b == 1000000 else "115,200 Bd"}'
                     f'<small>{size/LONG:g} MiB · {len(group(rows, b, size))} 轮</small></label>'
                     for key, b, size in choices)
    values = {
        "COUNT": str(len(rows)),
        "LARGEST": f"{largest/LONG:g} MiB",
        "MAXBYTES": f"{largest:,}",
        "CONTROLS": controls,
        "LABELS": labels,
        "TOTAL": f"{sum(r['bytes'] for r in rows):,}",
        "FRAMES": f"{sum(r['frames'] for r in rows):,}",
        "CLOCK": str(CLOCK//1_000_000),
        "PANELS": "".join(panel(rows, b, size) for _, b, size in choices),
        "BARS": comparison(rows),
        "ROWS": ledger(rows),
    }
    result = HTML
    for key, value in values.items():
        result = result.replace("@@"+key+"@@", value)
    return result


HTML = """<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>STM32F103 · 连续串口接收 | UART DMA Replay</title>
<style>
*{box-sizing:border-box}body{margin:0;color:#172f40;background:#f3f6f6;font:15px/1.65 system-ui,"Microsoft YaHei",sans-serif;font-variant-numeric:tabular-nums}
main,header{width:min(960px,94%);margin:auto}header{display:flex;align-items:center;gap:12px;padding:19px 0;border-bottom:1px solid #cddada}
.brand,b,code,header small,strong,tbody{font-family:Consolas,monospace}.brand{font-size:16px;font-weight:bold}header small{margin-left:auto;color:#42636b}
h1,h2,h3,p{margin:0}h1{font-size:clamp(24px,4vw,38px);letter-spacing:-.03em;line-height:1.3;margin:10px 0}
h2{font-size:18px}h3{font-size:15px;margin:18px 0 10px}p,small,.note{color:#48636d}.intro{padding:22px 0 18px}.intro b{color:#076e6c;letter-spacing:.04em}
.route{font-size:14px;margin-top:10px;color:#376968;line-height:1.85}.route span{white-space:nowrap}
article{background:white;border:1px solid #d5e1e2;box-shadow:0 5px 16px #11374406;padding:clamp(15px,3vw,28px);border-radius:15px}
input{position:absolute;opacity:0;width:1px;height:1px}.tabs,.heading{display:flex;align-items:center}
.heading{justify-content:space-between;flex-wrap:wrap;gap:10px}.tabs{background:#edf2f4;border-radius:8px;padding:4px}
label{cursor:pointer;font-size:14px;font-weight:600;line-height:1.5;padding:6px 18px;border-radius:6px;color:#46606b;text-align:center}
label small{display:block;color:inherit;font-weight:400}
#wide:checked~.heading [for=wide],#fast:checked~.heading [for=fast],#base:checked~.heading [for=base]{background:#15394b;color:white}
#wide:focus-visible~.heading [for=wide],#fast:focus-visible~.heading [for=fast],#base:focus-visible~.heading [for=base]{outline:3px solid #14958d;outline-offset:2px}
.panel{display:none}#wide:checked~.extra,#fast:checked~.rate1000000,#base:checked~.rate115200{display:block}
.stats,.offsets{display:grid;gap:9px}.stats{grid-template-columns:repeat(4,1fr);margin:18px 0 10px}
.stats div+div{border-left:1px solid #e1e9e8;padding-left:12%}.stats strong{display:block;font-size:clamp(20px,3vw,30px);line-height:1.35}
.offsets{grid-template-columns:repeat(3,1fr)}.offset{text-align:center;background:#f1f5fa;color:#1b486f;border-radius:8px;padding:10px 0}
.offset:nth-child(2){background:#e2f5ed;color:#106454}.offset b{display:block;font-size:22px}.offset span{display:inline-block;font-size:13px;margin:0 7px}
.note{font-size:13px;margin-top:10px}.records{margin:24px 0}.line{display:grid;grid-template-columns:92px 1fr 112px 48px;gap:14px;align-items:center;text-align:right;margin-top:9px}
.line>*:first-child{text-align:left}.line span{color:#126a5c}.legend{font-size:13px;color:#526e78}.track{background:#dfe8e7;border-radius:2px;overflow:hidden}.track i{display:block;height:13px;background:#107c70}
summary{cursor:pointer;font-weight:650;padding:13px 0}.scroll{overflow:auto;max-height:365px}table{width:100%;font-size:13px;border-collapse:collapse;white-space:nowrap}
th,td{font-weight:500;text-align:right;padding:8px;border-bottom:1px solid #d5e1e2}th:first-child{text-align:left}thead th{position:sticky;top:0;background:#e5efee}
details{border-block:1px solid #cddada}footer{display:flex;justify-content:space-between;gap:8px;flex-wrap:wrap;padding:15px 0 28px;color:#536f77;font-size:13px}
@media(max-width:760px){header{padding:14px 0;gap:6px}.brand{font-size:14px}header small{font-size:11px}.tabs{width:100%}label{flex:1;padding:6px 1px;font-size:13px}label small{font-size:11px}
.stats{grid-template-columns:repeat(2,1fr);gap:10px}.stats div:nth-child(3){border:0;padding:0}.stats div+div{padding-left:9%}
.stats strong{font-size:22px}.offsets{gap:5px}.offset b{font-size:17px}.offset span{font-size:12px;display:block;margin:2px 0}
.line{grid-template-columns:67px 1fr 78px 30px;gap:6px;font-size:13px}.legend{font-size:12px}body{font-size:14px}.intro{padding-top:14px}}
@media(max-width:365px){.offset b{font-size:15px}.offset span{font-size:11px}.stats strong{font-size:19px}}
@media print{body{background:white}.tabs{display:none}article{padding:12px}.panel{break-inside:avoid;display:block}}
</style></head><body>
<header><svg aria-hidden="true" width="35" height="24" viewBox="0 0 35 24"><path fill="none" stroke="#08766d" stroke-width="3" d="M0 19H7V5H17V19H26V5H35"/></svg>
<span class="brand">UART DMA Replay</span><small>v1.7 / Cortex-M3</small></header>
<main><div class="intro"><b>STM32F103C8T6 &nbsp;·&nbsp; USART1 &nbsp;·&nbsp; 8N1</b>
<h1>连续接收 @@LARGEST@@，DMA 跟得上吗？</h1>
<p>@@COUNT@@ 轮实机测试全部通过，累计接收 @@TOTAL@@ B，交付 @@FRAMES@@ 帧。单轮最多 @@MAXBYTES@@ B，均未记录缺口或串口、DMA 错误。</p>
<div class="route"><span>TIM2 → DMA1 CH2</span> → <span>PA10 弱上下拉切换</span> → <span>USART1_RX → DMA1 CH5</span></div></div>
<article aria-label="单轮长测和发送分频偏差对照">
@@CONTROLS@@
<div class="heading"><h2>连续长测与分频偏差</h2><div class="tabs">@@LABELS@@</div></div>
@@PANELS@@
</article>
<section class="records"><h2>四档基准 · 每轮 32 KiB</h2>
<div class="line legend"><span>标称 Bd</span><div></div><span>中位速率 B/s</span><span>通过</span></div>
@@BARS@@
<p class="note">DWT 从第一次接收 DMA 中断计到最后一次，首个半环的 64 B 不在计时区间内。
速率用总字节数减去 64 B，再除以计时秒数。统计包含帧头、校验和分隔符。</p>
<p class="note">发送端使用 TIM2 与 DMA 连续循环四个 32 B 测试帧，按序核对帧号和载荷。
定时器与串口共用板内 @@CLOCK@@ MHz 时钟。分频偏差试验仅覆盖所列档位。外接独立时钟的测量见 v1.8 的 external.html。</p></section>
<details><summary>查看 @@COUNT@@ 轮计时与缓冲记录</summary>
<div class="scroll" tabindex="0" role="region" aria-label="逐轮计数，可滚动">
<table><thead><tr><th>档案 · 标称速率 / 字节数 / 周期 / 轮次</th><th>DWT 周期</th><th>计时字节</th><th>速率 B/s</th><th>中断间隔范围 · 周期</th><th>峰值槽数</th></tr></thead>
<tbody>@@ROWS@@</tbody></table></div></details>
<footer><span>已核对固件、SRAM 回读、报告和调试日志</span><code>python -m bench.f103.stream.check</code></footer>
</main></body></html>
"""


def main():
    result = render(check_archive())
    OUT.parent.mkdir(exist_ok=True, parents=True)
    OUT.write_bytes(result.encode("utf-8"))
    print(OUT)


if __name__ == "__main__":
    main()
