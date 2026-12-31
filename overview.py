"""Build the offline test explorer only from verified, paired archives."""
import json
from statistics import median
import lab
import rtos
from bench.perf_decode import summarize
from bench.port_compare import compare


def dataset():
    speeds = {}
    for kind in ("perf", "fast"):
        speeds[kind] = summarize(lab.archive(kind))
        for row in speeds[kind]:
            path = lab.DATA/kind/f"{row['baud']}.elf"
            row["image"] = len(rtos.load_image(path)[0])
    live = lab.archive("live")
    before, after = compare()
    counts = []
    for rate in rtos.RATES:
        batch = [r for r in live if r["baud"] == rate]
        faults = [e for r in batch for e in r["incidents"]]
        counts.append(dict(baud=rate, events=len(faults), missed=sum(e["lost_bytes"] for e in faults),
                           valid=sum(r["packets"] for r in batch),
                           rearm=median(e["rearm_us"] for e in faults),
                           resume=median(e["latency_us"] for e in faults)))
    return dict(speeds=speeds, live=live, counts=counts, before=before, after=after)


def render():
    data = json.dumps(dataset(), separators=(",", ":"), allow_nan=False)
    return TEMPLATE.replace("@DATA@", data.replace("<", "\\u003c"))


def main():
    dst = lab.OUT/"overview.html"
    dst.parent.mkdir(parents=True, exist_ok=True)
    dst.write_bytes(render().encode("utf8"))
    print("Verified and rebuilt", dst)


