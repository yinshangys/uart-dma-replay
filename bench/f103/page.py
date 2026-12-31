"""Build the standalone F103 demo only after all captures pass offline checks."""
from pathlib import Path
import struct

from .check import DATA, check_archive


def view(words, delayed):
    start = 16 + 40 * delayed
    _, sent, irq, ht, tc, both, _, accepted, _, frames, _, gaps, _, _, first = words[start:start+15]
    at = words[13]
    states = []
    for seq in range(at-1, at+5):
        kind, label = "ok", "交付"
        if delayed:
            if at <= seq < first-1:
                kind, label = "lost", "放弃"
            elif seq == first-1:
                kind, label = "sync", "找分隔符"
            elif seq == first:
                kind, label = "back", "恢复交付"
        states.append(f'<li class="{kind}"><b>#{seq}</b>{label}</li>')
    if delayed:
        why = (f"固件暂时屏蔽中断，#{at} 和 #{at+1} 的半传输、全传输标志同时挂起。"
               f"接收组件放弃这两帧共 {sent-accepted} B。解析器读到 #{first-1} 末尾的分隔符后，"
               f"从 <strong>#{first}</strong> 恢复交付。")
    else:
        why = (f"每写入 {words[14]} B 就处理一次中断。半传输和全传输交替出现，"
               f"接收组件接纳全部 {accepted:,} B，解析器按序交付全部 {frames} 帧。")
    return f"""<section class="mode m{delayed}" aria-label="{'延迟服务' if delayed else '正常服务'}">
<div class="numbers">
<div><small>交付帧数</small><strong>{frames}<em> / {words[12]}</em></strong></div>
<div><small>中断次数</small><strong>{irq}</strong></div>
<div><small>标志合并</small><strong>{both}</strong></div>
<div><small>缺口数</small><strong>{gaps}</strong></div>
</div><ol>{''.join(states)}</ol>
<p class="explain">{why}</p>
<div class="raw"><span>单独 HT <b>{ht}</b></span><span>单独 TC <b>{tc}</b></span>
<span>DMA 写入 <b>{sent:,} B</b></span><span>组件接纳 <b>{accepted:,} B</b></span></div></section>"""


def render(rows):
    core = [r for r in rows if r["case"].startswith("core-")]
    timer = [r for r in rows if r["case"].startswith("timer-")]
    uart = [r for r in rows if r["case"].startswith("uart-")]
    if any(len(group) != 3 for group in (core, timer, uart)):
        raise ValueError("Expected three runs each for core, timer and UART")
    # Both sources record the same two 40-word trials, while USART also
    # records a 16-word trailer describing its input waveform generator.
    reports = [(DATA/r["case"]/"dma.bin").read_bytes() for r in uart+timer]
    if len({raw[64:384] for raw in reports}) != 1:
        raise ValueError("Cannot combine DMA paths with differing trial results")
    w = struct.unpack_from("<96I", reports[0])
    rounds = "".join(
        f"""<tr><th scope="row">R{i}</th><td>{a['frames']:,}</td>
<td>{b['normal_frames']} / {b['recovery_frames']}</td>
<td>{c['normal_frames']} / {c['recovery_frames']}</td>
<td>#{c['first_recovered']}</td></tr>"""
        for i, (a, b, c) in enumerate(zip(core, timer, uart), 1))
    return (HTML.replace("@@MODES@@", view(w, 0)+view(w, 1))
            .replace("@@RUNS@@", rounds)
            .replace("@@TOTAL@@", f"{sum(r['dma_bytes'] for r in timer):,}")
            .replace("@@UART@@", f"{sum(r['dma_bytes'] for r in uart):,}")
            .replace("@@EACH@@", f"{uart[0]['dma_bytes']:,}")
            .replace("@@CORE@@", f"{core[0]['bytes']:,}")
            .replace("@@RECOVERY@@", str(uart[0]["first_recovered"])))


