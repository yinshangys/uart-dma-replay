"""One self-contained inspector. No fetches, telemetry, or external dependencies."""
import json


def render(rows):
    data = json.dumps(rows, ensure_ascii=True, allow_nan=False, sort_keys=True,
                      separators=(",", ":")).replace("<", r"\u003c")
    return PAGE.replace("__ROWS__", data)


PAGE = r"""<!doctype html>
<html lang="zh-CN"><head>
<meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'; script-src 'unsafe-inline'; base-uri 'none'">
<title>UART DMA Replay · 首次中断延迟</title>
<style>
*{box-sizing:border-box}body{margin:0;color:#162b41;background:#f3f6f8;font:14px/1.55 "Segoe UI","Microsoft YaHei",sans-serif;font-variant-numeric:tabular-nums}
:root{--muted:#53687b;--line:#d8e2ea;--teal:#00665d;--ink:#152d43;--mono:Consolas,monospace}
main,header>div{max-width:1170px;margin:auto;padding:0 22px}header{background:#142d43;color:white}
header>div,.line{display:flex;align-items:center;justify-content:space-between;gap:12px;flex-wrap:wrap}
header>div{min-height:49px}header b{letter-spacing:.3px;font-size:17px}header span{color:#c2d6e2;font-size:13px}
h1,h2,p,h3{margin:0}h1{font-size:25px;letter-spacing:-.6px;line-height:1.4}h2{font-size:16px}h3{font-size:18px}
p,small,.muted{color:var(--muted)}small{font-size:12px}.intro{padding:20px 0 15px}.intro p{margin-top:6px}
.card{background:white;border:1px solid var(--line);border-radius:11px;padding:17px 19px}
button,select{font:inherit;cursor:pointer;color:var(--ink);background:white;border:1px solid #cdd9e3;border-radius:6px;padding:5px 11px}
button:hover,select:hover{border-color:#164f6b}button[disabled]{opacity:.45;cursor:default}
button:focus-visible,select:focus-visible{outline:3px solid #236baf;outline-offset:2px}
#matrix{overflow:auto;padding:6px 0;margin:3px -5px 0}table{width:100%;border-collapse:separate;border-spacing:5px;min-width:924px}
th{font-weight:500;color:var(--muted);font-size:12px;white-space:nowrap;padding:0 0 2px}
th:first-child{text-align:left;background:white;position:sticky;left:0;min-width:79px;z-index:1}
tbody th:first-child{font-size:13px;color:var(--ink);font-weight:600}
td{text-align:center;padding:0}td button{font:600 13px/1.3 var(--mono);min-width:39px;min-height:35px;border-radius:5px;width:100%;padding:4px 2px;border:1px solid transparent}
td button[aria-pressed=true]{outline:2px solid #173247;outline-offset:1px}
.exact{background:#dbf2ed;color:#075c55}.split{background:#ffe6b4;color:#774304}.joined,.copy_difference,.fifo{background:#fbe2db;color:#9e3923}
.legend{display:flex;align-items:center;gap:7px 17px;flex-wrap:wrap;font-size:12px;color:#425b70}
.dot{display:inline-block;width:11px;height:11px;border-radius:3px;margin-right:6px;vertical-align:-1px;border:1px solid #0001}
#count b{font-weight:600;color:var(--ink)}.subtitle{font-size:13px;margin-top:3px}
.detail{display:grid;grid-template-columns:1.12fr 1fr;gap:14px;margin:14px 0 11px}.detail>section{min-width:0}
.diagram{display:flex;align-items:center;gap:20px;margin:8px 0}.ring{width:150px;flex:none}
#badge{padding:3px 9px;border-radius:5px;font-size:12px;font-weight:600}
dl{flex:auto;margin:0;min-width:0}dl div{display:flex;align-items:baseline;justify-content:space-between;gap:9px;padding:5px 0;border-bottom:1px solid #edf1f4}dt{font-size:13px;color:var(--muted)}dd{margin:0;font-family:var(--mono);font-weight:bold}
#explain{font-size:13px;color:#345066}#compare{margin-top:10px}#compare>div{display:grid;grid-template-columns:1.2fr 1fr 1fr;gap:6px;padding:4px 0;border-bottom:1px solid #ecf1f4;font-size:13px}
#compare span:nth-child(n+2){text-align:right;font-family:var(--mono)}#compare span:last-child{font-weight:bold;color:var(--ink)}
#compare span:first-child{color:var(--muted)}.nav{display:flex;gap:6px}.nav button{padding:3px 9px;font-size:13px}#tabs button{padding:6px 12px}#tabs button[aria-pressed=true]{background:#17384d;border-color:#17384d;color:white}
footer{font-size:12px;color:var(--muted);line-height:1.7;padding-bottom:18px}
@media(max-width:900px){.detail{grid-template-columns:1fr}main,header>div{padding:0 12px}.card{padding:13px}.intro{padding:14px 0}h1{font-size:21px}header span{display:none}.ring{width:132px}}
@media(max-width:470px){.diagram{flex-direction:column;gap:3px}dl{width:100%}.ring{width:140px}.legend{gap:5px 10px}.line{gap:8px}#compare>div{grid-template-columns:1.25fr 1fr 1fr}#compare span{font-size:12px}}
</style></head>
<body>
<header><div><b>UART DMA Replay</b><span>KW407A　/　STM32F407　/　FreeRTOS 11.2　/　UDR2</span></div></header>
<main>
<div class="intro"><div class="line"><h1>第一次中断晚到，什么时候会漏掉整圈数据？</h1><div id="tabs" class="nav" role="group" aria-label="实验批次"></div></div>
<p id="count"></p></div>
<section class="card">
<div class="line"><div><h2>首个中断采样时，DMA 已写入多少字节？</h2>
<p class="subtitle">横轴为半满后额外等待的字节时间，格内为累计写入量（B）。点击任意一格查看实测记录。</p></div>
<label>启动偏移　<select id="phase" aria-label="启动偏移"></select></label></div>
<div id="matrix"><table aria-label="首个中断采样的累计写入字节数"><thead id="head"></thead><tbody id="body"></tbody></table></div>
<div class="legend" id="legend"></div>
</section>
<div class="detail">
<section class="card"><div class="line"><h2 id="which"></h2><span id="badge"></span></div>
<div class="diagram">
<svg class="ring" role="img" aria-label="首次采样时 DMA 环的位置" viewBox="0 0 180 180">
<circle cx="90" cy="90" r="67" stroke="#e7eff2" fill="none" stroke-width="15"/>
<circle id="arc" cx="90" cy="90" r="67" pathLength="128" transform="rotate(-90 90 90)" stroke="#10796f" fill="none" stroke-width="15"/>
<circle id="again" cx="90" cy="90" r="67" pathLength="128" transform="rotate(-90 90 90)" stroke="#a23921" fill="none" stroke-width="15"/>
<path d="M90,13v21M90,146v21" stroke="#53687b" stroke-width="1.5"/>
<circle id="cursor" r="6" fill="#142d43" stroke="white" stroke-width="2"/>
<g text-anchor="middle" fill="#53687b" font-size="11"><text x="90" y="10">0 / 128</text><text x="90" y="179">64 · HT</text>
<text x="90" y="71">累计写入</text><text x="90" y="101" fill="#153049" font-size="26" font-weight="bold" id="bytes"></text>
<text x="90" y="120" id="position"></text></g>
</svg>
<dl id="fields"></dl></div><p id="explain" aria-live="polite"></p></section>
<section class="card"><div class="line"><h2>相邻档位对比</h2><div class="nav">
<button id="prev">上一档</button><button id="next">下一档</button></div></div>
<div id="compare"></div><p class="subtitle" id="difference"></p></section></div>
<footer>每包 1,027 B，8N1，USART1 PB6 单线自收。首次半满后仅暂缓接收 DMA 中断，发送和接收硬件继续运行。表中服务延迟从程序观察到 HT 算至 ISR 的首次采样时间戳，复制耗时包含取数前的检查。相位偏移按 1 ms 系统节拍设定。实验固件保留异常后的实际输出，用于离线诊断。各档间距不等，故障比例仅对应所测工况。</footer>
</main>
<script>
"use strict";
const all=__ROWS__, el=id=>document.getElementById(id), fmt=n=>n.toLocaleString("en-US"),
 labels={exact:"完整交付",split:"只读到 HT，计数已回绕",joined:"HT 与 TC 合并",copy_difference:"内容异常",fifo:"队列拒收"},
 flags=r=>r.flags===3?"HT + TC":"HT", uniq=a=>[...new Set(a)].sort((x,y)=>x-y),
 batches=[...new Set(all.map(r=>r.alarm!==null))];
let selected,rows,rates,shifts,holds;
function add(parent,tag,text,cls){const n=document.createElement(tag);n.textContent=text;if(cls)n.className=cls;parent.append(n);return n;}
function loadBatch(watch){
 rows=all.filter(r=>(r.alarm!==null)===watch);
 rates=uniq(rows.map(r=>r.baud));shifts=uniq(rows.map(r=>r.phase));holds=uniq(rows.map(r=>r.hold));
 for(const b of el("tabs").children)b.setAttribute("aria-pressed",String(b.dataset.watch===String(watch)));
 for(const id of ["phase","head","legend"])el(id).replaceChildren();
 selected=rows.find(r=>r.baud===1000000&&r.phase===0&&r.hold===63.25)||rows.find(r=>r.outcome==="split")||rows.find(r=>r.outcome!=="exact")||rows[0];
for(const phase of shifts){const opt=add(el("phase"),"option",["0 ms","⅓ ms","⅔ ms"][phase]);opt.value=phase;}
el("phase").value=selected.phase;
el("phase").disabled=shifts.length===1;
const ok=rows.filter(r=>r.outcome==="exact").length;
el("count").textContent=rows.length+" 次实测中，"+ok+" 次完整交付，"+rows.filter(r=>r.lost_cursor).length+" 次游标漏掉一圈。接收环 128 B，FIFO 512 B，队列共拒收 "+rows.reduce((s,r)=>s+r.dropped,0)+" B。";
if(watch){
 const n=rows.filter(r=>r.alarm).length,miss=rows.filter(r=>!r.alarm&&r.first_diff!==-1).length,fp=rows.filter(r=>r.alarm&&r.first_diff===-1).length;
 el("count").textContent=rows.length+" 次板上监测，"+n+" 次报警，漏报 "+miss+" 次，误报 "+fp+" 次。固件报警后继续记录，供主机独立比对原始字节。";
}
for(const [kind,label] of Object.entries(labels)){
 const n=rows.filter(r=>r.outcome===kind).length;if(!n)continue;
 const s=add(el("legend"),"span","");add(s,"i","","dot "+kind);s.append(label+" · "+n);
}
const tr=add(el("head"),"tr","");add(tr,"th","标称 Bd");
for(const hold of holds)add(tr,"th",String(hold));
matrix();show(selected);
}
const buttons=new Map();
function matrix(){
 el("body").replaceChildren();buttons.clear();
 for(const baud of rates){
  const tr=add(el("body"),"tr","");add(tr,"th",fmt(baud));
  for(const r of rows.filter(x=>x.baud===baud&&x.phase===selected.phase)){
   const b=add(add(tr,"td",""),"button",r.first_at,r.outcome);
   b.title=fmt(baud)+" Bd，等待 "+r.hold+"，"+labels[r.outcome]+"，写入 "+r.first_at+" B";
   b.setAttribute("aria-label",b.title);buttons.set(r,b);b.onclick=()=>show(r);
  }
 }
}
function show(r){
 selected=r;for(const [item,b] of buttons)b.setAttribute("aria-pressed",String(r===item));
 const b=buttons.get(r),box=el("matrix"),delta=b.getBoundingClientRect().left-box.getBoundingClientRect().left;
 if(delta<85||delta+b.offsetWidth>box.clientWidth-2)box.scrollLeft+=delta-box.clientWidth*.62;
 const pos=r.first_at%128, lost=r.lost_cursor;
 el("which").textContent=fmt(r.baud)+" Bd · 等待 "+r.hold+" 字节时间";
 el("badge").className=r.outcome;el("badge").textContent=labels[r.outcome];
 el("arc").setAttribute("stroke",lost?"#d18533":"#10796f");
 el("arc").setAttribute("stroke-dasharray",Math.min(128,r.first_at)+" 128");
 el("again").setAttribute("stroke-dasharray",Math.max(0,r.first_at-128)+" 128");
 el("cursor").setAttribute("cx",90+67*Math.sin(pos*Math.PI/64));el("cursor").setAttribute("cy",90-67*Math.cos(pos*Math.PI/64));
 el("bytes").textContent=r.first_at+" B";el("position").textContent="写指针 "+pos;
 el("fields").replaceChildren();
 for(const [name,val] of [["中断标志",flags(r)],["剩余计数 NDTR",r.ndtr],["首次入队",r.first_bytes+" B"],["FIFO 峰值",r.peak+" B"],["最终交付",fmt(r.rx)+" / 1,027 B"]]){
  const d=add(el("fields"),"div","");add(d,"dt",name);add(d,"dd",val);
 }
 el("explain").textContent=({exact:"首采样时尚未绕圈。后续取数也及时完成，交付流与已知发送流逐字节一致。",split:"ISR 先读到半满标志，随后读到已重装的 NDTR。只看标志会漏判。按写指针差取数时，整圈 128 B 已无法与零进度区分。",joined:"半满和全满标志同时挂起。此时写指针只保留圈内位置，单靠位置差少交付了开头的 128 B。",fifo:"本次还出现队列拒收，请核对事件表。",copy_difference:"交付内容偏离了根据采样位置重建的字节流，请检查原始记录。"})[r.outcome];
 if(r.alarm!==null){
  el("explain").textContent=(r.alarm?"板上第 "+r.first_alarm+" 次 DMA 中断报警。":"板上未报警。")+el("explain").textContent;
 }
 const group=rows.filter(x=>x.baud===r.baud&&x.phase===r.phase),i=group.indexOf(r);
 const a=group[i===0?1:i-1],c=el("compare");c.replaceChildren();
 for(const [title,fn] of [["等待档位",x=>x.hold],["服务延迟",x=>x.service_us.toFixed(2)+" µs"],["实际写入",x=>x.first_at+" B"],["中断标志",flags],["NDTR",x=>x.ndtr],["首次复制耗时",x=>x.copy_us.toFixed(2)+" µs"],["最终交付",x=>fmt(x.rx)+" B"]]){
  const d=add(c,"div","");add(d,"span",title);add(d,"span",fn(a));add(d,"span",fn(r));
 }
 el("prev").disabled=!i;el("next").disabled=i===group.length-1;
 el("prev").onclick=()=>show(group[i-1]);el("next").onclick=()=>show(group[i+1]);
 el("difference").textContent="左列为"+(i?"上一档":"下一档")+"，右列为当前档。"+(a.rx!==r.rx?"两档交付量相差 "+Math.abs(a.rx-r.rx)+" B。":"两档最终交付量相同。");
}
el("phase").onchange=()=>{selected=rows.find(r=>r.baud===selected.baud&&r.hold===selected.hold&&r.phase===+el("phase").value);matrix();show(selected);};
for(const batch of batches){
 const b=add(el("tabs"),"button",batch?"板上监测":"延迟扫描");
 b.dataset.watch=batch;b.onclick=()=>loadBatch(batch);
}
loadBatch(batches[0]);
</script>
</body></html>
"""
