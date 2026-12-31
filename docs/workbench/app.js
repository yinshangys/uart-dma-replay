'use strict';
const $ = id => document.getElementById(id);
const data = JSON.parse($('evidence').textContent);
const num = (x,d=0) => x.toLocaleString('en-US',{maximumFractionDigits:d,minimumFractionDigits:d});
let active = 'short', frameReady=false, focusCase=null;
const headings={
  short:['30 字节已进内存，为什么还没收到？','相同的 30 字节帧，分别关闭和开启 USART1 空闲中断。'],
  delay:['中断迟到一整圈，从哪一帧恢复？','发送 8 帧。两组都在第 128 字节处暂停发送 80 ms，只有第二组延迟服务中断。'],
  corrupt:['两帧损坏，后面的数据还能用吗？','主机在第 2 号帧翻转一位，在第 5 号帧移除一个编码字节。两个帧尾分隔符都保留。'],
  run:['一条连接，连续接收 160 MiB','CH340 从独立时钟发送，USART1 通过环形 DMA 接收。1 MBd 长测用 HT 和 TC 搬运整半环。']
};
const labels={blind30:'30 B · 关闭 IDLE',tail30:'30 B · 开启 IDLE',control:'正常服务',delayed:'延迟一圈',
              clean:'8 帧对照',damaged:'CRC 与缺字节',split:'切在分隔符两侧'};
