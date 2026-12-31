"""Reuse the offline viewer to compare paired captures with one click."""
import json

from engine import ROOT
from bench.dump import LENGTHS, ORDERS, METHODS

STYLE = """
.workspace .panel{height:344px}
.status{min-height:74px;padding:9px 0}
.panel-head{min-height:48px;padding:9px 16px}
.controls{padding:9px 16px}
.event:not(.head){height:34px}
#note8{background:#1c344b;padding:8px 13px;color:#dcebf7;font-size:13px;line-height:1.6;margin:0 15px 9px;border-left:3px solid #77dbbb;border-radius:3px}
#note8 strong{display:block;color:white}
.brand small{font:600 13px var(--code);letter-spacing:.02em}
#overview{display:flex;gap:12px;align-items:center;justify-content:space-between;flex-wrap:wrap;margin-top:12px}
#origin,.totals,.totals span{display:flex;align-items:center;gap:8px}
#origin{font-size:13px;flex-wrap:wrap}
#origin strong{display:flex;align-items:center;gap:8px;color:#254b6e}
#origin strong:before{content:"";width:9px;height:9px;border-radius:50%;background:currentColor}
#origin strong.real{color:#006f68}
#baud{color:var(--muted);font:13px var(--code)}
.totals{font-size:13px;color:var(--muted);gap:0}
.totals span{padding:0 16px;border-left:1px solid #cbd6df}
.totals span:first-child{border:0;padding-left:0}
.totals span:last-child{padding-right:0}
.totals b{color:var(--ink);font:600 16px var(--code)}
.totals .fail{color:var(--warn)}
.totals .ok{color:var(--accent)}
#dwt{border-top:1px solid #304256;padding:7px 16px 8px;background:#152c42}
#dwt .readings{display:flex;gap:7px 20px;align-items:center;flex-wrap:wrap;font-size:12px}
#dwt b{font:600 14px var(--code);color:white}
#dwt .active b{color:#91ffe0}
#dwt small{display:block;font-size:12px;line-height:1.5;margin-top:4px}
#dwtLabel{color:#b7cedf;font-weight:600}
#panel8{display:flex;align-items:center;gap:14px;flex-wrap:wrap;margin:10px 0 0}
#panel8 select{width:96px}
#panel8 label{font-size:13px}
#panel8 .ab{display:grid;grid-template-columns:repeat(4,1fr);gap:8px;flex:1}
#panel8 button{min-height:42px;height:auto;gap:14px;font-size:13px}
#panel8 b{font:600 15px var(--code);color:var(--accent)}
#panel8 b.fail{color:var(--warn)}
#panel8 button[aria-pressed=true]{background:#e1f4ef;border-color:var(--accent);box-shadow:inset 0 0 0 1px var(--accent)}
#panel8 small{font-size:12px}
@media(max-width:1160px){.workspace .panel{height:374px}#panel8 button{gap:6px;padding:0 6px}}
@media(max-width:1020px){#panel8 .ab{grid-template-columns:repeat(2,1fr);min-width:460px}}
@media(max-width:965px){.workspace .panel{height:350px}.memrow{font-size:13px}.brand small{display:block}}
@media(max-width:760px){.brand small{display:none}.workspace .panel.memory{height:394px}}
@media(max-width:670px){
 .memrow{grid-template-columns:35px repeat(var(--cols),minmax(22px,1fr))}
 .workspace .panel.memory{height:auto}
 #memory{flex:none;max-height:165px}
 #note8{padding:8px 12px}
 #overview{gap:8px}
 #origin{width:100%;justify-content:space-between;gap:4px}
 #origin strong{font-size:12px;gap:5px}
 #baud{font-size:12px}
 .totals{width:100%;justify-content:space-between;font-size:12px}
 .totals span{padding:0 9px;gap:5px}
 #panel8{gap:8px}
 #panel8 .ab{min-width:100%;gap:5px}
 #panel8 button{gap:5px;font-size:12px;padding:0 4px}
 #panel8 b{font-size:13px}
 #dwt .readings{display:grid;grid-template-columns:auto 1fr;gap:4px 10px}
 #dwtLabel{grid-row:span 2}
 #dwt .reading{display:flex;align-items:center;justify-content:space-between}
 .brand small{display:block}
}
@media(max-width:375px){#panel8 button{white-space:normal;flex-wrap:wrap;gap:0 5px}.totals span{padding:0 5px}.stats small{font-size:11px}#dwt .readings{display:flex}#dwt .reading{width:100%}}
"""
PANEL = """
<section id="overview" aria-label="本次采集汇总">
 <div id="origin"><strong class="{kind}">{title}</strong><span id="baud">{baud}</span></div>
 <div class="totals">
  <span>测试 <b>{count}</b> 组</span>
  <span>Size 异常 <b class="{size_style}" id="sizeFails">{size}</b></span>
  <span>NDTR 异常 <b class="{ndtr_style}" id="ndtrFails">{ndtr}</b></span>
 </div>
</section>
<div id="panel8">
 <label>发送长度　<select id="amount" aria-label="发送长度"></select></label>
 <div class="ab" id="variants"></div>
</div>
"""
CLOCK = """
<div id="dwt" hidden>
 <div class="readings" aria-live="polite">
  <span id="dwtLabel"></span>
  <span id="sizeReading" class="reading">Size <b id="sizeCycles"></b> <span id="sizeTime"></span></span>
  <span id="ndtrReading" class="reading">NDTR <b id="ndtrCycles"></b> <span id="ndtrTime"></span></span>
 </div>
 <small>16 MHz 下每 16 周期为 1 μs。两段计时都包含读表开销，NDTR 段还读取寄存器，各自交付量可能不同。</small>
</div>
"""
SCRIPT = """
function showCycles(e){
 const box=el("dwt");
 box.hidden=select.value==="file"||!e.dwt;
 if(box.hidden)return;
 set("dwtLabel","DWT · #"+(step+1)+" "+e.irq);
 for(const key of ["size","ndtr"]){
  const [cycles,bytes]=e.dwt[key];
  set(key+"Cycles",cycles+" 周期");
  set(key+"Time"," · "+(cycles/16).toFixed(2)+" μs · "+bytes+" B");
  el(key+"Reading").classList.toggle("active",trace.adapter===key);
 }
}
function explainCapture(e,previous){
 showCycles(e);
 const box=el("note8");
 box.replaceChildren();
 box.hidden=select.value==="file"||!["UDR8","UDR9"].includes(trace.capture);
 if(box.hidden)return;
 const heading=document.createElement("strong");
 const moved=e.out.length/2;
 const prior=step===0?0:trace.events[step-1].pos;
 const late=step>0 && previous===e.at && e.irq!=="IDLE";
 let text;
 if(late && moved && trace.kind==="extra"){
  const stale=Math.max(0,20-e.at%20);
  const newer=Math.max(0,moved-stale);
  const origin=e.at>20?"上一圈数据":"尚未写入的槽位值";
  heading.textContent="位置从 "+prior+" 退到 "+e.pos+"，被当成缓冲区回绕";
  text="DMA 没有写入新字节。接收器又读出 "+Math.min(stale,moved)+" B "+origin+(newer?"，以及本圈已交付的前 "+newer+" B":"")+"。";
 }else if(late && !moved){
  heading.textContent="同一批数据只交付一次";
  text="两次处理期间没有新字节。"+(trace.adapter==="ndtr"?"实时计数保持在 "+e.ndtr+"，写入下标仍为 "+(e.pos%20)+"。":"两次报告的位置相同。")+"本次交付 0 B。";
 }else{
  heading.textContent="本次交付 "+moved+" B";
  text="上次取到位置 "+prior+"，本次使用位置 "+e.pos+"。"+(trace.adapter==="ndtr"?"位置由当前 DMA 剩余计数换算。":"位置取自回调的 Size 参数。");
 }
 box.append(heading,document.createTextNode(text))
}

const amount=el("amount"),variants=el("variants");
const modes=["IDLE 先 · Size","IDLE 先 · NDTR","DMA 先 · Size","DMA 先 · NDTR"];
for(let i=0;i<demos.length;i+=4)amount.add(new Option(demos[i].bursts[0]+" B",String(i)));
function syncPanel(){
  const code=select.value;
  el("overview").style.display=code==="file"?"none":"";
  if(code==="file"){amount.value="";variants.replaceChildren();return;}
  const base=Number(code)-Number(code)%4;
  amount.value=String(base);
  variants.replaceChildren();
  modes.forEach((label,index)=>{
    const i=base+index,r=demos[i].result;
    const btn=document.createElement("button"),value=document.createElement("b");
    btn.textContent=label;value.textContent=r.received+" B";
    if(r.kind!=="pass")value.className="fail";
    btn.setAttribute("aria-pressed",Number(code)===i);
    btn.append(value);
    btn.onclick=()=>{select.value=String(i);choose();syncPanel();variants.children[index].focus({preventScroll:true})};
    variants.append(btn)
  });
}
amount.onchange=()=>{
  select.value=String(Number(amount.value)+(select.value==="file"?0:Number(select.value)%4));
  choose();syncPanel()
};
select.addEventListener("change",syncPanel);
syncPanel();
"""