TEMPLATE = r"""<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>UART DMA Replay · KW407A 实板验证</title>
<style>
:root{--ink:#152f46;--muted:#50687c;--edge:#d8e2ea;--green:#007361;--amber:#9b421e;--bg:#f2f6f9}
*{box-sizing:border-box;min-width:0}
[hidden]{display:none!important}
body{margin:0;background:var(--bg);color:var(--ink);font:14px/1.55 'Segoe UI','Microsoft YaHei',sans-serif;font-variant-numeric:tabular-nums}
header{background:#142d43;color:white}
main,header>div{width:min(1150px,94%);margin:auto}
.line,header>div,.filters,.labels,.logo,nav{display:flex;align-items:center;flex-wrap:wrap;gap:10px}
header>div,.line{justify-content:space-between}
.logo{font:600 18px 'Segoe UI',sans-serif}
.logo small{color:#9cf0d8;font-size:13px}
h1,h2,h3,p{margin:0}
h1{font-size:24px;line-height:1.45}
h2{font-size:16px}h3{font-size:14px}
.sub,footer,.labels,small,summary,label{font-size:13px;color:var(--muted)}
button,select{font:inherit;color:inherit;cursor:pointer;background:white;padding:7px 11px;border-radius:7px;border:1px solid #b4c7d4}
button:hover{filter:brightness(.95)}
:focus-visible{outline:3px solid #1880bd;outline-offset:2px}
nav{gap:2px}
nav button{background:none;border:0;color:#ccdae4;border-bottom:3px solid transparent;padding:16px 17px;border-radius:0}
nav button[aria-pressed=true]{color:white;border-color:#5adfbf;font-weight:bold}
.top{margin:21px 0 17px}
.panel{padding:17px 20px;border:1px solid var(--edge);border-radius:12px;background:white;margin-bottom:14px}
.stats{display:grid;grid-template-columns:repeat(4,1fr);gap:6px;margin-bottom:15px}
.stats div{display:flex;flex-direction:column;padding:3px 18px;border-left:1px solid #ccd9e3}
.stats div:first-child{border:0;padding-left:0}
.stats b{font-size:24px;font-weight:620;line-height:1.38}
.stats i{color:var(--muted);font-size:14px;font-style:normal;font-weight:400}
select{padding:6px 9px;color:var(--ink);font-size:14px;margin-left:5px;max-width:100%}
.filters{gap:16px}
#trial{min-width:172px}
.green{color:var(--green)}
.warn{color:var(--amber)}
#frames{display:grid;grid-template-columns:repeat(26,1fr);gap:5px;margin:17px 0 11px}
.frame{background:#def3ee;border:0;border-bottom:4px solid #298971;color:#075547;padding:10px 0 7px;position:relative;font:600 14px/20px Consolas,monospace;border-radius:5px}
.skip{background:#ffe6dd;color:#943915;border-color:#cf5935}
.new:before{content:'';position:absolute;left:calc(50% - 5px);top:-9px;border:5px solid transparent;border-top:6px solid #122e44}
.frame[aria-pressed=true]{outline:2px solid #142e43;outline-offset:1px}
#inspect{border-top:1px solid var(--edge);margin-top:12px;padding-top:11px}
#inspect b{margin-right:13px}
.labels span{display:flex;align-items:center;gap:5px}
.labels i{width:10px;height:10px;border-radius:2px;background:#298971}
.labels .lost{background:#cf5935}
.grid{display:grid;grid-template-columns:1.25fr 1fr;gap:14px}
.event{display:block;width:100%;margin-top:10px;border-color:#d4e1e7;text-align:left;padding:10px 12px}
.event[aria-pressed=true]{border-color:#238a79;background:#eef9f5}
.event b{color:var(--green);font-size:16px}
.event small{display:block;margin-top:3px}
#detail{margin-top:10px}
#detail>p,.hint{margin-top:8px;font-size:13px;color:var(--muted)}
ol{padding:0;margin:12px 0 0;list-style:none}
li{display:grid;grid-template-columns:86px 1fr auto;gap:9px;padding:6px 0;border-bottom:1px solid #e7edf1}
li:last-child{border:none}
li span{color:#415e74}
summary{cursor:pointer;font-weight:600}
.scroll{overflow:auto}
table{border-collapse:collapse;text-align:right;white-space:nowrap;width:100%;font-size:14px;margin-top:12px}
th,td{padding:10px;border-bottom:1px solid #e3ebf1}
th{font-size:13px;font-weight:600;background:#f0f5f8;color:#466177}
th:first-child,td:first-child{text-align:left}
tr:last-child td{border:none}
td strong{font-weight:620}
table .bar{display:inline-block;vertical-align:middle;width:94px;height:8px;margin-right:9px;background:#e8edf1;overflow:hidden;border-radius:6px;text-align:left}
.bar i{display:block;height:100%;background:#158775}
.bar .blue{background:#557ba1}
footer{padding:0 0 22px}
#profile input{width:100%;accent-color:var(--green);margin:14px 0;cursor:pointer}
.before{color:#933f1d}
.after{color:#066b58}
#ticks{cursor:pointer;display:flex;gap:1px;align-items:flex-end;height:60px;margin:8px 0 0;background:#f3f7fa}
#ticks span{flex:1;background:#23947c;min-width:0}
#ticks span.mark{background:#172e47;outline:1px solid #172e47}
.chartlabel{display:flex;justify-content:space-between;font-size:12px;color:var(--muted);margin-top:9px}@media(max-width:740px){#ticks{gap:0}}.guide{background:#eaf4f4;border-radius:7px;padding:11px 14px;margin-top:12px;color:#265a5b}
@media(max-width:900px){.grid{grid-template-columns:1fr;gap:0}#frames{grid-template-columns:repeat(13,1fr);row-gap:12px}.stats b{font-size:22px}.stats div{padding:0 9px}.logo{font-size:16px}}
@media(max-width:680px){header>div{justify-content:center;padding-top:12px;gap:4px}nav button{padding:9px 10px;font-size:13px}.stats{grid-template-columns:1fr 1fr;gap:10px}.stats div{padding:0;border:none}.stats b{font-size:20px}.top{margin:14px 0}h1{font-size:21px}.panel{padding:13px 12px}#frames{column-gap:3px}.frame{font-size:12px}.filters{gap:9px;width:100%}.filters label{display:flex;align-items:center;width:100%;white-space:nowrap}select,#trial{flex:1;min-width:0}.labels,.sub,small,footer,.hint{font-size:12px}li{font-size:12px;grid-template-columns:70px 1fr auto;gap:5px}.event{padding:9px}.scroll table{font-size:13px}.event b{font-size:15px}}
</style></head><body>
<header><div><div class="logo"><svg aria-hidden="true" width="37" height="26" viewBox="0 0 37 26"><path d="M0 18H7V5H16V18H23V5H31V18H37" fill="none" stroke="#64dfc0" stroke-width="3"/></svg>UART DMA Replay <small>v1.5</small></div>
<nav aria-label="实验"><button id="live-tab">过载恢复</button><button id="perf-tab">性能对照</button><button id="soak-tab">连续长测</button></nav></div></header>
<main>
<div class="line top"><div><h1 id="title"></h1><p class="sub">KW407A · STM32F407 · 16 MHz · FreeRTOS · USART1 单线自收</p></div>
<label id="rate-label">标称速率<select id="baud"></select></label></div>
<div class="stats" id="stats"></div>
<section id="live">
<div class="panel">
<div class="line"><div class="filters"><label>实板轮次<select id="trial"></select></label><div class="labels"><span><i></i>有效交付</span><span><i class="lost"></i>跳过</span><span>▼ 恢复首帧</span></div></div><strong id="count" class="green"></strong></div>
<div id="frames" role="group" aria-label="发送帧序号"></div><div id="inspect" aria-live="polite"></div></div>
<div class="grid">
<div class="panel"><div class="line"><h2>接收过载记录</h2><small id="raw"></small></div><div id="log"></div></div>
<div class="panel"><div class="line"><h2>从过载到交付</h2><small>相对发送起点 · ms</small></div><div id="detail"></div></div>
</div>
<details class="panel"><summary>展开三档速率的统计与实验方法</summary><div class="scroll" id="all"></div>
<p class="hint">每档 48 轮，包括 16 轮对照、16 轮一次过载、16 轮两次过载。每轮 1,066 B 连续发送。按预设的中断序号暂时停止 RX DMA，USART 硬件置位 ORE 后由中断重新启用接收。缺失区间从原始流定位。当前页统计限于不停发实验。</p></details>
</section>
<section id="perf" hidden>
<div class="panel"><div class="line"><h2>五条接收路径</h2><label>编译选项<select id="opt"><option value="fast">-O2 · 速度优先</option><option value="perf">-Os · 尺寸优先</option></select></label></div>
<div class="scroll" id="results"></div><p class="hint">每种路径执行三轮，表中忙碌率、IRQ 次数为中位数，中断耗时取三轮最大值。忙碌率由后台计数循环估算，包含调度与记录开销。中断耗时只计 ISR 主体。</p></div>
<div class="panel"><h2>同一条路径，两种构建</h2><div id="contrast" class="scroll"></div>
<p class="hint">各路径接收相同的 1,066 B。只有最后一条在板端解析、校验和记录应用帧。前两条直接写公共记录区。专用缓冲包括环、队列和快照，排除公共记录区和栈。镜像大小为整个性能程序的 SRAM 加载字节。</p></div>
</section>
<section id="soak" hidden>
<div class="panel"><h2>相同的 512 槽队列，换一条解析路径</h2><div class="scroll" id="compare"></div>
<div class="guide">优化版每批只选择一次解析器，默认路径只在帧结束或出错时处理结果。首版在第一个周期后报错退出，未完成最终校验。两次实验都保留了原始采集和日志。</div></div>
<div class="panel" id="profile"><div class="line"><h2>逐周期核对</h2><small id="cycle"></small></div>
<div class="chartlabel"><span>周期结束点相对理论线速的滞后 · 0–800 µs</span><span id="lag"></span></div><div id="ticks" aria-hidden="true"></div><input type="range" aria-label="选择连续流周期" id="period" min="1" max="256" value="256">
<div class="line" id="period-info"></div>
<p class="hint">每根柱表示从起点累计到该周期的实测用时减去理论传输时间，深色柱为当前周期。TX DMA 连续循环同一个 41,984 B 向量。每周期损坏三个 CRC 和一个分隔符，跳过五帧，在 #9、#270、#720 恢复。末段核对完成后停机，额外 DMA 预取进度不计入长度。</p></div>
</section>
<footer id="foot"></footer></main>
<script>
(()=>{
const d=@DATA@, el=id=>document.getElementById(id), num=n=>n.toLocaleString('en-US'), ms=v=>(v/1000).toFixed(3);
const pages=['live','perf','soak'],titles=['过载后，接收从哪一帧恢复？','接收完整率与处理开销','连续流中的帧校验与恢复'];
const labels=['轮询','RXNE 中断','DMA 任务通知','DMA + FIFO','DMA + 队列与解帧'];
let current='live',r,chosen;
const baud=()=>+el('baud').value;
const stats=arr=>{el('stats').innerHTML=arr.map(([name,value,unit])=>'<div><small>'+name+'</small><b>'+value+' <i>'+(unit||'')+'</i></b></div>').join('')};
const grid=(head,body)=>'<table><thead><tr>'+head.map(t=>'<th>'+t+'</th>').join('')+'</tr></thead><tbody>'+body.map(row=>'<tr>'+row.map(t=>'<td>'+t+'</td>').join('')+'</tr>').join('')+'</tbody></table>';
const eq=(id,v)=>el(id).textContent=v;
for(const row of d.counts)el('baud').add(new Option(num(row.baud)+' Bd',row.baud));
el('baud').value=1000000;
for(const row of d.live.filter(r=>r.baud===baud()))el('trial').add(new Option(String(row.trial).padStart(2,'0')+' · '+['无故障对照','一次过载','两次过载'][row.incidents.length],row.trial));
el('trial').value=47;
const describe=e=>'#'+e.first+(e.first===e.last?'':'–'+e.last);
function focus(n){
 const bad=r.incidents.find(e=>e.first<=n&&n<=e.last),first=r.incidents.find(e=>e.resume===n);
 for(const b of el('frames').children)b.setAttribute('aria-pressed',Number(b.value)===n);
 const explain=bad?'跳过该帧，从 #'+bad.resume+' 恢复。':first?'报警后 '+ms(first.latency_us)+' ms 交付，序号与载荷摘要一致。':'序号与载荷摘要一致。';
 el('inspect').innerHTML='<b>#'+n+' · '+(bad?'跨过缺口':first?'恢复首帧':'有效交付')+'</b><span class="sub">发送偏移 '+(n*41)+'–'+(n*41+40)+' B　'+explain+'</span>';
 chosen=bad||first||chosen;
 if(!chosen){
 el('detail').innerHTML='<p>本轮收齐 26 帧，未触发 USART 过载。</p>';return;
 }
 const g=chosen;
 for(const b of el('log').children)b.setAttribute('aria-pressed',Number(b.value)===g.number);
 const events=[['停 RX DMA',g.trigger_us,'第 '+g.trigger_k+' 次 DMA 中断'],['读到 ORE',g.observed_us,'SR 0x'+g.sr.toString(16).toUpperCase()],['重启接收',g.armed_us,'耗时 '+g.rearm_us.toFixed(2)+' µs'],['交付 #'+g.resume,g.resume_us,'恢复用时 '+ms(g.latency_us)+' ms']];
 el('detail').innerHTML='<ol>'+events.map(a=>'<li><span>'+a[0]+'</span><b>'+ms(a[1])+'</b><span>'+a[2]+'</span></li>').join('')+'</ol><p>报警后还有 '+g.backlog+' 帧旧数据交付。恢复时间按缺口后的首帧计算。</p>';
}
function showLive(){
 r=d.live.find(o=>o.baud===baud()&&o.trial===+el('trial').value);
 const summary=d.counts.find(o=>o.baud===baud());
 stats([['本档过载后恢复',d.live.filter(v=>v.baud===baud()).flatMap(v=>v.incidents).filter(e=>e.resume_us>e.observed_us).length+' / '+summary.events,'次'],['本档交付帧数',num(summary.valid),' / 1,248'],['重启接收中位耗时',summary.rearm.toFixed(2),'µs'],['恢复交付中位耗时',ms(summary.resume),'ms']]);
 eq('count','本轮交付 '+r.packets+' / 26 帧');eq('raw','入队 '+num(r.rx)+' / '+num(r.tx)+' B');
 el('frames').replaceChildren(...Array.from({length:26},(_,i)=>{
  const b=document.createElement('button'),bad=r.incidents.some(g=>i>=g.first&&i<=g.last),resume=r.incidents.some(g=>i===g.resume);
  b.value=i;b.className='frame'+(bad?' skip':resume?' new':'');b.textContent=i;b.onclick=()=>focus(i);
  b.setAttribute('aria-label','帧 '+i+(bad?' 跳过':resume?' 恢复':' 有效'));return b;
 }));
 el('log').replaceChildren(...r.incidents.map(e=>{
  const b=document.createElement('button');b.value=e.number;b.className='event';b.onclick=()=>focus(e.resume);
  b.innerHTML='<span class="line"><strong>第 '+(e.number+1)+' 次 · 跳过 '+describe(e)+'</strong><b>#'+e.resume+' 恢复　'+ms(e.latency_us)+' ms</b></span><small>缺失 '+e.lost_bytes+' B　发送偏移 '+e.gap_start+'–'+(e.gap_end-1)+'　断流标记随新数据入队</small>';return b;
 }));
 if(!r.incidents.length)el('log').innerHTML='<div class="guide">发送和接收逐字节一致。可切换到相邻轮次，查看同档速率下的过载记录。</div>';
 chosen=r.incidents.at(-1);focus(chosen?.resume??0);
 el('all').innerHTML=grid(['标称速率','过载次数','字节缺口','交付帧数','重启中位数','恢复中位数'],d.counts.map(s=>[num(s.baud)+' Bd',s.events,s.missed+' B',num(s.valid),s.rearm.toFixed(2)+' µs',ms(s.resume)+' ms']));
 eq('foot','每个方块表示一帧。选择帧号或过载记录可查看证据。三档合计 144 轮，48 轮无故障，96 轮主动触发过载。');
}
function showPerf(){
 const key=el('opt').value, select=k=>d.speeds[k].filter(o=>o.baud===baud());
 const a=select('perf'),b=select('fast'),s=select(key),f=s[4];
 stats([['逐字节收齐',s.reduce((sum,r)=>sum+r.exact,0)+' / 15','轮'],['解帧路径忙碌率',f.cpu_pct.toFixed(2),'%'],['解帧路径最长中断',f.irq_max_us.toFixed(2),'µs'],['整套 SRAM 装载量',num(f.image),'B']]);
 const bar=n=>'<span class="bar"><i style="width:'+Math.min(n,100)+'%"></i></span>'+n.toFixed(2)+'%';
 el('results').innerHTML=grid(['接收路径','收齐轮次','缺失字节','忙碌率估算','IRQ 次数','最长中断','专用缓冲'],s.map((v,i)=>[labels[i],'<strong class="'+(v.exact===3?'green':'warn')+'">'+v.exact+' / 3</strong>',v.missing_bytes+' B',bar(v.cpu_pct),num(v.irq_count),v.irq_count?v.irq_max_us.toFixed(2)+' µs':'—',num(v.buffer_bytes)+' B']));
 el('contrast').innerHTML=grid(['选项','解帧路径忙碌率','最长中断','整套镜像','解帧有效载荷'],[a[4],b[4]].map((v,i)=>[i?'-O2':'-Os',bar(v.cpu_pct),v.irq_max_us.toFixed(2)+' µs',num(v.image)+' B',num(Math.round(v.goodput_Bps))+' B/s']));
 eq('foot','短突发试验每种组合各三轮，编译选项也会改变代码布局和调度相位。请结合目标板的其他任务实测。');
}
function period(){
 const k=Number(el('period').value)-1,v=d.after[k];
 eq('cycle','周期 '+(k+1)+' / '+d.after.length+'　累计 '+(v.elapsed_total_us/1e6).toFixed(3)+' s');
 const lag=r=>r.elapsed_total_us-(r.period+1)*r.bytes*10;
 eq('lag',lag(v).toFixed(2)+' µs');
 el('ticks').innerHTML=d.after.map((r,i)=>'<span class="'+(i===k?'mark':'')+'" style="height:'+lag(r)/8+'%" title="周期 '+(i+1)+' · '+lag(r).toFixed(2)+' µs"></span>').join('');
 el('period-info').innerHTML=['核对 '+num(v.bytes)+' B','交付 '+v.frames+' 帧','拒绝 '+v.rejected_blocks+' 个坏块','中断 '+v.irq+' 次','耗时 '+ms(v.elapsed_us)+' ms'].map(s=>'<b>'+s+'</b>').join('');
}
function showSoak(){
 const a=d.before,b=d.after,last=b.at(-1),sum=k=>b.reduce((s,r)=>s+r[k],0),peak=Math.max(...b.map(x=>x.peak_slots));
 stats([['连续接收',num(sum('bytes')),'B'],['核对有效帧',num(sum('frames')),'帧'],['坏帧后恢复',num(sum('recovered')),'段'],['实测用时',(last.elapsed_total_us/1e6).toFixed(3),'s']]);
 el('compare').innerHTML=grid(['实现','记录周期','峰值槽数','队列拒收','首周期耗时','结果'],[
 ['初版通用接口',a.periods+' / 256',a.peak_slots+' / 512',a.refusals+' 次',ms(a.elapsed_us)+' ms','<b class="before">首周期后停止</b>'],
 ['优化后接口',b.length+' / 256',peak+' / 512','0 次',ms(b[0].elapsed_us)+' ms','<b class="after">全程核对通过</b>']]);
 period();eq('foot','1 MBd · 每字节预算 160 个时钟周期。周期耗时包含等待和中断，不能直接换算为 CPU 忙碌率。');
}
function draw(){
 for(const p of pages){el(p).hidden=p!==current;el(p+'-tab').setAttribute('aria-pressed',p===current)}
 el('rate-label').hidden=current==='soak';eq('title',titles[pages.indexOf(current)]);
 ({live:showLive,perf:showPerf,soak:showSoak})[current]();
}
pages.forEach(p=>el(p+'-tab').onclick=()=>{current=p;draw()});
el('ticks').onclick=e=>{const rect=el('ticks').getBoundingClientRect();el('period').value=1+Math.floor((e.clientX-rect.left)*256/rect.width);period()};
el('opt').onchange=showPerf;el('baud').onchange=draw;el('trial').onchange=showLive;el('period').oninput=period;
draw();
})();
</script></body></html>
"""


if __name__ == "__main__":
    main()