function summary(a,b,kind='fine'){
  return '<div class="summary"><strong>'+a+'</strong><b class="'+kind+'">'+b+'</b></div>';
}
function ring(row){
  const on=row.accepted>0;
  let grid='';
  for(let i=0;i<128;i++)grid+='<i class="'+(i<row.wire_size?(on?'active':'pending'):'')+'"></i>';
  return '<section class="band">'+summary(on?'开启 IDLE':'关闭 IDLE',row.accepted+' B 入队 · '+row.frames+' 帧交付',on?'fine':'lost')
    +'<div class="ring" aria-hidden="true">'+grid+'</div><div class="gridtext"><span>上排 0 – 63</span><span>下排 64 – 127</span></div></section>';
}
function packets(row,title,kind){
  let cells='';
  for(let i=0;i<8;i++){
    let style='ok', text='交付';
    if(!row.seq.includes(i)){
      if(kind==='delay'){style=i===4?'sync':'gap';text=i===4?'同步':'拒收'}
      else{style='err';text=i===2?'CRC':'格式'}
    }
    cells+='<div class="packet '+style+'"><b>#'+i+'</b><small>'+text+'</small></div>';
  }
  return '<section class="band">'+summary(title,row.wire_size+' B · '+row.frames+' / 8 帧',row.frames===8?'fine':'lost')
    +'<div class="frames">'+cells+'</div></section>';
}
function graph(run){
  const W=584,H=168,Y=139, X=50, last=run.milestones.at(-1)[1];
  const pts=run.milestones.map(([b,ms])=>[X+ms/last*510,Y-b/run.bytes*124]);
  const path='M'+X+' '+Y+' '+pts.map(([x,y])=>'L'+x.toFixed(2)+' '+y.toFixed(2)).join(' ');
  let grid='';
  for(const m of [0,40,80,120,160]){
    const y=Y-124*m/160;
    grid+='<path d="M50 '+y+'h510" stroke="#42606c" stroke-dasharray="3 4"/><text x="40" y="'+(y+4)+'" text-anchor="end">'+m+'</text>';
  }
  for(let m=0;m<=30;m+=5)grid+='<text text-anchor="middle" y="162" x="'+(X+m*60000/last*510)+'">'+m+'</text>';
  return '<svg class="plot" role="img" aria-label="同一端口连续写入80个2 MiB块，按主机回执时间绘制" viewBox="0 0 '+W+' '+H+'">'+grid
    +'<path d="'+path+' L560 '+Y+'H50Z" fill="#6ee4bd18"/><path d="'+path+'" stroke="#71e4bd" stroke-width="2.6" fill="none"/>'
    +pts.map(([x,y],i)=>'<circle cx="'+x+'" cy="'+y+'" r="1.9" fill="#95f3d4"><title>'+((i+1)*2)+' MiB · '+num(run.milestones[i][1]/1000,2)+' s</title></circle>').join('')+'</svg>';
}
function draw(){
  const rows=data.cases[$('rate').value],long=active==='run';
  $('headline').textContent=headings[active][0];
  $('lead').textContent=headings[active][1];
  $('rateLabel').hidden=long;
  $('toggle').hidden=long;
  $('command').textContent=long?'python -m bench.f103.endurance.check':'python -m bench.f103.idle.check';
  $('drill').innerHTML=long?'回到短包对照 <span>↩</span>':'查看逐事件记录 <span>↗</span>';
  let title,meta,diagram,caption,sub,conclusion,body,metrics;
  if(active==='short'){
    title='128 B 环形缓冲区';meta='每格 1 B · 每行 64 B';
    diagram=ring(rows.blind30)+ring(rows.tail30);
    caption='半传输在第 64 字节触发，30 字节尚未到达该位置。';
    sub='01　/　HT · TC · IDLE';conclusion='数据已到，缺少一次取数通知';
    body='两组的 DMA 计数器都从 128 减到 98。只开半传输和完成中断时，等了 20 ms 仍未交付。开启 IDLE 后，串口一空闲就取走尾段，解码出完整一帧。';
    metrics=[['30 B','两组各发送'],[rows.blind30.frames+' → '+rows.tail30.frames,'交付帧数'],[rows.tail30.idle,'空闲事件']];
  }else if(active==='delay'){
    const r=rows.delayed;
    title='一帧 32 B · 序号从 0 开始';meta='环长 128 B';
    diagram=packets(rows.control,'正常响应','delay')+packets(r,'延迟响应','delay');
    caption='首圈被拒收，下一帧用于找回分隔符。';
    sub='02　/　HT + TC';conclusion='第一个恢复交付的是 #'+r.seq[0];
    body='服务恢复时，半传输和传输完成两个标志同时挂起。接收器拒收无法确认进度的首圈，通过 #4 的结束符重新对齐。此处恰好写满一圈，不能仅凭双标志认定已覆盖。';
    metrics=[[r.gaps,'缺口'],[(r.wire_size-r.accepted)+' B','拒收'],[num(r.mask_ticks/64,1)+' µs','观测到的屏蔽时间']];
  }else if(active==='corrupt'){
    const r=rows.damaged;
    title='主机故障注入';meta='COBS + CRC-16';
    diagram=packets(rows.clean,'原始输入','corrupt')+packets(r,'注入错误','corrupt');
    caption='每处故障后的第一帧都能继续交付。';
    sub='03　/　CRC · 格式';conclusion='拒收坏帧，保留相邻好帧';
    body='板端收到注入后的全部 '+r.accepted+' B。#2 校验不符，#5 的编码长度与实际内容不符。两个错误分别记录，DMA 未报告缺口。';
    metrics=[[r.frames+' / 8','交付'],[r.crc_errors,'CRC 错误'],[r.format_errors,'格式错误']];
  }else{
    const r=data.long, sec=r.elapsed_s;
    title='累计写入量 · MiB';meta='主机回执时间 · min';
    diagram=graph(r);
    caption='每个点是主机完成一块 2 MiB 写入的时刻。接收速率单独取自板端 DWT。';
    sub='04　/　1 MBd · 8N1';conclusion=num(r.frames)+' 帧，未记录缺口';
    body='同一次串口连接中，序号从 65535 回到 0 共 '+r.wraps+' 次。接收器逐帧核对序号、载荷和校验。首末中断相隔 '+num(sec,2)+' 秒，计时扣除首个半环的 64 B。独立的 1 MiB 短测中，速率中位数为 '+num(data.clocks.rate/1000,2)+' kB/s。';
    metrics=[[num(sec/60,2)+' min','板端时长'],[num(r.bytes_per_s/1000,2)+' kB/s','接收速率'],[r.peak_slots+' / 512','峰值槽数']];
  }
  $('experiment').innerHTML='<div class="figure"><div class="linehead"><h3>'+title+'</h3><small>'+meta+'</small></div>'+diagram
    +'<div class="runline">'+caption+'</div></div><div class="explain"><small>'+sub+'</small><h2>'+conclusion+'</h2><p>'+body
    +'</p><div class="outcome">'+metrics.map(([x,y])=>'<span><b>'+x+'</b>'+y+'</span>').join('')+'</div></div>';
  $('entries').innerHTML=Object.entries(rows).map(([key,row])=>{
    const label=labels[key]||key.replace('edge','边界 ').replace('random','拆包种子 ');
    const link='<button type="button" class="inspect" data-record="'+row.case+'">'+label+' ↗</button>';
    return '<tr>'+[link,row.wire_size,row.accepted,row.frames,row.ht+' / '+row.tc,row.idle,row.gaps,row.crc_errors+row.format_errors].map(x=>'<td>'+x+'</td>').join('')+'</tr>';
  }).join('');
}
function mark(name,key){
  for(const b of document.querySelectorAll('button[data-'+name+']')){
    const chosen=b.dataset[name]===key;
    b.classList.toggle('on',chosen);
    b.setAttribute('aria-pressed',String(chosen));
  }
}
function expand(on){
  $('matrix').hidden=!on;
  $('toggle').setAttribute('aria-expanded',String(on));
  $('toggle').innerHTML=(on?'收起':'展开')+'本档 16 组实验 <span>'+(on?'−':'＋')+'</span>';
}
function chapter(key){active=key;mark('case',key);expand(false);draw()}
function selectReport(){
  const frame=$('sheet');
  if(!frameReady || !focusCase)return;
  const doc=frame.contentDocument, select=doc.getElementById('records');
  const reports=JSON.parse(doc.getElementById('data').textContent).records;
  const i=reports.findIndex(r=>r.source.includes(focusCase));
  if(i>=0){select.selectedIndex=i;select.dispatchEvent(new Event('change'));doc.documentElement.scrollTop=0}
  focusCase=null;
}
function tab(target){
  for(const key of ['lab','cube','diag','public','lifecycle','guide'])$(key).hidden=target!==key;
  mark('tab',target);
  if(target==='diag'){
    const frame=$('sheet');
    if(!frame.hasAttribute('srcdoc')){
      frame.onload=()=>{
        frameReady=true;
        const mast=frame.contentDocument.querySelector('body > header');
        if(mast)mast.hidden=true;
        selectReport();
      };
      frame.srcdoc=data.diagnosis;
    }else selectReport();
  }else if(frameReady){
    const play=$('sheet').contentDocument.getElementById('play');
    if(play&&play.textContent==='暂停')play.click();
  }
  const book=target==='public'?$('publicFrame'):target==='lifecycle'?$('lifeFrame'):null;
  if(book&&!book.hasAttribute('srcdoc')){
    book.onload=()=>{
      const body=book.contentDocument.body;
      const fit=()=>{if(!book.parentElement.hidden)book.style.height=Math.ceil(body.getBoundingClientRect().height)+'px'};
      new ResizeObserver(fit).observe(body);
      fit();
    };
    book.srcdoc=target==='public'?data.incidents:data.lifecycle;
  }
  window.scrollTo(0,0);
}
document.querySelectorAll('[data-case]').forEach(b=>b.onclick=()=>chapter(b.dataset.case));
document.querySelectorAll('[data-tab]').forEach(b=>b.onclick=()=>tab(b.dataset.tab));
$('rate').onchange=draw;
$('entries').onclick=e=>{
  const row=e.target.closest('[data-record]');
  if(row){focusCase=row.dataset.record;tab('diag')}
};
$('toggle').onclick=()=>expand($('matrix').hidden);
$('drill').onclick=()=>{
  if(active==='run'){chapter('short');return}
  const name={short:'blind30',delay:'delayed',corrupt:'damaged'}[active];
  focusCase=data.cases[$('rate').value][name].case;
  tab('diag');
};
chapter('short');
mark('tab','lab');
let cubeMode='fault';
let callbackIndex=0;
const callbackDescriptions=[
  ['最早的 32 B 已被覆盖','恢复中断时，缓冲区的前 32 B 已经存放第 4 号帧。游标先读到 #4，再读到 #1，第 0 号帧已经丢失。'],
  ['总量相等，仍有重复','位置从 64 退到 32，游标按绕圈处理。读完 #2、#3，又取到第 1 次回调读过的 #4。漏掉的 32 B 和重读的 32 B 恰好抵消。'],
  ['第 3 次回调才出现超量','发送端还没有继续写入。游标从位置 32 读到 128，把 #1、#2、#3 重新读了一遍。到这时，接收总量才首次超过发送量。'],
  ['第 4 号帧第三次出现','新的 32 B 写入了 #5。游标从环首读取 64 B，把第 2 次回调中取过的 #4 一并读出。'],
  ['最后两帧均为首次读取','DMA 已经写完 #6、#7。游标读取环的后半段，取走这 64 B。之前重复计入的字节仍包含在累计值中。'],
  ['最后一次空闲没有新增数据','游标位置停在环尾。对照完整发送记录，接收流中有 '+data.cube.lineage.unique+' B 来自不同的发送位置，另有 '+data.cube.lineage.repeated+' B 重读。原始发送流中有 '+data.cube.lineage.missing+' B 一次也没读到。']
];
function renderLineage(){
  const trace=data.cube.lineage, s=trace.steps[callbackIndex];
  const rx=trace.steps.slice(0,callbackIndex+1).reduce((n,x)=>n+x.count,0);
  const label=(side,range)=>side+'['+range.join(':')+']';
  mark('callback',String(callbackIndex));
  $('callbackPrev').disabled=callbackIndex===0;
  $('callbackNext').disabled=callbackIndex===trace.steps.length-1;
  const spans=s.spans.map(part=>{
    const seen=part.previous_event;
    const status=seen?'上次见于第 '+seen+' 次回调':'首次读取';
    const amount=part.rx[1]-part.rx[0];
    return '<div class="sourceSpan '+(seen?'again':'')+'"><code>'+label('TX',part.tx)
      +'</code><span>→</span><code>'+label('RX',part.rx)+'</code><small>'+amount+' B · '+status+'</small></div>';
  }).join('');
  const graph='<div class="linehead"><h3>发送位置 → 接收位置</h3><small>HAL Size 游标 · 第 '+(callbackIndex+1)+' 次回调</small></div>'
    +'<div class="spanList">'+(spans||'<div class="noSpan">位置未变，本次读取 0 B。</div>')+'</div>'
    +summary('本次读取 '+s.count+' B','其中重读 '+s.repeat+' B',s.repeat?'lost':'fine')
    +'<div class="runline">偏移从 0 开始。TX[128:160] 表示发送流中偏移 128 至 159 的字节。橙色标出重复读取的来源。</div>';
  const [title,details]=callbackDescriptions[callbackIndex];
  const explanation='<small>第 '+(callbackIndex+1)+' 次 · '+s.irq+'　/　Size = '+s.pos+'</small><h2>'+title+'</h2>'
    +'<p>'+details+'</p><div class="outcome"><span><b>'+s.at+' B</b>累计写入</span><span><b>'+rx+' B</b>累计读取</span>'
    +'<span><b>'+s.repeat+' B</b>本次重读</span></div>';
  return {graph,explanation};
}
const callbackSteps=$('callbackSteps');
for(const [i,step] of data.cube.lineage.steps.entries()){
  const b=document.createElement('button');
  b.dataset.callback=i;
  b.textContent=(i+1)+' '+step.irq;
  b.onclick=()=>{callbackIndex=i;renderCube()};
  callbackSteps.appendChild(b);
}
$('callbackPrev').onclick=()=>{callbackIndex--;renderCube()};
$('callbackNext').onclick=()=>{callbackIndex++;renderCube()};

