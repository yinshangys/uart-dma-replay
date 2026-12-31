"""Self-contained, deterministic UDR3 frame explorer."""
import json
from bench.sizing_panel import panel


def render(rows):
    data = [{k: v for k, v in r.items() if k != "reads"} for r in rows]
    packed = json.dumps(data, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
    return PAGE.replace("@BUDGET@", panel()).replace("@ROWS@", packed.replace("<", "\\u003c"))


PAGE = r"""<!doctype html>
<html lang="zh-CN"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>UART DMA Replay · 断流与帧恢复</title>
<style>
:root{color-scheme:light;--ink:#152e44;--muted:#52687a;--edge:#d8e2ea;--green:#006e63}
*{box-sizing:border-box}
[hidden]{display:none!important}
body{margin:0;background:#f3f6f9;color:var(--ink);font:14px/1.55 "Segoe UI","Microsoft YaHei",sans-serif;font-variant-numeric:tabular-nums}
h1,h2,p{margin:0}
header{background:#142c42;color:white}
.wrap{width:min(1160px,94%);margin:auto}
.row,.brand,nav,.chooser,.legend,.stats,.line{display:flex;align-items:center;gap:14px}
.row{justify-content:space-between;flex-wrap:wrap}
.brand{font:600 18px "Segoe UI",sans-serif;gap:10px}
.brand span{font-size:12px;color:#aed1d4;font-weight:500}
nav{gap:2px}
button,select{font:inherit;cursor:pointer;color:inherit;border:1px solid #c0cfdb;border-radius:7px;background:white;padding:7px 11px}
nav button{padding:16px 20px;background:none;color:#c9d8e2;border:none;border-bottom:3px solid transparent;border-radius:0}
nav button[aria-pressed=true]{border-color:#62e2c1;color:white;font-weight:600}
button:focus-visible,select:focus-visible,summary:focus-visible{outline:3px solid #1880bd;outline-offset:2px}
.top{padding:21px 0 18px}
h1{font-size:25px;letter-spacing:.02em;line-height:1.4;margin-bottom:4px}
h2{font-size:16px;font-weight:650}
.sub,.legend,.note,footer,.stats{color:var(--muted);font-size:13px}
.stats{gap:0}
.stats div{padding:0 21px;border-left:1px solid #c9d6df}
.stats div:last-child{padding-right:0}
.stats b{display:block;color:var(--ink);font-size:24px;line-height:1.25;font-weight:600}
.box{border-radius:12px;background:white;border:1px solid var(--edge);padding:17px 20px;margin-bottom:14px;min-width:0}
#frames{padding-top:15px}
.chooser{flex-wrap:wrap;gap:10px}
.chooser label{font-size:13px;color:var(--muted)}
select{margin-left:8px;color:var(--ink);font-size:14px;font-weight:500;height:36px;max-width:100%}
#rate{min-width:140px}
#case{min-width:238px}
.step{display:flex;gap:5px}
.step button{width:35px;height:35px;display:grid;place-content:center;font-size:18px}
.step button:hover{background:#eef4f7}
#count{font-weight:600;color:var(--green);font-size:15px}
#bar{display:grid;grid-template-columns:repeat(26,1fr);gap:4px;padding:16px 0 11px}
.frame{border:0;border-bottom:4px solid var(--accent);border-radius:5px;padding:10px 0 7px;min-width:0;position:relative;font:600 14px/1.45 Consolas,monospace}
.ok{background:#e0f3ef;color:#00594f;--accent:#278c78}
.dma{background:#ffe5dd;color:#892e17;--accent:#cc5637}
.fifo{background:#ffefd1;color:#784600;--accent:#b5740b}
.delimiter,.sync{background:#e9e8f9;color:#544193;--accent:#7c70b5}
.crc{background:#fae3ed;color:#952c60;--accent:#b9467a}
.frame[aria-pressed=true]{outline:2px solid #122d44;outline-offset:1px}
.frame:hover{filter:brightness(.94)}
.frame.resume::after{content:"";position:absolute;top:-9px;left:calc(50% - 4px);border:5px solid transparent;border-top:6px solid var(--ink)}
.legend{flex-wrap:wrap;gap:6px 18px}
.legend span{display:flex;align-items:center;gap:6px}
.legend i{width:10px;height:10px;border-radius:2px;background:var(--accent)}
#inspect{margin-top:13px;border-top:1px solid var(--edge);padding-top:12px;line-height:1.65}
#inspect strong{font-size:15px;margin-right:10px}
#inspect span{color:var(--muted)}
.cols{display:grid;grid-template-columns:1fr 352px;gap:14px}
.plot{overflow-x:auto;margin-top:6px}
.plot svg{display:block;width:100%;min-width:0}
.plot text{fill:#4d6275;font-size:12px;font-family:"Segoe UI","Microsoft YaHei",sans-serif}
.line{gap:8px;align-items:baseline;flex-wrap:wrap;margin-top:9px}
.line b{color:var(--green);font-size:18px}
.jump{color:var(--green);background:#e7f5f1;border:1px solid transparent;font-size:13px;padding:4px 8px;font-weight:600}
.jump:hover{border-color:var(--green)}
#episodes p{margin-top:5px}
#episodes .part+.part{border-top:1px solid var(--edge);margin-top:12px;padding-top:1px}
#events{padding:12px 20px}
summary{cursor:pointer;font-weight:600}
.scroll{overflow-x:auto}
table{width:100%;text-align:right;border-collapse:collapse;white-space:nowrap;font-size:13px;margin:10px 0}
th,td{border-bottom:1px solid #e3eaf0;padding:6px 9px}
th{font-weight:600;color:var(--muted);background:#f4f8fa}
tr.loss{background:#fff1e7;color:#833c1b}
tr.mark{background:#e9f7f3;color:#00665d}
footer{padding:0 0 22px;line-height:1.75}
@media(max-width:1000px){.cols{grid-template-columns:1fr}.stats div{padding:0 12px}.top{gap:12px}.stats div:first-child{padding-left:0;border:none}}
@media(max-width:850px){#bar{grid-template-columns:repeat(13,1fr);row-gap:13px}.box{padding:15px}.stats{width:100%;justify-content:space-between}.stats div{border:none;padding:0}.stats b{font-size:21px}.cols{gap:0}}
@media(max-width:620px){.wrap{width:93%}header .row{justify-content:center;gap:2px}.brand{margin-top:12px;font-size:17px}nav button{padding:9px 17px}h1{font-size:22px}.top{padding:14px 0}.chooser label{width:100%;display:flex;align-items:center;white-space:nowrap}.chooser{width:100%}select,#case,#rate{flex:1;min-width:0}.step{display:none}.legend{font-size:12px;gap:4px 9px}#bar{gap:12px 3px}.frame{font-size:12px}.stats,.sub,.note{font-size:12px}.stats b{font-size:18px}.box{padding:13px 11px}.stats div{max-width:27%}.plot text{font-size:11px}#events{padding:12px}}
</style>
<header><div class="wrap row">
<div class="brand"><svg aria-hidden="true" width="37" height="26" viewBox="0 0 37 26"><path d="M0 18H7V5H16V18H23V5H31V18H37" fill="none" stroke="#64dfc0" stroke-width="3"/></svg>UART DMA Replay <span>v1.2</span></div>
<nav aria-label="功能"><button id="show-trace" aria-pressed="true">帧恢复回放</button><button id="show-size" aria-pressed="false">缓冲区试算</button></nav>
</div></header>
<main class="wrap">
<section id="trace">
<div class="top row"><div><h1>断流后，从哪一帧恢复？</h1><p class="sub">KW407A · STM32F407 · FreeRTOS · USART1 单线自收</p></div>
<div class="stats" id="stats"></div></div>
<div class="box" id="frames">
<div class="row">
<div class="chooser">
<label>标称速率<select id="rate"></select></label>
<label>实验场景<select id="case"></select></label>
<div class="step"><button aria-label="上一场景" id="prev">‹</button><button aria-label="下一场景" id="next">›</button></div>
</div>
<span id="count"></span></div>
<div id="bar" role="group" aria-label="按发送顺序选择帧"></div>
<div class="row"><div class="legend" id="legend"></div><span class="note" id="wire"></span></div>
<div id="inspect" aria-live="polite"></div></div>
<div class="cols"><div class="box">
<div class="row"><h2>中断与应用交付</h2><span class="note">DWT 计时 · ms</span></div>
<div class="plot" id="plot"></div><p id="explain" class="note"></p></div>
<div class="box"><div class="row"><h2>恢复记录</h2><span class="note" id="islands"></span></div><div id="episodes"></div></div>
</div>
<details id="events" class="box"><summary id="event-toggle"></summary><div id="irq" class="scroll"></div>
<p class="note">字节偏移从 0 开始，右端点不含在内。标记随断流后首个入队字节传递。DMA 放弃量按发送区间复算，包含主动丢弃的不可信数据。</p></details>
<footer>每轮 26 帧，每帧 41 B，含 COBS 编码、CRC-16 与分隔符。延迟与停顿数值以一个 8N1 字节的传输时间为单位。<br>
恢复耗时从首次拒收采样计至缺口后的第一帧交付。纯协议错误只记录恢复序号。所有结果来自板内自收，收发共用时钟。</footer>
</section>
<div id="size" hidden><div class="top"><h1>缓冲区容量试算</h1><p class="sub">选取任务延迟实验作对照，调整中断响应、复制耗时和安全余量。</p></div>@BUDGET@</div>
</main>
<script>
(()=>{
const rows=@ROWS@, $=id=>document.getElementById(id), rates=[...new Set(rows.map(r=>r.baud))];
const fmt=n=>n.toLocaleString('en-US'), ms=n=>(n/1000).toFixed(3);
const labels={ok:'有效交付',dma:'DMA 放弃',fifo:'FIFO 拒收',crc:'CRC 错误',delimiter:'分隔符损坏',sync:'重新同步'};
const reasons={dma:'该帧与无法确认圈数的 DMA 区间相交。',fifo:'队列剩余空间不足，含该帧的数据块被拒收。',crc:'载荷校验失败，接收端跳过该帧。',delimiter:'分隔符被改写，连在一起的两帧均被舍弃。',sync:'等待断流后的第一个分隔符。'};
const sum=k=>rows.reduce((s,r)=>s+r[k],0), clean=rows.filter(r=>!r.omitted).length, fault=rows.length-clean;
const recovered=rows.filter(r=>r.omitted&&r.gaps.length&&r.gaps.every(g=>r.frames[g.resume].state==='ok')).length;
$('stats').innerHTML=[[rows.length,'实板轮次'],[clean,'完整交付'],[recovered+' / '+fault,'异常后恢复'],[fmt(sum('packets')),'核对通过的帧']].map(([a,b])=>'<div><b>'+a+'</b>'+b+'</div>').join('');
for(const b of rates)$('rate').add(new Option(fmt(b)+' Bd',b));
for(const r of rows.filter(r=>r.baud===rates[0]))$('case').add(new Option(String(r.trial).padStart(2,'0')+' · '+r.case,r.trial));
$('rate').value=rates.at(-1);$('case').value=5;
let r,selected;
function select(n){
 selected=n;
 const f=r.frames[n],g=r.gaps.find(x=>x.resume===n),loss=r.gaps.find(x=>n>=x.first&&n<=x.last);
 for(const b of $('bar').children)b.setAttribute('aria-pressed',Number(b.value)===n);
 const intro=g?'恢复首帧':labels[f.state],source='发送偏移 '+f.start+'–'+(f.end-1)+' B';
 let info=f.us!==null?'交付于 '+ms(f.us)+' ms，33 B 载荷逐字节一致。':reasons[f.state]+' 从 #'+loss.resume+' 恢复。';
 $('inspect').innerHTML='<strong>#'+n+' · '+intro+'</strong><span>'+source+'　'+info+'</span>';
 plot();
}
function plot(){
 const narrow=window.innerWidth<620, width=narrow?360:708, start=narrow?56:78, end=width-(narrow?17:26), ticks=narrow?3:5;
 const x=us=>start+us/r.elapsed_us*(end-start), text=(x,y,s,a='start')=>'<text x="'+x+'" y="'+y+'" text-anchor="'+a+'">'+s+'</text>';
 let svg='<svg viewBox="0 0 '+width+' 142" role="img" aria-label="中断采样、队列深度与有效帧交付时刻">';
 for(let i=0;i<=ticks;i++){
  const u=i*r.elapsed_us/ticks,p=x(u);
  svg+='<path d="M'+p+' 8V116" stroke="#dbe4eb"/>'+text(p,134,(u/1000).toFixed(2),'middle');
 }
 for(const g of r.gaps)if(g.alarm_us!==null){
  svg+='<rect x="'+x(g.alarm_us)+'" y="7" width="'+(x(g.resume_us)-x(g.alarm_us))+'" height="109" fill="#fff0db" opacity=".82"/>';
 }
 for(const [y,label] of [[23,'中断采样'],[69,'队列深度'],[101,'帧交付']]){
  svg+=text(4,y+4,label)+'<path d="M'+start+' '+y+'H'+end+'" stroke="#c9d7e1"/>';
 }
 for(const e of r.events){
  const p=x(e.us),c=e.action==='accept'?'#59768c':e.action==='dma'?'#ca4930':'#b5740b';
  const h=e.depth/r.capacity*29;
  svg+='<g><title>IRQ '+e.irq+' · '+e.flags+' · '+ms(e.us)+' ms · '+e.depth+' B</title><rect x="'+(p-2.5)+'" y="14" width="5" height="18" rx="2" fill="'+c+'"/><rect x="'+(p-4)+'" y="'+(69-h)+'" width="8" height="'+h+'" fill="#6d94ab" rx="1"/></g>';
 }
 for(const f of r.frames)if(f.us!==null){
  const p=x(f.us),sel=f.seq===selected;
  svg+='<circle cx="'+p+'" cy="101" r="'+(sel?5:narrow?2.6:3.5)+'" fill="'+(sel?'#112f47':'#007564')+'"><title>#'+f.seq+' · '+ms(f.us)+' ms</title></circle>';
  if(sel)svg+=text(p,90,'#'+f.seq,'middle');
 }
 $('plot').innerHTML=svg+'</svg>';
}
function draw(){
 r=rows.find(o=>o.baud===+$('rate').value&&o.trial===+$('case').value);
 $('count').textContent='交付 '+r.packets+' / 26 帧　跳过 '+r.omitted+' 帧';
 $('wire').textContent='入队 '+fmt(r.rx)+' / '+fmt(r.tx)+' B　FIFO 峰值 '+r.peak+' / '+r.capacity+' 槽';
 const resumes=r.gaps.map(g=>g.resume);
 $('bar').replaceChildren(...r.frames.map(f=>{
  const b=document.createElement('button');b.value=f.seq;b.className='frame '+f.state+(resumes.includes(f.seq)?' resume':'');
  b.textContent=f.seq;b.title='#'+f.seq+' '+labels[f.state];b.setAttribute('aria-label',b.title);b.onclick=()=>select(f.seq);return b;
 }));
 $('legend').innerHTML=[...new Set(['ok',...r.frames.map(f=>f.state)])].map(k=>'<span><i class="'+k+'"></i>'+labels[k]+'</span>').join('')+(resumes.length?'<span>▼ 恢复首帧</span>':'');
 $('islands').textContent=r.gaps.length+' 段异常';
 $('episodes').replaceChildren();
 for(const g of r.gaps){
  const s=document.createElement('div');s.className='part';
  const span='#'+g.first+(g.first===g.last?'':'–'+g.last);
  const t=g.latency_us===null?'协议错误':ms(g.latency_us)+' ms';
  const note=g.alarm_us===null?'恢复帧交付于 '+ms(g.resume_us)+' ms。':'采样 '+ms(g.alarm_us)+' ms → 交付 '+ms(g.resume_us)+' ms。';
  s.innerHTML='<div class="line">跳过 '+span+' <button class="jump">恢复 #'+g.resume+'</button><b>'+t+'</b></div><p class="note">'+note+'</p>';
  s.querySelector('button').onclick=()=>select(g.resume);
  $('episodes').append(s);
 }
 if(!r.gaps.length)$('episodes').innerHTML='<div class="line"><b>26 帧全部收齐</b></div><p class="note">从 #0 到 #25 序号连续，所有载荷与发送端一致。</p>';
 const old=r.gaps.filter(g=>g.backlog).at(-1);
 let msg='队列柱高按本轮容量归一化。';
 if(old){
  const pre=old.first-1;
  msg='本段报警后仍交付了 '+old.backlog+' 帧积压数据。#'+pre+' 在 '+ms(r.frames[pre].us)+' ms 交付，缺口后的首帧是 #'+old.resume+'。';
 }else if(r.invalid)msg+=' 共拒绝 '+r.invalid+' 个无效编码块。';
 $('explain').textContent=(r.markers?'浅色带表示从拒收采样到恢复交付的时间。':'')+msg;
 $('event-toggle').textContent='中断明细 · '+r.events.length+' 次采样　 DMA 放弃 '+r.dma_bytes+' B　 FIFO 拒收 '+r.fifo_bytes+' B';
 $('irq').innerHTML='<table><thead><tr>'+['IRQ','进入 ms','采样 ms','标志','NDTR','发送区间','入队 B','深度','处理'].map(s=>'<th>'+s+'</th>').join('')+'</tr></thead><tbody>'+r.events.map(e=>'<tr class="'+(e.marker?'mark':e.action!=='accept'?'loss':'')+'">'+[e.irq,ms(e.enter_us),ms(e.us),e.flags,e.ndtr,'['+e.start+', '+e.end+')',e.accepted,e.depth,e.marker?'携带断流标记':e.action==='accept'?'入队':labels[e.action]].map(s=>'<td>'+s+'</td>').join('')+'</tr>').join('')+'</tbody></table>';
 select(resumes.at(-1)??0);
}
window.addEventListener('resize',plot);
$('case').onchange=draw;$('rate').onchange=draw;
for(const [id,step] of [['prev',-1],['next',1]])$(id).onclick=()=>{const c=$('case');c.selectedIndex=(c.selectedIndex+step+c.length)%c.length;draw()};
for(const id of ['trace','size'])$('show-'+id).onclick=()=>{
 for(const name of ['trace','size']){$(name).hidden=name!==id;$('show-'+name).setAttribute('aria-pressed',name===id)}
};
draw();
})();
</script>
</html>
"""
