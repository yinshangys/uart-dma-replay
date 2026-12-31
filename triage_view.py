"""Portable, local-only report. All untrusted text is inserted as text nodes."""
import json


def render(report):
    raw = json.dumps(report, ensure_ascii=True, allow_nan=False, separators=(",", ":"))
    return HTML.replace("/*DATA*/", raw.replace("<", r"\u003c"))


HTML = """<!doctype html>
<html lang="zh-CN"><head>
<meta charset="utf-8">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; base-uri 'none'; form-action 'none'; connect-src 'none'">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>接收故障回放 · UART DMA Replay</title>
<style>
:root{--fg:#183247;--sub:#4c6576;--quiet:#647786;--edge:#d7e2e6;--green:#00786c;--red:#bd402f;--amber:#985309;--ink:#123044}
*{box-sizing:border-box}body{margin:0;background:#f5f7f8;color:var(--fg);font:15px/1.6 system-ui,"Microsoft YaHei",sans-serif;font-variant-numeric:tabular-nums}
header{background:var(--ink);color:white}header>div,main,footer{width:min(1130px,94%);margin:auto}
.flex,.pair{display:flex;align-items:center;gap:10px;flex-wrap:wrap}.pair{justify-content:space-between}
header>div{min-height:56px;padding:12px 0}header b{font:700 17px Consolas,monospace}
h1,h2,h3,p{margin:0}h1{font-size:clamp(22px,2.2vw,31px);letter-spacing:-.02em;line-height:1.35}
h2{font-size:17px}h3{font-size:15px}header small{color:#c0dbdf}.brand{gap:12px}
button,select{font:inherit;font-size:14px;color:var(--fg);background:white;border:1px solid #b7cbd3;padding:6px 11px;border-radius:6px;cursor:pointer;max-width:100%}
button:focus-visible,select:focus-visible,input:focus-visible{outline:3px solid #1465a6;outline-offset:3px}
button:hover:not(:disabled){border-color:var(--green);color:var(--green)}button:disabled{cursor:default;opacity:.5}
button.primary{background:var(--ink);color:white;border-color:var(--ink)}button.primary:hover:not(:disabled){background:#23516b;color:white}
.toolbar{margin:20px 0 15px}select{font-weight:600;min-width:0}main p,summary{overflow-wrap:anywhere}
small,.help,.sub,footer{font-size:13px;color:var(--sub)}.sub{margin-top:5px}footer{padding:14px 0 26px}
#state{font-size:13px;letter-spacing:.03em;font-weight:700;padding:4px 0;border-bottom:3px solid currentColor}
.fault{color:var(--red)}.check{color:var(--amber)}.match{color:var(--green)}.incomplete{color:var(--sub)}
.board{border:1px solid var(--edge);background:white;border-radius:10px;overflow:hidden}
.headline{padding:19px 22px;border-left:4px solid var(--green)}.headline.fault{border-color:var(--red)}
.headline.check,.headline.incomplete{border-color:var(--amber)}.headline p{margin-top:6px;color:var(--fg)}
#source{margin:6px 0 0}.metrics{display:grid;grid-template-columns:repeat(4,1fr);padding:15px 0}
.metrics div{padding-left:22px;border-left:1px solid var(--edge);min-width:0}.metrics div:first-child{border:0}
.metrics strong{display:block;font-size:21px;font-weight:650;line-height:1.4}
.graph{padding:16px 20px 12px}.plot{width:100%;display:block;height:192px;margin-top:4px}
svg text{font:12px Consolas,monospace;fill:var(--sub)}svg .point{cursor:pointer}svg .point:hover{opacity:.65}
.control{display:flex;align-items:center;gap:10px}input[type=range]{flex:1;width:100%;min-width:55px;accent-color:var(--green);cursor:pointer}
#where{font:14px Consolas,monospace}.selection{display:grid;grid-template-columns:1fr 1fr;gap:24px;padding:18px 20px;background:#f8fbfc;border-top:1px solid var(--edge)}
.selection>*,.lower>*{min-width:0}dl{display:flex;gap:5px 17px;flex-wrap:wrap;margin:8px 0}dt{color:var(--sub);font-size:12px}dd{font-weight:600;margin:0}
#signals p{margin-top:4px}#signals>div+div{border-top:1px solid var(--edge);padding-top:8px;margin-top:8px}
.lower{display:grid;grid-template-columns:1.18fr 1fr;gap:22px;padding-top:20px}
pre{margin:0;font:14px/1.7 Consolas,monospace;color:#123d50;white-space:pre-wrap;overflow-wrap:anywhere}mark{background:#ffddd2;color:#8f2218;font-weight:bold}
.chunk{margin:9px 0;border-left:3px solid #82b6b1;padding:3px 9px}
#plan p,#bytes p{margin-top:6px}#action{color:var(--green);font-weight:600}
details{margin:18px 0 0;padding:11px 14px;background:white;border:1px solid var(--edge);border-radius:7px}
summary{font-weight:600;cursor:pointer}ul{margin:6px 0;padding-left:20px}
li{padding:3px 0}.legend{margin-top:6px}.legend span{white-space:nowrap}
@media(max-width:740px){.selection,.lower{grid-template-columns:1fr;gap:15px}.metrics{grid-template-columns:1fr 1fr;gap:8px 0}.metrics div:nth-child(odd){border:0}.metrics div{padding-left:12px}.toolbar>div:first-child{width:100%;flex-wrap:nowrap}.toolbar select{flex:1}.graph,.selection,.headline{padding:12px}.control{gap:6px}.metrics strong{font-size:18px}button,select{padding:6px 8px}.flex,.pair{gap:7px}header small{display:none}.plot{height:178px}#where{font-size:12px}pre{font-size:13px}main{width:95%}}
</style></head>
<body><header><div class="pair"><div class="flex brand">
<svg width="36" height="21" viewBox="0 0 36 21" aria-hidden="true"><path stroke="#5ad1b4" stroke-width="3" fill="none" d="M0 16H7V4H16V16H24V4H36"/></svg>
<b>UART DMA Replay</b></div><small>本地分析　/　接收故障回放</small></div></header>
<main>
<div class="pair toolbar"><div class="flex">
<label for="records">记录</label><select id="records"></select><span id="total" class="help"></span></div>
<div class="flex"><span id="baud" class="help"></span><button id="save">导出本条 JSON</button></div></div>
<div class="board">
<div id="headline" class="headline">
<div class="pair"><h1 id="title"></h1><span id="state"></span></div>
<p id="summary"></p><p class="sub" id="source"></p></div>
</div>
<section class="metrics" id="metrics" aria-label="接收汇总"></section>
<section class="board">
<div class="graph">
<div class="pair"><h2>按事件回放</h2><div class="flex">
<button id="fault">首个故障</button><button id="diff">字节首差</button><button id="issue">下一处线索</button>
</div></div>
<div class="help legend">横轴为事件序号，间距不代表耗时。<span class="fault">● 已证故障</span>　<span class="check">● 待核对</span></div>
<svg class="plot" id="plot" role="img" aria-label="中断、任务、帧处理和队列深度"></svg>
<div class="control">
<button id="prev" aria-label="上一步">←</button><button id="play" class="primary">播放</button>
<input id="slider" type="range" min="1" step="1" aria-label="事件序号"><span id="where"></span>
<button id="next" aria-label="下一步">→</button></div></div>
<section class="selection" aria-live="polite">
<div><div class="pair"><h2 id="current"></h2><span id="time" class="help"></span></div>
<dl id="details"></dl><p id="note" class="sub"></p></div>
<div id="signals"></div></section>
</section>
<section class="lower"><div><h2>字节对照</h2><div id="bytes"></div></div>
<div><h2>缓冲区与服务延迟</h2><div id="plan"></div></div></section>
<details><summary>证据范围与计算方法</summary><ul id="limits"></ul></details>
</main>
<footer>离线生成，所有字节偏移从 0 起算。导出的 JSON 可能包含原始通信内容。</footer>
<noscript>请在浏览器中启用脚本，或直接查看 report.json。</noscript>
<script type="application/json" id="data">/*DATA*/</script>
<script>
'use strict';
const get=id=>document.getElementById(id), records=JSON.parse(get('data').textContent).records;
const names={HT:'半传输',TC:'传输完成',IDLE:'空闲',DMA:'DMA 中断',UART:'串口中断',TASK:'任务取数',MARK:'缺口标记',FRAME:'帧交付',ERROR:'解码拒包',START:'采集开始',END:'采集结束',GATE:'门控观测',OPEN:'重新使能',STOP:'停止接收'};
const state={fault:'发现故障',check:'需要核对',incomplete:'局部证据',match:'字节一致'};
const fmt=(n,d=3)=>n==null?'—':n.toLocaleString('en-US',{maximumFractionDigits:d});
function text(id,v){get(id).textContent=v}
function append(parent,tag,s,cls){
 const el=document.createElement(tag); el.textContent=s;if(cls)el.className=cls;parent.append(el);return el
}
function svg(tag,attrs,txt,parent=get('plot')){
 const el=document.createElementNS('http://www.w3.org/2000/svg',tag);
 for(const [k,v] of Object.entries(attrs))el.setAttribute(k,v);
 if(txt!==undefined)el.textContent=txt;parent.append(el);return el
}
let r,pos=0,timer=0,diff=-1,focus=[];
function stop(){clearInterval(timer);timer=0;text('play','播放')}
function load(){
 stop(); r=records[get('records').selectedIndex];const sz=r.sizing,f=r.first_fault,c=r.comparison;
 const frames=r.events.filter(e=>e.event==='FRAME').length;
 const delivery=r.rx===null&&(frames||r.events.some(e=>e.event==='ERROR'||e.flags.includes('TAIL')))?
  ['帧交付事件 / 次',fmt(frames)]:['交付记录 / B',fmt(r.rx===null?null:r.rx.length/2)];
 const rejected=r.events.reduce((s,e)=>s+(e.rejected||0),0);
 text('total',(get('records').selectedIndex+1)+' / '+records.length);
 text('baud',(sz.baud?fmt(sz.baud)+' Bd · '+sz.bits+' 位/B':'波特率未知')+' · DMA 环 '+fmt(sz.ring)+' B');
 get('headline').className='headline '+r.status;
 text('state',state[r.status]);get('state').className=r.status;
 text('title',f?'#'+f.index+'　'+f.title:c?'已核对 '+fmt(c.tx_len)+' B':frames?'已记录 '+fmt(frames)+' 帧交付':'仅有局部观测');
 text('summary',[f?f.reason:'',rejected?'累计拒收 '+rejected+' B。':'',c?c.summary:r.limits[0]].filter(Boolean).join(' '));
 text('source',r.source);
 get('metrics').replaceChildren();
 for(const [k,v] of [['发送基准 / B',fmt(r.tx===null?null:r.tx.length/2)],delivery,
 ['队列峰值 / 槽',fmt(sz.peak_queue)+(sz.fifo?' / '+fmt(sz.fifo):'')],['首次差异偏移',c?c.first_diff<0?'无':fmt(c.first_diff):'未比较']]){
  let el=append(get('metrics'),'div','');append(el,'small',k);append(el,'strong',v)
 }
 let items=r.findings;
 focus=[...new Set(items.map(x=>x.index-1))];
 diff=items.findIndex(a=>a.code==='DIFF'||a.code==='SHORT');
 if(diff>=0)diff=items[diff].index-1;
 get('fault').disabled=!f;get('diff').disabled=diff<0;get('issue').disabled=!focus.length;
 get('slider').max=r.events.length;get('slider').disabled=r.events.length===1;
 get('play').disabled=r.events.length===1;
 plan();select(f?f.index-1:focus[0]??0)
}
function select(i,playing=false){
 if(!playing)stop();pos=Math.max(0,Math.min(i,r.events.length-1));
 const e=r.events[pos],s=r.sizing;
 get('prev').disabled=!pos;get('next').disabled=pos===r.events.length-1;
 get('slider').value=pos+1;text('where',(pos+1)+' / '+r.events.length);
 text('current','#'+(pos+1)+'　'+names[e.event]);
 text('time',e.elapsed_us!=null?'距首条 '+fmt(e.elapsed_us,4)+' µs':e.elapsed_ticks!=null?'距首条 '+fmt(e.elapsed_ticks)+' ticks':'无时间戳');
 const dl=get('details');dl.replaceChildren();
 function pair(key,value){const d=append(dl,'div','');append(d,'dt',key);append(d,'dd',value)}
 if(e.flags.length)pair('标志',e.flags.join(' + '));
 if(e.uart_sr!=null)pair('UART SR','0x'+e.uart_sr.toString(16).toUpperCase());
 for(const [k,label] of Object.entries({tick:'计数器',pos:'回调位置',ndtr:'NDTR',at:'累计写入',read:'累计移出',pending:'未读',accepted:'本次入队',queue:'队列占用',rejected:'本次拒收',count:'本批字节',tx_offset:'基准偏移',seq:'帧号',latency_ticks:'服务周期数'})){
  if(e[k]!=null)pair(label,fmt(e[k]))
 }
 text('note',e.note||'');const sig=get('signals');sig.replaceChildren();
 if(!e.signals.length){
  append(sig,'h3','本次观测');append(sig,'p',e.length?'本批记录 '+e.length+' B，交付流起点为 '+e.offset+'。':'本条未记录直接异常。')
 }else for(const id of e.signals){
  const a=r.findings[id],d=append(sig,'div','');
  append(d,'b',a.title,a.level);append(d,'p',a.reason);append(d,'p',a.action,'sub')
 }
 plot();bytes()
}
function plot(){
 const box=get('plot'),w=box.clientWidth,h=box.clientHeight;
 if(!w)return;
 box.setAttribute('viewBox','0 0 '+w+' '+h);box.replaceChildren();
 const left=64,space=w-left-8,len=r.events.length,n=Math.min(len,Math.max(4,Math.floor(space/24)));
 const start=Math.min(len-n,Math.max(0,pos-Math.floor(n/2))),step=space/n;
 const X=i=>left+step*(i-start+.5),Y=i=>22+i*(h-55)/3;
 const lane=e=>e.event==='TASK'?1:['FRAME','MARK','ERROR'].includes(e.event)?2:0;
 const col=['#147a75','#2a69a1','#755496'];
 svg('rect',{x:X(pos)-step*.48,y:4,width:step*.96,height:h-10,rx:4,fill:'#e9f2f6'});
 ['中断／门控','任务','帧处理','队列槽数'].forEach((label,i)=>{
  svg('text',{x:0,y:Y(i)+4},label);
  svg('line',{x1:left,x2:w-4,y1:Y(i),y2:Y(i),stroke:'#dfe7ec'})
 });
 const peak=r.sizing.peak_queue;
 let path='';
 for(let i=start;i<start+n;i++){
  const e=r.events[i],x=X(i),y=Y(lane(e)),sev=e.signals.map(k=>r.findings[k].level);
  let fill=sev.includes('fault')?'#bd402f':sev.length?'#ae6513':col[lane(e)];
  if(e.queue!=null)path+=(path?' L':'M')+x+','+(Y(3)-24*e.queue/Math.max(1,peak));
  if(e.queue!=null)svg('circle',{cx:x,cy:Y(3)-24*e.queue/Math.max(1,peak),r:2.8,fill:'#37687e'});
  const point=svg('g',{class:'point'});point.onclick=()=>select(i);
  svg('rect',{x:x-step/2,y:0,width:step,height:h,fill:'transparent'},undefined,point);
  svg('title',{},'#'+(i+1)+' '+names[e.event]+' '+e.flags.join('+'),point);
  svg('circle',{cx:x,cy:y,r:pos===i?6.5:4.5,fill},undefined,point);
  if(i===pos||((i===start||i===start+n-1)&&Math.abs(pos-i)>1)){
   svg('text',{x,y:h-9,'text-anchor':'middle'},String(i+1),point)
  }
 }
 if(path)svg('path',{d:path,stroke:'#37687e','stroke-width':1.5,fill:'none','pointer-events':'none'});
 if(peak==null)svg('text',{x:left+6,y:Y(3)-8},'未记录')
}
function bytes(){
 const p=get('bytes'),e=r.events[pos],c=r.comparison; p.replaceChildren();
 const at=diff===pos?c.first_diff:e.offset??e.tx_offset??0;
 const left=Math.max(0,at-4),end=left+16;
 if(r.rx===null&&r.tx===null){append(p,'p','仅有事件记录，无法对照原始字节。');return}
 if(r.rx!==null&&e.length===0&&diff!==pos)append(p,'p','本条无交付片段，以下显示交付游标附近的记录。','help');
 if(r.rx===null)append(p,'p',e.tx_offset==null?'仅显示发送基准开头，不能定位实际交付字节。':'高亮本事件记录的发送基准偏移 '+at+'。未记录逐字节交付流。','help');
 for(const [name,data] of [['发送',r.tx],['交付',r.rx]]){
  if(data===null)continue;
  const d=append(p,'div','','chunk');append(d,'small',name+'　偏移 '+left+' 起');
  const pre=append(d,'pre','');
  for(let j=left;j<end;j++){
    const v=data.slice(j*2,j*2+2).toUpperCase()||'--';
    append(pre,(c&&c.first_diff===j)||(r.rx===null&&e.tx_offset===j)?'mark':'span',v);pre.append(j%8===((left+7)%8)?String.fromCharCode(10):' ')
  }
 }
 if(c)append(p,'p',c.evidence.join(' ')||c.summary,'help')
}
function plan(){
 const target=get('plan'),s=r.sizing;target.replaceChildren();
 const para=(v,cls)=>append(target,'p',v,cls);
 if(s.baud)para('半环预算 '+fmt(s.half_us)+' µs，一整圈 '+fmt(s.lap_us)+' µs。');
 if(s.protected){
  para('事件 #'+s.event+' 记录的最长服务时间为 '+fmt(s.latency_us)+' µs。最小偶数环长 '+fmt(s.min_ring)+' B，计入 10% 余量后为 '+fmt(s.protected)+' B。');
  para(s.suggested?'建议复测 '+fmt(s.suggested)+' B DMA 环。':'预算超出 16 位环长范围，请先缩短服务时间。','match')
 }else para('缺少波特率或边界至取完的延迟，暂不推算 DMA 环长。','help');
 if(s.fifo_trial_slots){
  para('只看已观测的单次拒收，要同时容纳该批数据至少需要 '+fmt(s.single_push_slots)+' 槽。建议对照 '+fmt(s.fifo_trial_slots)+' 槽再测。','match');
  para('连续阻塞还会产生新的积压，应在同等负载下验证峰值。','help')
 }
 const ul=get('limits');ul.replaceChildren();
 for(const msg of [...r.limits,'每秒输入字节数 R = 波特率 ÷ 每字节线路位数。以边界至最后一个相关字节离环的实测最大时间 T（秒）估算，环长需满足 N/2 > R × T。候选按 10% 余量后取偶数下界，优先保留足够的原环长，否则向上选 2 的幂并限制在 65,534 B。','队列折线只连接有深度采样的事件。单次拒收下界为当时队列占用加本次被拒的字节，候选向上取 2 的幂。长期消费速率不足时仍会积压。','首次已证故障按记录顺序排列。同一行的多个标志不能给出硬件先后次序。字节差异按交付记录定位，可能晚于物理故障。'])append(ul,'li',msg)
}
records.forEach((r,i)=>append(get('records'),'option',(i+1)+'　'+r.name));
get('records').onchange=load;get('prev').onclick=()=>select(pos-1);get('next').onclick=()=>select(pos+1);
get('fault').onclick=()=>select(r.first_fault.index-1);get('diff').onclick=()=>select(diff);
get('issue').onclick=()=>select(focus.find(i=>i>pos)??focus[0]);get('slider').oninput=e=>select(+e.target.value-1);
get('play').onclick=()=>{
 if(timer){stop();return}
 if(pos===r.events.length-1)select(0);text('play','暂停');
 timer=setInterval(()=>{select(pos+1,true);if(pos===r.events.length-1)stop()},650)
};
get('save').onclick=()=>{
 const b=new Blob([JSON.stringify(r,null,2)],{type:'application/json'});
 const href=URL.createObjectURL(b);const a=document.createElement('a');a.href=href;
 a.download='diagnosis-'+(get('records').selectedIndex+1)+'.json';a.click();
 setTimeout(()=>URL.revokeObjectURL(href),1500)
};
window.addEventListener('resize',plot);load();
</script>
</body></html>
"""
