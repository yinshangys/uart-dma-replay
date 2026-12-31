"""Standalone KW407A viewer. Only feed records that passed capture validation."""
import json


def render(rows, endurance):
    """Render one view for all measured delays, baud rates and repetitions."""
    rows = list(rows)
    if not rows:
        raise ValueError("no delay trials")
    records = json.dumps([rows, list(endurance)], ensure_ascii=True, allow_nan=False,
                         separators=(",", ":"), sort_keys=True).replace("<", r"\u003c")
    return _PAGE.replace("__CAPTURES__", records)


_PAGE = r"""<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; base-uri 'none'; form-action 'none'">
<title>UART DMA Replay · 中断延迟与接收边界</title>
<style>
*{box-sizing:border-box}
:root{--ink:#16273c;--muted:#52677d;--line:#dce3ea;--green:#006f68;--rust:#a33416;--code:"Cascadia Mono",Consolas,monospace}
body{margin:0;background:#f3f6f9;color:var(--ink);font:14px/1.55 "Segoe UI","Microsoft YaHei",sans-serif}
h1,h2,p{margin:0}h1{font-size:19px;letter-spacing:-.35px}h2{font-size:15px}
small,.muted,footer{font-size:12px;color:var(--muted)}
button,select{font:inherit;color:inherit;cursor:pointer;background:white;border:1px solid #cbd6df;border-radius:6px;padding:0 10px;min-height:33px}
button:disabled{cursor:default;opacity:.45}
button:hover:not(:disabled),select:hover{border-color:var(--green)}
:focus-visible{outline:3px solid #32a4ed;outline-offset:1px}
header{background:white;border-bottom:1px solid var(--line)}
.wrap,main{width:min(1300px,95%);margin:auto}
.flex,.brand,.filters,label,.legend{display:flex;align-items:center;gap:10px;flex-wrap:wrap}
.flex{justify-content:space-between}
.wrap{padding:12px 0}.brand small,.num,b{font-family:var(--code)}
svg{background:var(--green);border-radius:7px;width:31px;height:31px}
.intro{margin:12px 0}.intro strong{color:var(--green)}.intro b{font-size:15px}
.layout{display:grid;gap:12px;grid-template-columns:1.08fr 1fr}
section{min-width:0;background:white;border:1px solid var(--line);border-radius:11px;padding:15px 17px}
.good{color:var(--green)}.bad{color:var(--rust)}.legend{font-size:12px}
.legend span:before{content:"";display:inline-block;width:8px;height:8px;background:currentColor;border-radius:50%;margin-right:5px}
.matrix{margin-top:9px}
.line{display:grid;grid-template-columns:48px 1fr;align-items:center;gap:7px;padding:8px 0;border-top:1px solid var(--line)}
.line b{font-size:15px}.choices{display:flex;gap:4px;flex-wrap:wrap}
.choices button{font:600 14px var(--code);padding:0 4px;min-width:34px;flex:1;max-width:59px}
button.good{background:#e5f5f0;border-color:#d1ebe3}button.bad{background:#fff0e8;border-color:#ffdfcd}
button[aria-pressed=true]{box-shadow:inset 0 0 0 2px currentColor;border-color:transparent}
.compare{display:grid;grid-template-columns:repeat(3,1fr);gap:6px;margin-top:7px}
.compare button{font-size:13px;padding:6px 2px}.compare b{display:block;font-size:15px}
.divider{border-top:1px solid var(--line);margin-top:1px;padding-top:9px}
.dark{background:#112338;color:white;border-color:#112338;display:flex;flex-direction:column;justify-content:space-between;gap:11px}
.dark small{color:#bbccdf}.dark .bad{color:#ffb68e}.dark .good{color:#85eacb}
#result{font-size:19px;font-weight:650}
.stats{display:grid;grid-template-columns:repeat(4,1fr);gap:8px}
.stats b{display:block;font-size:19px}
.track{display:flex;gap:3px;margin:6px 0 4px}
.lap{display:flex;flex:1;position:relative;background:#304862;border-radius:4px;height:17px;overflow:hidden}
.lap:after{content:"";position:absolute;height:100%;left:50%;border-left:2px dashed #112338}
.fill{background:#68d7bd}.fill.full{background:#ffb489}
.ticks{display:flex;justify-content:space-between;color:#bcd3e5;font:12px var(--code)}
#reason{font-size:14px;line-height:1.65;background:#1c344b;border-left:3px solid #75d8c3;border-radius:3px;color:#e1edf7;padding:8px 12px}
.bytes{margin:12px 0 9px}.bytegrid{display:grid;gap:3px;margin-top:9px;grid-template-columns:42px repeat(var(--cols),minmax(0,1fr));align-items:center}
.bytegrid>*{text-align:center;font:14px/26px var(--code);border-radius:3px;background:#f1f5f9}
.bytegrid .axis{font:12px/24px var(--code);color:var(--muted);background:none}
.bytegrid .diff{color:var(--rust);background:#fff1e8}.bytegrid .first{color:#842400;background:#ffdcc5;font-weight:bold}
.nav{display:flex;gap:6px}.nav button{font-size:13px}
details{margin:9px 0;color:var(--muted);font-size:13px}
summary{cursor:pointer;color:var(--ink)}table{border-collapse:collapse;width:100%;text-align:right;margin:8px 0}
.calculator{display:flex;align-items:center;flex-wrap:wrap;gap:12px;margin-top:8px;padding:12px;background:white;border:1px solid var(--line);border-radius:8px}
.calculator label{display:flex;align-items:center;gap:6px}
.calculator input{width:88px;padding:6px 8px;color:var(--ink);border-radius:5px;border:1px solid #cbd6df;font:14px var(--code)}
.calculator output{font-size:14px;font-weight:600;color:var(--ink)}
th,td{padding:4px;border-bottom:1px solid var(--line)}td{font-family:var(--code)}
footer{padding-bottom:12px}
@media(max-width:960px){.layout{grid-template-columns:1fr}.choices button{max-width:80px}}
@media(max-width:570px){
 .wrap,main{width:94%}.wrap{gap:12px}.intro{gap:3px}.intro strong{font-size:13px}
 .brand{gap:8px}.filters{justify-content:space-between;width:100%;font-size:13px}.filters label{gap:5px}
 .layout{gap:9px}section{padding:12px}.line{grid-template-columns:39px 1fr;gap:4px}.line b{font-size:13px}
 .choices button{min-width:36px;max-width:48px;min-height:36px}.compare button{font-size:12px}
 .stats b{font-size:16px}.stats{gap:5px}.stats small{font-size:11px}
 .bytegrid{grid-template-columns:33px repeat(var(--cols),minmax(0,1fr));gap:2px}
 .nav{gap:4px}.nav button{padding:0 7px}.bytegrid>*{font-size:13px}table{font-size:11px}th,td{padding:3px 1px}
}
</style>
</head>
<body>
<header><div class="wrap flex">
 <div class="brand"><svg viewBox="0 0 32 32" aria-hidden="true"><path d="M5 20V11H12V21H19V11H26" stroke="white" stroke-width="2" fill="none"/></svg>
 <h1>UART DMA Replay</h1><small>v0.10</small></div>
 <div class="filters"><label>波特率 <select id="baud"></select></label><label>实测轮次 <select id="rep"></select></label></div>
</div></header>
<main>
 <div class="flex intro"><strong>KW407A 实测 · DMA 连续收发</strong><span id="total" class="muted"></span></div>
 <div class="layout">
 <section>
   <div class="flex"><h2>半满后延迟放行</h2><div class="legend"><span class="good">一致</span><span class="bad">有差异</span></div></div>
   <small>左侧为环长。点击数字查看实测延迟，1 B 代表一个 8N1 字节的传输时间。</small>
   <div class="matrix" id="matrix"></div>
   <div class="flex divider"><h2 id="compareTitle"></h2><div class="nav" id="common"></div></div>
   <div class="compare" id="compare"></div>
 </section>
 <section class="dark" aria-live="polite">
   <div class="flex"><h2 id="result"></h2><small id="active"></small></div>
   <div class="stats" id="numbers"></div>
   <div>
    <div class="flex"><small>放行目标 · 每段为一圈，虚线为半满</small><small id="target"></small></div>
    <div class="track" id="track"></div><div class="ticks" id="ticks"></div>
   </div>
   <p id="reason"></p>
   <small id="timing"></small>
 </section>
 </div>
 <section class="bytes">
  <div class="flex"><h2>发送与交付　<small id="offset"></small></h2>
   <div class="nav"><button id="prev">← 前一段</button><button id="jump">定位首差</button><button id="next">后一段 →</button></div>
  </div>
  <div id="bytes" class="bytegrid"></div>
 </section>
 <details id="sizing"><summary>估算缓冲区大小 · 按最坏响应时间计算</summary>
  <div class="calculator">
   <label>线速上限 <input id="wire" type="number" value="115200" min="1" max="10000000" step="1"> Bd</label>
   <label>最长耗时 <input id="latency" type="number" value="1000" min="0" max="10000000" step="1"> µs</label>
   <output id="advice" aria-live="polite"></output>
   <span>按 8N1、半满和全满各处理一次估算。耗时含中断响应与复制，必须小于半圈传输时间。结果未加工程余量。</span>
  </div>
 </details>
 <details id="long"><summary id="summary"></summary>
 <table><thead><tr><th>波特率</th><th>轮</th><th>环长</th><th>发送 B</th><th>交付 B</th><th>中断</th><th>首差</th></tr></thead><tbody id="runs"></tbody></table></details>
 <footer>USART1 · PB6 单线自收 · 8N1 · 16 MHz。仅对所测负载与首次中断延迟有效。波特率为标称值。偏移从 0 起算，字节为十六进制，缺失位置用短横线表示。</footer>
</main>
<script>
"use strict";
const [rows,endurance]=__CAPTURES__;
const $=id=>document.getElementById(id);
const distinct=arr=>[...new Set(arr)].sort((a,b)=>a-b);
const ok=r=>r.first_diff===-1&&r.tx===r.rx;
const color=r=>ok(r)?"good":"bad";
const summary=new Set(rows.map(r=>[r.baud,r.ring,r.delay].join("/")));
$("total").innerHTML="延迟测试　<b>"+summary.size+"</b> 种工况　<b>"+rows.length+"</b> 次实测";
function options(id,values,chosen){
  $(id).replaceChildren(...values.map(x=>new Option(x,x)));
  if(values.includes(chosen))$(id).value=chosen;
}
options("baud",distinct(rows.map(r=>r.baud)),115200);
let current=null,start=0;
function rate(){
  const baud=+$("baud").value;
  const brr=rows.find(r=>r.baud===baud).brr;
  $("wire").value=Math.max(baud,Math.ceil(16000000/brr));
  estimate();
  options("rep",distinct(rows.filter(r=>r.baud===baud).map(r=>r.repeat)),+$("rep").value);
  selectGroup();
}
function selectGroup(){
  const group=rows.filter(r=>r.baud===+$("baud").value&&r.repeat===+$("rep").value);
  const rings=distinct(group.map(r=>r.ring));
  const matrix=$("matrix"),compare=$("compare");
  matrix.replaceChildren();compare.replaceChildren();$("common").replaceChildren();
  const links=[];
  for(const n of rings){
    const line=document.createElement("div");
    line.className="line";
    line.innerHTML="<b>"+n+" B</b><div class='choices'></div>";
    matrix.append(line);
    for(const r of group.filter(r=>r.ring===n).sort((a,b)=>a.delay-b.delay)){
      const b=document.createElement("button");
      b.className=color(r);b.textContent=r.delay;
      b.title=n+" B 环，延迟 "+r.delay+" B，"+(ok(r)?"一致":"有差异");
      b.setAttribute("aria-label",b.title);b.onclick=()=>show(r);
      line.lastChild.append(b);links.push([b,r]);
    }
    compare.append(document.createElement("button"));
  }
  for(const d of [15,30]){
    if(!rings.every(n=>group.some(r=>r.delay===d&&r.ring===n)))continue;
    const b=document.createElement("button");
    b.textContent="比较 "+d+" B";
    b.onclick=()=>show(group.find(r=>r.delay===d&&r.ring===current.ring));
    $("common").append(b);
  }
  function show(r){
    current=r;
    for(const [b,row] of links)b.setAttribute("aria-pressed",String(row===r));
    $("compareTitle").textContent="同延迟对照 · "+r.delay+" B";
    rings.forEach((n,i)=>{
      const entry=group.find(x=>x.ring===n&&x.delay===r.delay),b=compare.children[i];
      b.disabled=!entry;b.className=entry?color(entry):"";
      b.setAttribute("aria-pressed",String(entry===r));
      b.onclick=entry?()=>show(entry):null;
      const diff=entry?entry.tx-entry.rx:0;
      b.innerHTML="<b>"+n+" B</b>"+(!entry?"未采集":ok(entry)?"逐字节一致":
        diff===0?"内容不同":(diff>0?"少 ":"多 ")+Math.abs(diff)+" B");
    });
    const lost=r.tx-r.rx,n=r.ring,h=n/2,at=h+r.delay,turns=Math.max(2,Math.ceil(at/n));
    $("result").className=color(r);
    $("result").textContent=ok(r)?"逐字节一致":lost===0?"交付内容不同":(lost>0?"少交付 ":"多交付 ")+Math.abs(lost)+" B";
    $("active").textContent=n+" B 环 · 延迟 "+r.delay+" B · "+r.irq_count+" 次中断";
    $("numbers").innerHTML=[["发送 / B",r.tx],["交付 / B",r.rx],["首次 NDTR",r.first_ndtr],["首次复制 / B",r.first_copied]]
      .map(([k,v])=>"<div><small>"+k+"</small><b>"+v+"</b></div>").join("");
    $("target").textContent=h+" + "+r.delay+" = "+at+" B";
    $("track").innerHTML=Array.from({length:turns},(_,i)=>{
      const width=Math.min(100,Math.max(0,100*(at/n-i)));
      return "<div class='lap'><div class='fill "+(width>=100?"full":"")+"' style='width:"+width+"%'></div></div>";
    }).join("");
    $("ticks").innerHTML=Array.from({length:turns+1},(_,i)=>"<span>"+i*n+"</span>").join("");
    const pos=(n-r.first_ndtr)%n;
    let reason="首次读到的写入位置为 "+pos+"，复制了 "+r.first_copied+" B。";
    if(pos===0&&at>=n&&r.first_copied===0)
      reason="写指针回到起点。仅用 NDTR 无法区分整圈写入和零写入，首次复制了 0 B。";
    else if(at>=n&&pos===at%n&&lost>=n)
      reason+="取模后只看得到剩余的 "+pos+" B，完整圈数已经丢失。";
    else if(ok(r)&&at<n)
      reason+="此时尚未写满一圈，后续交付与发送流一致。";
    else if(!ok(r))reason+="核对下方首差附近的原始字节。";
    $("reason").textContent=reason;
    $("timing").textContent="首次挂起 "+(["—","HT","TC","HT + TC"][r.first_flags]||"未知")+
      "　·　观察到 HT 至首次采样 "+r.first_cycles+" 周期（"+(r.first_cycles/16).toFixed(2)+" µs）"+
      "　·　分频推算 "+Math.round(16000000/r.brr).toLocaleString("en-US")+" Bd";
    $("offset").textContent=ok(r)?"无差异":"首差偏移 "+r.first_diff;
    $("jump").disabled=ok(r);jump();
  }
  show(group.find(r=>current&&current.ring===r.ring&&current.delay===r.delay)||
       group.find(r=>r.delay===15)||group[0]);
}
const columns=()=>innerWidth<470?7:innerWidth<830?10:18;
function jump(){start=Math.max(0,current.first_diff-2);draw();}
function draw(){
  const r=current,n=columns(),length=Math.max(r.tx,r.rx);
  start=Math.min(Math.max(0,length-n),Math.max(0,start));
  const cells=[];
  for(const [name,hex] of [["偏移",null],["发送",r.tx_hex],["交付",r.rx_hex]]){
    cells.push("<span class='axis'>"+name+"</span>");
    for(let i=start;i<start+n;i++){
      const p=i*2;
      const cls=i===r.first_diff?"first":!hex?"axis":r.tx_hex.slice(p,p+2)!==r.rx_hex.slice(p,p+2)?"diff":"";
      const value=i>=length?"":!hex?i:hex.slice(p,p+2).toUpperCase()||"–";
      cells.push("<span class='"+cls+"'>"+value+"</span>");
    }
  }
  $("bytes").style.setProperty("--cols",n);$("bytes").innerHTML=cells.join("");
  $("prev").disabled=start===0;$("next").disabled=start+n>=length;
}
$("prev").onclick=()=>{start-=columns();draw();};
$("next").onclick=()=>{start+=columns();draw();};
$("jump").onclick=jump;$("baud").onchange=rate;$("rep").onchange=selectGroup;
function estimate(){
 const a=$("wire").valueAsNumber,b=$("latency").valueAsNumber;
 $("advice").textContent=Number.isInteger(a)&&Number.isInteger(b)&&$("wire").validity.valid&&$("latency").validity.valid?
  "最小偶数环长 "+(2*(Math.floor(a*b/10000000)+1))+" B":"请输入范围内的整数";
}
$("wire").oninput=$("latency").oninput=estimate;
window.addEventListener("resize",draw);
$("long").hidden=!endurance.length;
$("summary").textContent="持续收发 · "+endurance.filter(ok).length+" / "+endurance.length+
  " 次逐字节一致，累计发送 "+endurance.reduce((s,r)=>s+r.tx,0).toLocaleString("en-US")+" B";
$("runs").innerHTML=endurance.map(r=>"<tr>"+[r.baud,r.repeat,r.ring,r.tx,r.rx,r.irq_count]
  .map(v=>"<td>"+v+"</td>").join("")+"<td class='"+color(r)+"'>"+(ok(r)?"无":r.first_diff)+"</td></tr>").join("");
rate();
</script>
</body></html>
"""
