"""Standalone FreeRTOS receive-path dashboard for validated board recordings."""
import json


def render(rows, soak):
    """Embed the recorded ISR and receive task series in an offline HTML page."""
    rows = list(rows)
    if not rows:
        raise ValueError("no FreeRTOS trials")
    data = json.dumps([rows, list(soak)], ensure_ascii=True, allow_nan=False,
                      sort_keys=True, separators=(",", ":")).replace("<", r"\u003c")
    return _PAGE.replace("__MEASURED__", data)


_PAGE = r"""<!doctype html>
<html lang="zh-CN"><head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; base-uri 'none'; form-action 'none'">
<title>UART DMA Replay · FreeRTOS 实机回放</title>
<style>
*{box-sizing:border-box}
:root{--ink:#14273b;--muted:#506379;--line:#d8e2e9;--teal:#006d64;--mono:"Cascadia Mono",Consolas,monospace;--warn:#91500b;--loss:#aa391f;--radius:10px}
body{margin:0;background:#f2f6f8;color:var(--ink);font:14px/1.5 "Segoe UI","Microsoft YaHei",sans-serif;font-variant-numeric:tabular-nums}
h1,h2,p{margin:0}h1{font-size:19px;letter-spacing:-.4px}h2{font-size:15px}
button,select{font:inherit;color:inherit;cursor:pointer;border:1px solid #cbd7df;background:white;border-radius:6px;padding:0 10px;min-height:31px}
button:hover:enabled,select:hover{border-color:var(--teal)}
button:disabled{opacity:.56;cursor:default}
:focus-visible{outline:3px solid #359ce5;outline-offset:2px}
header{background:white;border-bottom:1px solid var(--line)}
main,.wrap{width:min(1290px,95%);margin:auto}
.flex,.row,label,.brand,.toolbar{display:flex;align-items:center;flex-wrap:wrap;gap:9px}
.flex{justify-content:space-between}.wrap{padding:11px 0}
.brand svg{background:var(--teal);width:32px;height:32px;border-radius:8px}
small,.meta,footer{color:var(--muted);font-size:12px}
.meta{border-left:1px solid var(--line);padding-left:13px;margin-left:4px;font-size:13px}
.brand small,.num,b,select{font-family:var(--mono)}
.filters{padding:12px 0}.filters h2{font-size:14px}
#delays{display:flex;gap:5px}#delays button{font:600 14px var(--mono);min-width:49px}
#delays [aria-pressed=true]{color:white;background:var(--teal);border-color:var(--teal)}
#cards{display:grid;grid-template-columns:repeat(auto-fit,minmax(265px,1fr));gap:10px}
@media(min-width:721px) and (max-width:1160px){#cards{grid-template-columns:repeat(2,minmax(0,1fr))}}
.card,.panel{min-width:0;background:white;border:1px solid var(--line);border-radius:var(--radius);padding:13px 16px}
.card{display:block;width:100%;text-align:left;padding:12px 16px;position:relative}
.card[aria-pressed=true]{border-color:var(--teal);box-shadow:inset 0 0 0 1px var(--teal)}
.badge{white-space:nowrap;padding:2px 8px;font-size:12px;border-radius:5px;font-weight:600}
.good{color:var(--teal);background:#ddf5ed}.warn{color:var(--warn);background:#fff1d8}.loss{color:var(--loss);background:#ffebe3}
.line2{margin-top:4px;align-items:baseline;gap:4px}.big{font:700 25px/1.3 var(--mono);letter-spacing:-.8px}
.bar{display:flex;background:#e3eaf0;height:5px;border-radius:3px;margin:6px 0 7px;overflow:hidden}
.bar span{background:#269686}.bar .loss{background:#e56747}.bar .warn{background:#e5a048}
.card .note{font-size:12px;color:var(--muted)}
.split{display:grid;grid-template-columns:1.53fr 1fr;gap:11px;margin:11px 0}
.dark{background:#10263b;color:#f9fbfc;border-color:#10263b}
.dark small{color:#b7cfe0}.dark button{background:#1b3952;border-color:#436077;padding:0 9px;min-height:27px;font-size:12px}
.dark button:hover:enabled{border-color:#8ddacb}.toolbar{gap:5px}
.chart{display:grid;grid-template-columns:52px 1fr;gap:9px 8px;align-items:center;margin:15px 4px 4px 0;font:12px var(--mono)}
#plot{position:relative;padding:1px 0;cursor:crosshair;touch-action:pan-y;user-select:none;background:repeating-linear-gradient(90deg,#244359 0px,#244359 1px,transparent 1px,transparent 25%)}
#axis{display:flex;justify-content:space-between;color:#b7cfe0;font-size:11px}
.names{display:grid;gap:12px;color:#d0e1ed}.names span{line-height:24px}
.track{position:relative;height:24px;background:linear-gradient(transparent 21px,#3a5369 21px,#3a5369 22px,transparent 22px)}
#task{margin-top:12px}.mark{width:5px;position:absolute;bottom:2px;transform:translateX(-50%);border-radius:2px;background:#6ee2c8}
#task .mark{background:#88bafa}.mark.reject{background:#ffb364}
#needle{position:absolute;top:-4px;bottom:-2px;width:1px;background:white;pointer-events:none;box-shadow:0 0 3px #17273b}
#needle:before{content:"";position:absolute;left:-3px;top:-2px;border:4px solid transparent;border-top-color:white}
#point{background:#1e3b53;border-radius:6px;padding:8px 10px;font-size:13px;min-height:35px;margin-top:10px;color:#f4f8ff;line-height:1.55}
#legend{display:block;margin-top:7px}.mint{color:#6ee2c8}.blue{color:#88bafa}.orange{color:#ffb364}
.inspect{display:flex;flex-direction:column;gap:8px}
#signal{font-size:13px;line-height:1.65;overflow-wrap:anywhere}
#facts{display:grid;grid-template-columns:repeat(3,1fr);gap:8px;padding:7px 0;border-block:1px solid #e2e9ee}
#facts b{display:block;font-size:17px;white-space:nowrap}
#meaning{font-size:13px;color:#3e5467}
.bytegrid{display:grid;grid-template-columns:42px repeat(var(--cols),minmax(0,1fr));margin-top:6px;gap:3px}
.bytegrid span{background:#f1f5f8;border-radius:3px;text-align:center;font:14px/24px var(--mono)}
.bytegrid .axis{background:none;color:var(--muted);font-size:12px}
.bytegrid .diff{background:#fff2e9;color:#943919}.bytegrid .first{background:#ffdfc7;color:#892f11;font-weight:700}
#bytesPanel button{font-size:12px;min-height:28px}
details{margin:11px 0}summary{cursor:pointer}summary strong{margin-right:10px}
#longInfo{font-size:13px;color:var(--teal);font-weight:600}
table{border-collapse:collapse;width:100%;font-size:13px;margin:10px 0}th,td{text-align:right;padding:5px 3px;border-bottom:1px solid var(--line)}
td{font-family:var(--mono)}td:first-child,th:first-child{text-align:left}
footer{padding:0 0 14px}
@media(max-width:980px){
 .split{grid-template-columns:1fr}.card{padding:11px 12px}.meta{display:none}.wrap,.filters{gap:8px}
 .card .flex{gap:5px}.card strong{font-size:13px}.big{font-size:21px}
}
@media(max-width:720px){
 main,.wrap{width:94%}.wrap{padding:10px 0}.controls{justify-content:space-between;width:100%}
 .filters{padding:9px 0}.filters .row{width:100%;gap:6px}.filters .row small{margin-left:auto}
 #delays{width:100%}#delays button{min-width:0;padding:0 5px;flex:1;min-height:35px}
 #cards{grid-template-columns:1fr;gap:6px}
 .card{padding:9px 11px;display:grid;grid-template-columns:1fr auto;gap:4px 7px;align-items:center}
 .card .flex:first-child{grid-column:1/-1}.card .line2{grid-row:2;grid-column:2;display:block;margin:0}
 .line2 .secondary,.bar{display:none}.card .note{grid-row:2;grid-column:1}
 .big{font-size:18px}.card .big:after{content:" B";font-weight:500;font-size:12px}
 .panel{padding:11px 12px}.split{gap:8px;margin:8px 0}.chart{grid-template-columns:42px 1fr;gap:6px 5px}
 .chart .mark{width:4px}.bytegrid{grid-template-columns:31px repeat(var(--cols),minmax(0,1fr));gap:2px}
 .bytegrid span{font-size:13px}.bytegrid .axis{font-size:11px}
 #bytesPanel button{min-height:32px}#longInfo{display:block;margin-left:14px}
 table{font-size:11px}th,td{padding:4px 1px}.hideSmall{display:none}
}
@media(max-width:390px){
 .controls label{gap:5px;font-size:13px}h1{font-size:18px}.brand{gap:6px}
 #facts b{font-size:15px}.card .note{font-size:11px}.card strong{font-size:12px}
 #point{font-size:12px}#axis{font-size:10px}
}
</style></head>
<body>
<header><div class="wrap flex">
 <div class="brand">
  <svg viewBox="0 0 32 32" aria-hidden="true"><path d="M5 20V11H12V21H19V11H26" stroke="white" stroke-width="2" fill="none"/></svg>
  <h1>UART DMA Replay</h1><small>v1.0</small>
  <span class="meta">STM32F407　/　FreeRTOS　/　双 DMA</span>
 </div>
 <div class="row controls">
  <label>波特率 <select id="baud"></select></label>
  <label>实测轮次 <select id="rep"></select></label>
 </div>
</div></header>
<main>
 <div class="flex filters">
  <div class="row"><h2>高优先级任务负载</h2><div id="delays"></div><small>单位为一个 8N1 字节的传输时间</small></div>
  <small id="count"></small>
 </div>
 <div id="cards" aria-label="选择接收策略"></div>
 <div class="split">
  <section class="panel dark">
   <div class="flex">
    <h2 id="scope">中断与任务时序</h2>
    <div class="toolbar"><small id="step"></small><button id="prev">上一条</button><button id="next">下一条</button></div>
   </div>
   <div class="chart">
    <div class="names"><span>中断</span><span>读取</span></div>
    <div id="plot" title="点击查看最近的中断或读取">
     <div id="irq" class="track"></div><div id="task" class="track"></div><div id="needle"></div>
    </div>
    <span>毫秒</span><div id="axis"></div>
   </div>
   <div id="point" aria-live="polite"></div>
   <small id="legend"><span class="mint">● 中断</span>　<span class="orange">● 拒绝入队</span>　<span class="blue">● 任务读取</span>　时间从首次中断起算，点选查看详情。</small>
  </section>
  <section class="panel inspect">
   <div class="flex"><h2 id="diagnosis">接收诊断</h2><span id="status" class="badge"></span></div>
   <div id="facts"></div>
   <p id="signal"></p><p id="meaning"></p>
  </section>
 </div>
 <section id="bytesPanel" class="panel">
  <div class="flex"><h2>逐字节对照　<small id="offset"></small></h2>
   <div class="toolbar"><button id="back">← 前一段</button><button id="jump">定位首差</button><button id="forward">后一段 →</button></div></div>
  <div id="bytes" class="bytegrid"></div>
 </section>
 <details id="continuous" class="panel">
  <summary><strong>分段长测 · 512 B FIFO</strong><span id="longInfo"></span></summary>
  <table><thead><tr><th>标称 Bd</th><th>段数</th><th>发送 B</th><th class="hideSmall">交付 B</th><th>异常段</th><th class="hideSmall">峰值 B</th><th>段内合计 s</th></tr></thead><tbody id="longBody"></tbody></table>
  <small id="longText"></small>
 </details>
 <footer>KW407A · STM32F407 · FreeRTOS · USART1 单线自收 · 128 B DMA 接收环。首个半满中断后施加目标负载。时间取自板上记录，波特率为标称值。偏移从 0 起算，字节为十六进制。</footer>
</main>
<script>
"use strict";
const [rows,soak]=__MEASURED__;
const $=s=>document.getElementById(s);
const distinct=a=>[...new Set(a)].sort((x,y)=>x-y);
const fmt=n=>n.toLocaleString("en-US");
const modes=["notify","fifo128","fifo512","fifo1024"],names={notify:"任务读 NDTR",fifo128:"128 B FIFO",fifo512:"512 B FIFO",fifo1024:"1024 B FIFO"};
const pass=r=>r.tx===r.rx&&r.first_diff<0&&!r.dropped;
const badge=r=>pass(r)?["good","逐字节一致"]:r.dropped?["warn","丢弃已计数"]:r.rx<r.tx?["loss","静默漏交"]:["loss","内容异常"];
function make(type,cls,text){
 const item=document.createElement(type);item.className=cls;
 if(text!==undefined)item.textContent=text;return item;
}
const span=(cls,text)=>make("span",cls,text);
function choices(id,values,chosen){
 $(id).replaceChildren(...values.map(x=>new Option(x,x)));
 if(values.includes(chosen))$(id).value=chosen;
}
let delay=224,mode="fifo128",group=[],current=null,points=[],position=0,t0=0,end=0,start=0;
function rate(){
 const reps=distinct(rows.filter(r=>r.baud===+$("baud").value).map(r=>r.repeat));
 choices("rep",reps,+$("rep").value);rotate();
}
function rotate(){
 group=rows.filter(r=>r.baud===+$("baud").value&&r.repeat===+$("rep").value);
 const list=distinct(group.map(r=>r.delay));
 if(!list.includes(delay))delay=list[0];
 $("delays").replaceChildren(...list.map(d=>{
   const b=make("button","",d);b.onclick=()=>{delay=d;load()};return b;
 }));
 load();
}
function load(){
 for(const b of $("delays").children)b.setAttribute("aria-pressed",String(+b.textContent===delay));
 const options=group.filter(r=>r.delay===delay).sort((a,b)=>modes.indexOf(a.mode)-modes.indexOf(b.mode));
 $("cards").replaceChildren(...options.map(r=>{
  const button=make("button","card"),[cls,desc]=badge(r);
  const title=make("span","flex");
  title.append(make("strong","",r.mode==="notify"?"仅通知 · 任务读 NDTR":"中断入队 · "+names[r.mode]),span("badge "+cls,desc));
  const line=span("flex line2"),total=span("");
  total.append(span("big",fmt(r.rx)),make("small","secondary"," / "+fmt(r.tx)+" B"));
  line.append(total,make("small","secondary","交付 / 发送"));
  const bar=span("bar"),fill=span(""),missing=span(cls);
  fill.style.width=Math.min(100,100*r.rx/r.tx)+"%";missing.style.flex="1";bar.append(fill,missing);
  const note=r.mode==="notify"?("通知 "+r.irq_count+" 次　·　任务读取 "+r.reads.length+" 次"):"峰值 "+r.peak+" B　·　丢弃 "+r.dropped+" B";
  button.append(title,line,bar,span("note",note));
  button.dataset.mode=r.mode;
  button.onclick=()=>choose(r);
  return button;
 }));
 choose(options.find(r=>r.mode===mode)||options[0]);
}
function choose(r){
 current=r;mode=r.mode;
 for(const b of $("cards").children)b.setAttribute("aria-pressed",String(b.dataset.mode===mode));
 const [tone,label]=badge(r);
 $("diagnosis").textContent=names[mode]+" · 接收诊断";
 $("status").className="badge "+tone;$("status").textContent=label;
 $("facts").replaceChildren(...[["发送 / B",fmt(r.tx)],["交付 / B",fmt(r.rx)],["首次读取 / µs",r.first_wait_us.toFixed(1)]].map(([k,v])=>{
  const e=make("div","");e.append(make("small","",k),make("b","",v));return e;
 }));
 $("signal").textContent=r.summary;
 $("meaning").textContent=mode==="notify"?
  "中断只唤醒任务。若 DMA 写指针绕回原位，单靠剩余计数 NDTR 看不出经过了几圈。":
  "中断先把数据复制到 FIFO，任务稍后读取。若剩余空间装不下当前块，整块拒绝入队并累计丢弃量。";
 $("scope").textContent=names[mode]+" · 时序";
 $("offset").textContent=r.first_diff<0?"无差异":"首差偏移 "+r.first_diff;
 $("jump").disabled=r.first_diff<0;
 jump();scope(r);
}
function scope(r){
 points=[...r.events.map(e=>({...e,lane:"irq"})),...r.reads.map(e=>({...e,lane:"task"}))].sort((a,b)=>a.us-b.us);
 t0=points.length?points[0].us:0;
 end=points.length?Math.max(1,points[points.length-1].us-t0):1;
 $("irq").replaceChildren();$("task").replaceChildren();
 for(const e of points){
  const pin=span("mark"+(e.dropped?" reject":""));
  pin.style.left=(100*(e.us-t0)/end)+"%";
  if(e.lane==="task")pin.style.height=Math.min(23,5+18*e.got/Math.max(64,r.peak))+"px";
  else pin.style.height="20px";
  $(e.lane).append(pin);
 }
 $("axis").replaceChildren(...[0,.25,.5,.75,1].map(v=>span("",(v*end/1000).toFixed(2))));
 let i=points.findIndex(e=>e.dropped);
 if(i<0)i=points.findIndex(e=>e.lane==="task");
 point(Math.max(0,i));
}
function point(i){
 if(!points.length){
  $("point").textContent="无事件记录";$("prev").disabled=$("next").disabled=true;
  $("step").textContent="";$("needle").hidden=true;return;
 }
 position=Math.max(0,Math.min(points.length-1,i));const e=points[position];
 $("prev").disabled=position===0;$("next").disabled=position===points.length-1;
 $("needle").hidden=false;$("needle").style.left=(100*(e.us-t0)/end)+"%";
 $("step").textContent=(position+1)+" / "+points.length;
 const detail=e.lane==="task"?"任务读取　交付 "+e.got+" B":
  "中断　DMA 累计 "+e.at+" B"+(mode==="notify"?"　通知任务":
  "　入队 "+e.accepted+" B　拒绝 "+e.dropped+" B　积压 "+e.depth+" B");
 $("point").textContent=((e.us-t0)/1000).toFixed(3)+" ms　"+detail;
}
$("plot").onclick=ev=>{
 const box=$("plot").getBoundingClientRect();
 const time=t0+end*(ev.clientX-box.left)/box.width;
 const lane=ev.clientY-box.top>box.height/2?"task":"irq";
 let best=Infinity,hit=0;
 points.forEach((e,i)=>{
  const dist=Math.abs(e.us-time)+(e.lane===lane?0:end/30);
  if(dist<best){hit=i;best=dist}
 });point(hit);
};
$("prev").onclick=()=>point(position-1);$("next").onclick=()=>point(position+1);
const width=()=>innerWidth<390?6:innerWidth<520?8:innerWidth<780?12:innerWidth<1000?16:22;
function jump(){start=Math.max(0,current.first_diff-2);bytes()}
function bytes(){
 const length=Math.max(current.tx,current.rx),count=width(),grid=$("bytes");
 start=Math.max(0,Math.min(start,length-count));
 const cells=[];
 for(const [label,hex] of [["偏移",null],["发送",current.tx_hex],["交付",current.rx_hex]]){
  cells.push(span("axis",label));
  for(let i=start;i<start+count;i++){
   const pair=s=>s.slice(2*i,2*i+2).toUpperCase()||"–";
   const cls=i===current.first_diff?"first":hex===null?"axis":pair(current.tx_hex)===pair(current.rx_hex)?"":"diff";
   cells.push(span(cls,i>=length?"":hex===null?i:pair(hex)));
  }
 }
 grid.style.setProperty("--cols",count);grid.replaceChildren(...cells);
 $("back").disabled=start===0;$("forward").disabled=start+count>=length;
}
$("back").onclick=()=>{start-=width();bytes()};
$("forward").onclick=()=>{start+=width();bytes()};
$("jump").onclick=jump;
window.addEventListener("resize",bytes);
function longRuns(){
 $("continuous").hidden=!soak.length;
 const bad=s=>s.rx!==s.tx||s.dropped||s.errors;
 const sum=(a,key)=>a.reduce((n,s)=>n+s[key],0);
 $("longInfo").textContent=fmt(sum(soak,"tx"))+" B 发送　"+(soak.length-soak.filter(bad).length)+" / "+soak.length+" 段逐字节一致";
 for(const baud of distinct(soak.map(s=>s.baud))){
  const part=soak.filter(s=>s.baud===baud),line=make("tr","");
  const cells=[fmt(baud),part.length,fmt(sum(part,"tx")),fmt(sum(part,"rx")),part.filter(bad).length,
   Math.max(...part.map(s=>s.peak)),(sum(part,"duration_us")/1e6).toFixed(3)];
  line.append(...cells.map((v,i)=>make("td",i===3||i===5?"hideSmall":"",v)));
  $("longBody").append(line);
 }
 $("longText").textContent="长包按波特率汇总，包含所有轮次。段间有停顿，时长只累计各段内的测量时间。目标负载 "+distinct(soak.map(s=>s.delay)).join("、")+" 个字节时间。板端逐段校验，原始收发字节只保留每次运行的最后一段。";
}
$("baud").onchange=rate;$("rep").onchange=rotate;
const cases=new Set(rows.map(r=>[r.baud,r.mode,r.delay].join("/")));
$("count").textContent=cases.size+" 种短包工况　"+rows.length+" 次实测　·　点击卡片切换策略";
choices("baud",distinct(rows.map(r=>r.baud)),1000000);
longRuns();rate();
</script>
</body></html>
"""
