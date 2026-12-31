'use strict';
const $=id=>document.getElementById(id);
const data=JSON.parse($('facts').textContent);
const names={upstream:'Zephyr 原版',purge:'直接清队列',drain:'逐项清队列',candidate:'v2.8 · 打开时清理',guarded:'v2.9 · 关闭时清理'};
const variants=['upstream','candidate','guarded'];
const presets=[
  [0,48,11,[0,11,12,48],'发送 48 B，每块可以放 12 B。比较读走 11 B 和 12 B 后再关闭的区别。'],
  [1,3,1,[1,2,3],'发送 OLD。在事件刚出队、内容尚未复制时插入关闭请求，随后继续读取。'],
  [12,48,12,[12,24,36,48],'发送 48 B。读取释放至少一块，驱动开始恢复接收，在调用 UART 使能时插入关闭请求。'],
  [0,3,1,[0,1,3],'每轮发送 3 个相同标记字节，轮次不同，标记不同。前 7 轮按选定长度读，第 8 轮读空。'],
  [0,3,3,[0,1,2,3],'异步关闭后，驱动依次交还两块内存，最后才报告停收。选择在哪次归还后运行等待中的工作。']
];
const show=(id,s)=>{$(id).textContent=s};
const clear=id=>$(id).replaceChildren();
function node(parent,tag,content,cls){
  const el=document.createElement(tag);
  if(cls)el.className=cls;
  if(content!==null)el.textContent=content;
  parent.append(el);return el;
}
function table(id,headers,rows){
  clear(id);
  const t=node($(id),'table',null),tr=node(node(t,'thead',null),'tr',null);
  for(const h of headers)node(tr,'th',h);
  const b=node(t,'tbody',null);
  for(const row of rows){const r=node(b,'tr',null);for(const v of row)node(r,'td',v)}
}
let mode=0;
function group(k){
  const [min,max,start,options,note]=presets[k];mode=k;
  for(const b of $('tabs').children)b.setAttribute('aria-pressed',String(+b.dataset.mode===k));
  const bar=$('take');bar.min=min;bar.max=max;bar.value=start;bar.step=1;
  bar.hidden=k>=3;clear('jump');
  for(const v of options){
    const b=node($('jump'),'button',k===4?['都不执行','第一块后','第二块后','每次归还后'][v]:v+' B');b.dataset.n=v;
    b.onclick=()=>{bar.value=v;draw()};
  }
  show('instructions',note);
  show('prompt',['关闭前已读','本次计划读取','恢复前已读','前七轮每次读取','提前调度工作'][k]);
  draw();
}
function card(key,bad,word,fields){
  const c=node($('compare'),'section',null,'box test'+(bad?' warn':''));
  node(c,'h3',names[key]);node(c,'div',word,'word '+(bad?'bad':'good'));
  const list=node(c,'dl',null);
  for(const [k,v] of fields){
    const r=node(list,'div',null);node(r,'dt',k);node(r,'dd',String(v))
  }
}
function block(title,label,ratio){
  const block=node($('pool'),'div',null,'block');
  node(block,'i',null).style.width=(100*ratio)+'%';
  node(block,'span',title);node(block,'small',label);
}
function many(t){
  show('heading','第几轮开始读到上次的数据？');
  show('hint','方格表示原版管道前四次关闭后，仍被引用的缓冲块数。观察最后一轮是否真的能打开。');
  const rows=key=>data.repeat[key].samples[String(t)];
  rows('upstream').slice(0,4).forEach((v,i)=>block(v.held+' / 4','第 '+(i+1)+' 轮',v.held/4));
  for(const key of variants){
    const a=rows(key),end=a[a.length-1],dirty=a.findIndex(r=>r.stale);
    card(key,!end.opened||dirty>=0,end.opened?'读到 '+end.length+' B':'第 '+a.length+' 轮未打开',[
      ['首次读到旧数据',dirty<0?'无':'第 '+(dirty+1)+' 轮'],['读到旧字节合计',a.reduce((s,r)=>s+r.stale,0)+' B'],
      ['首轮关闭后仍持有',a[0].refs+' 个引用'],['最终持有',end.refs+' 个引用']
    ]);
  }
  show('explain','v2.8 在下一轮打开时处理旧事件。v2.9 将清理提前到关闭通知之前，即使应用不再重开，也能归还剩余的接收缓冲区。下表每格依次显示读到的旧字节数和关闭后持有的引用数。');
  table('trace',['轮次','原版','v2.8','v2.9'],Array.from({length:8},(_,i)=>[i+1,...variants.map(k=>{
    const r=rows(k)[i];return !r?'—':r.opened?r.stale+' B / '+r.refs:'分配失败'
  })]));
}
function delayed(t){
  const rows=variants.map(k=>data.delayed[k].find(r=>r.take===1&&r.split===1&&r.mask===t));
  show('heading','一次关闭，应用收到了几次 CLOSED？');
  show('hint','方格内是原版管道累计发出的关闭通知数。异步停收要等到最后的 UART_RX_DISABLED 才真正完成。');
  const fields=['at_return','after_first','after_second','total'];
  const phases=['请求返回','交还首块','交还次块','停收完成'];
  fields.forEach((k,i)=>block(rows[0][k]+' 次',phases[i],rows[0][k]/3));
  rows.forEach((r,i)=>card(variants[i],r.total!==1||r.after_second>0,r.total+' 次通知',[
    ['停收完成前',r.after_second+' 次'],['停收完成后新增',(r.total-r.after_second)+' 次'],['关闭后持有',r.refs+' 个引用'],['重开后读到',r.length+' B']]));
  show('explain','每次交还缓冲块都可能触发关闭工作。若工作还在排队，后续提交会合并。若每次提交都立刻执行，原版会提前通知两次，最后停收完成时再通知一次。新候选等停收完成后只提交一次工作。');
  table('trace',['累计通知数','原版','v2.8','v2.9'],fields.map((k,i)=>[phases[i],...rows.map(r=>r[k])]));
}
function draw(){
  const t=+$('take').value;
  show('value',mode===4?'':t+' B');clear('compare');clear('pool');
  for(const b of $('jump').children)b.setAttribute('aria-pressed',String(+b.dataset.n===t));
  show('meta',mode===3?'8 轮 · 4 个缓冲块':'重开后只发 NEW');
  if(mode===3){many(t);return}
  if(mode===4){delayed(t);return}
  const n=mode===1?3:48;
  const point=['serial','in_read','in_recovery'][mode];
  const rows=variants.map(k=>data.close[k].rows.find(r=>r.n===n&&r.take===t&&r.point===point));
  const stuck=!rows[0].running;
  show('heading',mode===1?'先完成复制，还是先通知关闭？':mode===2?'重启接收和关闭请求相遇':stuck?'还差 '+(12-t)+' B 才能归还第一块':'已读完 '+Math.floor(t/12)+' 个完整块');
  for(let i=0;i<4;i++){
    const pending=mode===1?(i===0?3:0):Math.min(12, Math.max(0,12*(i+1)-t));
    block(pending+' B',mode===1&&i===0?'正在读取':'未读',pending/12);
  }
  show('hint',mode===1?'此处暂停正在读数据的线程。先观察管道能否发出 CLOSED，再恢复读操作，最后才尝试重开。':
    mode===2?'原版直到读取继续执行后才发出关闭通知。v2.9 会返回忙，留给调用方在读取结束后重试。':
    '方格显示首轮读取后各块尚未读出的字节。驱动按整块归还内存。只读到一半，哪怕只剩一个字节，也不能复用整块。');
  const result=['成功','等待超时','忙，重试成功'];
  rows.forEach((r,i)=>{
    const payload=String.fromCharCode(...(r.bytes.match(/../g)||[]).map(x=>parseInt(x,16)));
    const title=!r.running?'接收未启动':r.length>3?'夹带 '+(r.length-3)+' B':r.during_read?'提前通知关闭':r.close_result===1?'迟到的关闭通知':payload;
    card(variants[i],!r.running||r.length!==3||r.during_read||r.close_result===1,title,[
      ['首次关闭',result[r.close_result]],['读操作内收到 CLOSED',r.during_read?'是':'否'],['关闭阶段结束时持有',r.refs+' 个引用'],['重开返回值',r.open_success?'0':'失败'],['重开后接收',r.running?'已启动':'仍停止']
    ]);
  });
  show('explain',mode===1?'旧版允许在读取尚未退出时报告关闭。这里观察通知时机，等待读取完成后才重开。新候选在读取期间拒绝关闭，调用方须等待本次读取结束后重试。':
    mode===2?'恢复流程已经取得可用缓冲块，尚未启动 UART。此时关闭可能先等超时，等恢复流程继续才完成。模拟使用固定调度顺序，不测真实超时时长。':
    stuck?'接收器耗尽了全部缓冲块，已自动停收。旧版关闭时清除了恢复标记，之后没有新的停收事件来触发关闭通知。下一次打开读到旧的 OPENED 标志，直接返回成功。':
    '至少一块已归还，驱动能够恢复接收。此时再关闭，原版也能收到关闭通知。若仍有旧数据，下一轮还要检查是否读到残留。');
  table('trace',['观察点','原版','v2.8','v2.9'],[
    ['最终收到 CLOSED',...rows.map(r=>r.closed?'是':'否')],
    ['交还第一块时已提交关闭工作',...rows.map(r=>r.before_disabled?'是':'否')],
    ['重开后读到',...rows.map(r=>r.running?r.length+' B':'未发送')],
    ['结束时未归还引用',...rows.map(r=>r.final_refs)]]);
}
for(const b of $('tabs').children)b.onclick=()=>group(+b.dataset.mode);
$('take').oninput=draw;
const totals=Object.entries(data.repeat);
show('summary','连续开关共 '+totals.reduce((n,[,r])=>n+r.sequences,0).toLocaleString('zh-CN')+' 条序列，含 '+totals.reduce((n,[,r])=>n+r.attempts,0).toLocaleString('zh-CN')+' 次打开尝试。另有 '+variants.reduce((n,k)=>n+data.close[k].trials,0)+' 组关闭调度，'+variants.reduce((n,k)=>n+data.delayed[k].length,0)+' 组异步停收调度。');
table('totals',['策略','序列','打开失败','含旧字节','丢失引用'],totals.map(([k,r])=>[names[k],r.sequences,r.failed,r.stale,r.lost]));
group(0);