HTML = """<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>STM32F103 · 环形 DMA 缺口复现 | UART DMA Replay</title>
<style>
*{box-sizing:border-box}body{margin:0;color:#172f40;background:#f3f6f6;font:15px/1.65 system-ui,"Microsoft YaHei",sans-serif;font-variant-numeric:tabular-nums}
main,header{width:min(960px,94%);margin:auto}header{display:flex;align-items:center;gap:12px;padding:21px 0;border-bottom:1px solid #cddada}
.brand,code,b,em,.raw,header small{font-family:Consolas,monospace}.brand{font-size:16px;font-weight:bold}header small{margin-left:auto;color:#42636b}
h1,h2,p{margin:0}h1{font-size:clamp(24px,4vw,38px);letter-spacing:-.03em;line-height:1.3;margin:10px 0}
h2{font-size:18px}p,small,.hint{color:#48636d}.intro{padding:25px 0 20px}.intro b{color:#076e6c;letter-spacing:.05em}
.route{display:flex;align-items:center;flex-wrap:wrap;gap:4px 10px;margin-top:16px;color:#0f645e;font-size:14px}
.route span{display:flex;align-items:center;gap:8px}.route span+span:before{content:'→';color:#5f807f}
.route b{font-size:14px;background:#e1eeeb;letter-spacing:0;padding:4px 8px;border-radius:4px}
article{background:white;border:1px solid #d5e1e2;box-shadow:0 5px 16px #11374406;padding:clamp(15px,3vw,30px);border-radius:15px}
input{position:absolute;opacity:0;width:1px;height:1px}.tabs,.heading{display:flex;align-items:center}
.heading{justify-content:space-between;flex-wrap:wrap;gap:12px}.tabs{background:#edf2f4;border-radius:8px;padding:4px}
label{cursor:pointer;font-size:14px;font-weight:600;line-height:2.35;padding:0 18px;border-radius:6px;color:#46606b}
#normal:checked~.heading [for=normal],#delay:checked~.heading [for=delay]{background:#15394b;color:white}
#normal:focus-visible~.heading [for=normal],#delay:focus-visible~.heading [for=delay]{outline:3px solid #14958d;outline-offset:2px}
#normal:checked~.m1,#delay:checked~.m0{display:none}.numbers,ol{display:grid;gap:8px}.numbers{grid-template-columns:repeat(4,1fr);margin:24px 0}
.numbers div+div{border-left:1px solid #e1e9e8;padding-left:17%}.numbers strong{display:block;font:700 clamp(23px,4vw,32px)/1.35 Consolas,monospace}
em{font-size:.55em;font-style:normal;color:#69838c}ol{padding:0;margin:0;list-style:none;grid-template-columns:repeat(6,1fr)}
li{border-top:4px solid;padding:12px 1px;border-radius:4px;text-align:center;color:#116657;background:#e2f5ec;font-size:14px}
li b{display:block;font-size:21px}.lost{color:#a13326;background:repeating-linear-gradient(130deg,#fff2ed 0 6px,#fceae4 6px 10px)}
.sync{color:#865309;background:#fff1cd}.back{color:#fff;background:#0d716a;border-color:#0d716a}
.explain{margin:18px 0;color:#203e4c;min-height:3.3em}.raw{display:flex;flex-wrap:wrap;gap:8px 24px;border-top:1px solid #e3ebeb;padding-top:15px;color:#48636d;font-size:13px}.raw b{color:#163649}
.hint{font-size:13px;margin-top:12px}.records{margin-top:26px}table{width:100%;font-size:14px;border-collapse:collapse;margin:10px 0}
th,td{font-weight:500;text-align:right;padding:9px 4px;border-bottom:1px solid #d5e1e2}th:first-child{text-align:left}
thead{color:#536f77}tbody td:last-child{color:#076e6c;font-weight:650}footer{display:flex;justify-content:space-between;gap:8px;flex-wrap:wrap;padding:16px 0 32px;color:#536f77;font-size:13px}
@media(max-width:600px){header{padding:14px 0;gap:6px}.brand{font-size:14px}header small{font-size:11px}.tabs{width:100%}label{flex:1;text-align:center;padding:0 3px}
.numbers{gap:5px;margin:16px 0}.numbers div+div{padding-left:10%}.numbers strong{font-size:20px}.numbers small{font-size:11px}
em{display:block}ol{grid-template-columns:repeat(3,1fr);gap:6px}li{padding:7px 0;font-size:13px}li b{font-size:18px}
table{font-size:12px}th,td{padding:8px 1px}body{font-size:14px}.raw{gap:6px 12px}}
@media print{body{background:white}.tabs{display:none}article{padding:12px}header,.intro{padding:8px 0}}
</style></head><body>
<header><svg aria-hidden="true" width="35" height="24" viewBox="0 0 35 24"><path fill="none" stroke="#08766d" stroke-width="3" d="M0 19H7V5H17V19H26V5H35"/></svg>
<span class="brand">UART DMA Replay</span><small>v1.6 / Cortex-M3</small></header>
<main><div class="intro"><b>STM32F103C8T6 &nbsp;·&nbsp; USART1 实机接收</b>
<h1>中断晚了一圈，哪一帧能恢复？</h1>
<p>64 B 环形缓冲区，每帧 32 B。串口与定时器两条路径各跑三轮，延迟服务后均从 #@@RECOVERY@@ 恢复交付。帧编号从 0 开始。</p>
<div class="route" aria-label="串口实测信号路径"><span><b>TIM2_UP</b></span><span><b>DMA1 CH2</b></span>
<span>PA10 弱上下拉切换</span><span><b>USART1_RX</b></span><span><b>DMA1 CH5</b></span></div>
<p class="hint">PA10 无需跳线。片内定时器和 USART 共用时钟，逐字节发送，标称 115,200 Bd，实际分频为 8 MHz ÷ 69。</p></div>
<article aria-label="中断服务策略对照">
<input type="radio" id="normal" name="mode"><input type="radio" id="delay" name="mode" checked>
<div class="heading"><h2>同一组输入，两种中断时机</h2><div class="tabs">
<label for="normal">正常服务</label><label for="delay">延迟服务</label></div></div>
@@MODES@@
<div class="hint">按固件计数和序列断言重建帧顺序，未采集逐帧时间戳。HT 表示半传输，TC 表示全传输。</div>
</article>
<section class="records"><h2>九次板上运行均通过校验</h2>
<p class="hint">按交付帧数统计。TIM2 与 USART1 两列分别列出正常服务 / 延迟服务的结果。</p>
<table aria-label="组件、定时器 DMA 与串口接收各三次独立运行">
<thead><tr><th>轮次</th><th>组件自测</th><th>TIM2</th><th>USART1</th><th>恢复帧</th></tr></thead>
<tbody>@@RUNS@@</tbody></table>
<p class="hint">组件自测每轮使用 @@CORE@@ B 软件混合事件流，三轮均无缺口。TIM2 直接触发 DMA 的对照组累计搬运 @@TOTAL@@ B。USART1 硬件接收每轮 @@EACH@@ B，三轮合计 @@UART@@ B。板内持续接收和外部独立时钟的补测分别见 continuous.html 和 external.html。</p></section>
<footer><span>固件回读、结果区与调试日志均已核对</span><code>python -m bench.f103.check</code></footer></main>
</body></html>
"""


def main():
    rows = check_archive()
    page = render(rows)
    target = DATA.parents[2] / "build" / "lab" / "f103.html"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(page.encode("utf-8"))
    print(target)


if __name__ == "__main__":
    main()