function renderCube(){
  mark('mode',cubeMode);
  const baud=Number($('cubeRate').value);
  const rows=data.cube.rows.filter(r=>r.baud===baud);
  const stats=data.cube.summary.filter(r=>r.baud===baud);
  const pair=['cursor','checked'], titles=['HAL Size 游标','边界检查'];
  const groups=pair.map(key=>rows.filter(r=>r.case==='hold'&&r.receiver===key));
  const [base,checked]=pair.map(key=>stats.find(r=>r.receiver===key));
  const shift=checked.median_pct-base.median_pct;
  let graph='', explanation='';
  $('callbackPicker').hidden=cubeMode!=='lineage';
  if(cubeMode==='fault'){
    const [a,b]=groups.map(g=>g[0]);
    $('cubeTitle').textContent='只发了 8 帧，为什么收到 '+a.frames+' 帧？';
    $('cubeLead').textContent='主机按顺序发送 #0 至 #7。前 160 B 到达时中断被屏蔽，DMA 仍在写入 128 B 的缓冲区。';
    graph='<div class="linehead"><h3>应用收到的帧序号</h3><small>每帧 32 B · 每条路径 '+groups[0].length+' 次结果相同</small></div>';
    for(const [i,r] of [a,b].entries()){
      const packets=r.seq.map((s,j)=>{
        const duplicate=r.seq.indexOf(s)!==j;
        const cls=duplicate?'err':i?'ok':'gap';
        return '<div class="packet '+cls+'"><b>#'+s+'</b><small>'+(duplicate?'重复':i?'恢复':'首次')+'</small></div>';
      }).join('');
      graph+='<section class="band">'+summary(titles[i],r.admitted+' B 入队 · '+r.frames+' 帧交付',i?'fine':'lost')
        +'<div class="frames delivery">'+packets+'</div></section>';
    }
    graph+='<div class="runline">橙色标出重复的帧。游标路径漏掉了 #0，#4 出现了 3 次。所有交付帧的 CRC 都正确。</div>';
    explanation='<small>HT → IDLE → TC　/　NDTR = '+b.release_ndtr+'</small><h2>回调给出的位置发生了回退</h2>'
      +'<p>恢复中断后，前三次回调的位置依次为 64、32、128。游标把回退算成绕圈，连续读取 64、96、96 B，读到了重复的旧数据。</p>'
      +'<p>检查路径对照实时计数器和中断标志，拒收两次可疑区间，将缺口标记交给解码器。#5 用于恢复帧边界，从 #6 开始交付。</p>'
      +'<div class="outcome"><span><b>'+b.overwritten+' B</b>已被覆盖</span><span><b>'+b.refused+'</b>拒收次数</span><span><b>'+b.gaps+'</b>解码器缺口</span></div>';
  }else if(cubeMode==='lineage'){
    $('cubeTitle').textContent='收发都是 160 B，重复藏在哪里？';
    $('cubeLead').textContent='根据实板回调顺序和收发记录重建，逐次偏移为推演。选择一次回调，查看它读到了发送流的哪一段。';
    ({graph,explanation}=renderLineage());
  }else{
    $('cubeTitle').textContent='边界检查多花了多少时间？';
    $('cubeLead').textContent='两条路径使用同一份固件、同一队列与解析器。每次连续输入 32 KiB，各运行 3 次。';
    graph='<div class="linehead"><h3>接收任务与中断耗时占比</h3><small>3 次中位数 · DWT 计时</small></div>';
    const axis=baud===1000000?25:4;
    for(const [i,s] of [base,checked].entries()){
      graph+='<section class="band">'+summary(titles[i],num(s.median_pct,3)+'%',i?'fine':'neutral')
        +'<div class="meter"><i style="width:'+s.median_pct*100/axis+'%"></i></div>'
        +'<div class="gridtext"><span>0</span><span>范围 '+num(s.min_pct,4)+' – '+num(s.max_pct,4)+'%</span><span>'+axis+'%</span></div></section>';
    }
    graph+='<div class="runline">两条路径均交付 1,024 帧。单次中断最长耗时由 '+num(base.irq_max_us,2)+' µs 增至 '+num(checked.irq_max_us,2)+' µs。</div>';
    explanation='<small>32 KiB　/　'+num(baud)+' Bd</small><h2>增加 '+num(shift,baud===1000000?2:3)+' 个百分点</h2>'
      +'<p>从首次接收数据的中断入口计到任务完成，统计 UART、DMA 中断和接收任务的周期。任务时间已扣除嵌套中断处理。</p>'
      +'<p>两组都包含载荷校验与测量开销。这里仅统计接收路径，未计入全部上下文切换与其他任务。受控覆盖使用另一份固件，单独统计。</p>'
      +'<div class="outcome"><span><b>'+num(base.cycles_per_byte,2)+'</b>游标 · 周期/B</span><span><b>'+num(checked.cycles_per_byte,2)+'</b>检查 · 周期/B</span></div>';
  }
  $('cubeFigure').innerHTML='<div class="figure">'+graph+'</div><div class="explain">'+explanation+'</div>';
  $('cubeRows').innerHTML=rows.map(r=>'<tr>'+[r.name,num(r.nbytes),num(r.admitted??r.nbytes),num(r.frames),
    r.gaps??0,r.peak_slots,r.measured_pct==null?'—':num(r.measured_pct,4)+'%'].map(v=>'<td>'+v+'</td>').join('')+'</tr>').join('');
}
$('cubeRate').onchange=renderCube;
for(const b of document.querySelectorAll('button[data-mode]')){
  b.onclick=()=>{
    cubeMode=b.dataset.mode;
    if(cubeMode==='lineage')callbackIndex=data.cube.lineage.first_repeat.event-1;
    renderCube();
  };
}
renderCube();