def render(report):
    html = (ROOT / "viewer.html").read_text(encoding="utf8")
    simulated = report["simulated"]
    single_wire = not simulated and bool(report.get("baud"))
    title = ("ARM 功能模拟" if simulated else
             "KW407A 实测 · PB6 单线自收" if single_wire else "F4 内存回读")
    baud = f'{int(report["baud"])} Bd' if single_wire else ""
    # Keep both raw DWT intervals on either trace of a trial. Clocks from
    # simulated runs and traces imported by a reader are never shown.
    readings = {}
    if not simulated and report.get("timing", True):
        for event in report["events"]:
            if all(event.get(m + "_cycles") is not None for m in METHODS):
                readings[event["trial"], event["index"]] = {
                    m: (event[m + "_cycles"], event[m + "_bytes"]) for m in METHODS
                }
    totals = report["totals"]
    size, ndtr = (totals[m + "_failures"] for m in METHODS)
    panel = PANEL.format(title=title, baud=baud, kind="real" if not simulated else "model",
                         count=len(report["trials"]), size=size, ndtr=ndtr,
                         size_style="fail" if size else "ok", ndtr_style="fail" if ndtr else "ok")
    samples = []
    for n in (11,) + tuple(v for v in LENGTHS if v != 11):
        for order in reversed(ORDERS):
            key = f"{n:02d}-{order}"
            for method in METHODS:
                record = report["traces"][key + "-" + method].copy()
                record["events"] = [dict(event) for event in record["events"]]
                for i, event in enumerate(record["events"]):
                    if (key, i) in readings:
                        event["dwt"] = readings[key, i]
                label = "IDLE 先处理" if order == "idle-first" else "DMA 先处理"
                receiver = "Size" if method == "size" else "NDTR"
                record["name"] = f"{n} B · {label} · {receiver}"
                record["source"] = f"{title} · {label}"
                samples.append(record)
    payload = json.dumps(samples, ensure_ascii=False, separators=(",", ":")).replace("<", "\\u003c")
    start, end = "/* DEMOS-BEGIN */", "/* DEMOS-END */"
    html = html.split(start)[0] + start + payload + end + html.split(end)[1]
    html = html.replace('<div class="row memfooter">',
                        '<div id="note8" hidden></div>' + CLOCK + '<div class="row memfooter">')
    html = html.replace('set("explain",', 'explainCapture(e,prev);set("explain",')
    html = html.replace('cols=Math.min(16,n)', 'cols=Math.min(innerWidth<700?8:16,n)')
    html = html.replace("串口事件回放", "v0.9")
    html = html.replace("· 串口回放</title>", f"· v0.9 · {title} {baud}</title>")
    html = html.replace("</style>", STYLE + "</style>").replace('<main class="wrap">',
                                                             '<main class="wrap">' + panel)
    html = html.replace('select.value="file";load(next);', 'select.value="file";load(next);syncPanel();')
    return html.replace("</script>", SCRIPT + "</script>")
