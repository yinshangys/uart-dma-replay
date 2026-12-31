"""Build the standalone, offline capacity tab from revalidated capture data."""
import json

import sizing


FIELDS = (
    ("baud", "线速 · Bd", True),
    ("bits", "每字节位数 · bit", True),
    ("ring", "现有 DMA 环 · B", True),
    ("irq_us", "中断延迟 · µs", False),
    ("copy_us", "环上复制 · µs", False),
    ("block_us", "任务等待 · µs", False),
    ("release_us", "复制至释放 · µs", False),
    ("margin_pct", "安全余量 · %", False),
    ("consumer_bps", "消费速率 · B/s", True),
)


def panel():
    data = sizing.evidence()
    options = []
    for i, r in enumerate(data["loads"]):
        selected = " selected" if (r["baud"], r["delay"]) == (1000000, 736) else ""
        options.append(f'<option value="{i}"{selected}>{r["baud"]:,} Bd · 负载 {r["delay"]}</option>')
    inputs = []
    for key, label, integer in FIELDS:
        mode = "numeric" if integer else "decimal"
        hint = ' placeholder="可留空"' if key == "consumer_bps" else ""
        inputs.append(f'<label>{label}<input id="bp-{key}" type="text" inputmode="{mode}" '
                      f'maxlength="24" autocomplete="off"{hint}></label>')
    return (TEMPLATE.replace("@options@", "".join(options)).replace("@inputs@", "".join(inputs))
            .replace("@data@", json.dumps(data, separators=(",", ":"), allow_nan=False))
            .replace("@keys@", json.dumps([k for k, *_ in FIELDS])))


TEMPLATE = r"""<style>
#budget{color:#152d43;font:14px/1.6 "Microsoft YaHei",sans-serif;font-variant-numeric:tabular-nums}
#budget *{box-sizing:border-box;min-width:0}
#budget .bp-box{background:#fff;border:1px solid #d8e2ea;border-radius:12px;padding:18px}
#budget .bp-head,#budget .bp-row{display:flex;align-items:center;justify-content:space-between;flex-wrap:wrap;gap:9px}
#budget .bp-head{margin-bottom:10px}
#budget .bp-cols{display:grid;grid-template-columns:1.18fr 1fr;gap:14px;margin-top:14px}
#budget .bp-fields{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:12px;margin-top:12px}
#budget h3,#budget p{margin:0;letter-spacing:normal}
#budget h3{font-size:16px;font-weight:700;color:#152d43}
#budget p,#budget label,#budget details{font-size:13px;color:#486073;overflow-wrap:anywhere}
#budget input,#budget button,#budget select{color:#152d43;background:#fff;border:1px solid #b9cbd6;
  border-radius:7px;padding:7px 9px;font:inherit;line-height:1.4;max-width:100%;height:37px}
#budget input{width:100%;margin-top:4px;font-size:15px;display:block}
#budget button,#budget summary,#budget select{cursor:pointer}
#budget button,#budget summary{color:#00665d;font-weight:600}
#budget button:hover{background:#edf8f5}
#budget :focus-visible{outline:2px solid #007a6a;outline-offset:2px}
#budget .bp-metrics{display:grid;grid-template-columns:1fr 1fr;gap:8px;margin:12px 0}
#budget .bp-metrics div{background:#edf8f5;border-radius:8px;color:#00665d;padding:10px 12px;font-size:13px}
#budget .bp-metrics strong{font-size:24px;font-weight:650;display:block;overflow-wrap:anywhere}
#budget .bp-note{margin-top:10px}
#budget .bp-status{border-top:1px solid #d8e2ea;padding-top:10px;margin-top:12px}
#budget .bp-status[data-alert="yes"]{color:#a33218;font-weight:600}
#budget .bp-meter{display:flex;height:9px;background:#e6edf2;border-radius:5px;overflow:hidden;margin:10px 0}
#budget .bp-meter span:first-child{background:#00665d}
#budget .bp-meter span:last-child{background:#bf7516}
#budget .bp-key{color:#00665d;font-weight:700}
#budget .bp-extra{color:#975610;font-weight:700}
#budget details{margin-top:12px}
#budget details p{margin-top:7px}
@media(max-width:850px){#budget .bp-cols{grid-template-columns:1fr}#budget .bp-box{padding:14px}}
@media(max-width:540px){#budget .bp-fields{grid-template-columns:repeat(2,minmax(0,1fr));gap:9px}
  #budget .bp-box{padding:12px}#budget .bp-metrics strong{font-size:19px}
  #budget .bp-metrics div{padding:8px}#budget input{font-size:16px}#budget .bp-row{width:100%}}
</style>
<section id="budget">
  <div class="bp-box">
    <div class="bp-head">
      <h3>实测对照 · UDR1</h3>
      <div class="bp-row">
        <select id="bp-case" aria-label="选取归档工况">@options@</select>
        <button type="button" id="bp-reset">恢复参数</button>
      </div>
    </div>
    <div class="bp-row">
      <div>1024 B 队列 · 首读 <span class="bp-key" id="bp-first"></span>　峰值 <span class="bp-extra" id="bp-peak"></span></div>
      <p id="bp-verified"></p>
    </div>
    <div class="bp-meter" aria-hidden="true"><span id="bp-used"></span><span id="bp-more"></span></div>
    <p id="bp-observed"></p>
  </div>
  <div class="bp-cols">
    <div class="bp-box">
      <h3>时间预算 · 可手动调整</h3>
      <div class="bp-fields">@inputs@</div>
      <p class="bp-note">任务等待从 ISR 入口算到首次读取，已含环上复制。释放时间从开始读取算到读指针发布。消费速率用字节每秒。</p>
      <details>
        <summary>预填参数如何得出</summary>
        <p id="bp-source"></p>
        <p>UDR1 取 1024 B 组三次的最大值，向上取整到微秒。两次读任务打点间隔包含空闲时间，只能作为首次释放的上界。</p>
        <p>UDR2 取零额外门控时的最大延迟，向上取整到微秒。首批复制取门控扫描最大值，向上取到 5 µs 的倍数。两次实验独立进行。实际设计请替换为最坏时间和最高线速。</p>
      </details>
    </div>
    <div class="bp-box" aria-live="polite" aria-atomic="true">
      <h3 id="bp-mode">单次阻塞 · 候选容量</h3>
      <div class="bp-metrics">
        <div>DMA 环<strong id="bp-dma">—</strong></div>
        <div>FIFO 有效容量<strong id="bp-fifo">—</strong></div>
      </div>
      <p id="bp-bound"></p>
      <p id="bp-storage" class="bp-note"></p>
      <p id="bp-state" class="bp-status"></p>
      <details>
        <summary>计算方法与适用条件</summary>
        <p>每微秒字节数 R = 线速 ÷ 每字节位数 ÷ 10⁶。半环必须严格大于 R ×（中断延迟 + 环上复制）× 余量系数。现有环满足条件时沿用。</p>
        <p>FIFO 字节预算 = 半环 + 向上取整［R ×（中断延迟 + 任务等待与环上复制的较大值 + 复制至释放）］。增加余量后按半环对齐，再上取到 2 的幂。</p>
        <p>假定队列初始为空，HT 与 TC 均开启。重复阻塞要另算积压。改变容量会影响复制和调度，需重测最坏时延及逐字节结果。</p>
      </details>
    </div>
  </div>
</section>
<script>
(() => {
  'use strict';
  const root = document.getElementById('budget');
  const el = id => root.querySelector('#bp-' + id);
  const put = (id, text) => { el(id).textContent = text; };
  const data = @data@;
  const keys = @keys@;
  const bytes = n => n == null ? '—' : n + ' B';
  // Decimal input with at most nine fractional places. Keep equality exact
  // at the half-ring boundary, including multiplication by the margin.
  function calculate(v) {
    const scale = 1000000000n;
    function read(key, min, max, decimal=false) {
      const s = v[key].trim();
      const match = /^(\d+)(?:\.(\d{1,9}))?$/.exec(s);
      if (!match || (!decimal && match[2])) throw Error('请填写完整的非负数，时间和余量最多保留 9 位小数。');
      const n = BigInt(match[1])*scale + BigInt((match[2] || '').padEnd(9,'0'));
      if (n < min*scale || n > max*scale) throw Error('请检查输入范围。位数 1–64，偶数环长 2–65534，余量 0–1000%，其余不超过 10⁹，线速须大于零。');
      return decimal ? n : n/scale;
    }
    const ceil = (a,b) => (a+b-1n)/b;
    const power = n => { let p=1n; while(p<n) p*=2n; return p; };
    const baud=read('baud',1n,scale), bits=read('bits',1n,64n), ring=read('ring',2n,65534n);
    if (ring%2n) throw Error('DMA 环长须为偶数。');
    const [irq,copy,block,release] = ['irq_us','copy_us','block_us','release_us'].map(k=>read(k,0n,scale,true));
    const base=100n*scale, factor=base+read('margin_pct',0n,1000n,true);
    const divisor=bits*1000000n*scale;
    const delayed=baud*(irq+copy);
    const min=2n*(delayed/divisor+1n), guarded=2n*(delayed*factor/(divisor*base)+1n);
    const speed=v.consumer_bps.trim() ? read('consumer_bps',0n,scale)*bits : null;
    const state=speed===null?'unknown':speed<baud?'deficit':speed===baud?'equal':'surplus';
    const result={min,guarded,state,rate:Number(baud)/Number(bits),dma:null,fifo:null};
    if (guarded>65534n) return result;
    const dma=ring>=guarded ? ring : guarded>32768n ? 65534n : power(guarded);
    const half=dma/2n;
    const raw=half+ceil(baud*(irq+(copy>block?copy:block)+release),divisor);
    const aligned=half*ceil(raw*factor,half*base);
    const fifo=state==='deficit' || aligned>1073741824n ? null : power(aligned);
    return {...result,dma,raw,aligned,fifo};
  }
  function update(manual) {
    put('mode',manual?'手动试算 · 上方实测保持不变':'单次阻塞 · 候选容量');
    el('state').dataset.alert='yes';
    let p;
    try { p=calculate(Object.fromEntries(keys.map(k=>[k,el(k).value]))); }
    catch (error) {
      put('dma','—'); put('fifo','—'); put('bound',''); put('storage',''); put('state',error.message); return;
    }
    put('dma',bytes(p.dma)); put('fifo',bytes(p.fifo));
    put('bound','环长下界 '+bytes(p.min)+'，含余量 '+bytes(p.guarded)+'。'+
      (p.dma?'FIFO 预算 '+bytes(p.raw)+'，加余量并按半环对齐后 '+bytes(p.aligned)+'。':''));
    const taggedLimit=p.fifo!==null && p.fifo>65536n;
    put('storage',p.fifo?'仅 FIFO 存储区 · UDR1 每槽 1 B，共 '+bytes(p.fifo)+'。'+
      (taggedLimit?'UDR3 最多 65536 槽，无法采用此容量。':'UDR3 带标签每槽 2 B，共 '+bytes(2n*p.fifo)+'。请另核对可用 SRAM。'):'');
    const status={unknown:'未填消费速率，长期吞吐待核实。',deficit:'持续过载，任何有限 FIFO 都会满。需降速或提高消费能力。',
      equal:'收支相等，没有追平积压的余量。',surplus:'消费速率高于输入，还需确认下次阻塞前能清空积压。'};
    let note=status[p.state];
    if (!p.dma) note='所需环长超出 16 位计数范围。'+note;
    else if (!p.fifo && p.state!=='deficit') note='队列超出 C 接口的容量上限。'+note;
    if (taggedLimit) note='容量候选仅适用于 UDR1 接口。'+note;
    if (p.fifo && !taggedLimit && ['unknown','surplus'].includes(p.state)) el('state').dataset.alert='no';
    put('state','输入约 '+p.rate.toLocaleString('zh-CN',{maximumFractionDigits:3})+' B/s。'+note);
  }
  function preset() {
    const r=data.loads[Number(el('case').value)], g=data.gates.find(x=>x.baud===r.baud);
    const values={baud:r.baud,bits:10,ring:128,irq_us:Math.ceil(g.zero_hold_us_max),
      copy_us:5*Math.ceil(g.copy_us_max/5),block_us:Math.ceil(r.first_wait_us),
      release_us:Math.ceil(r.release_upper_us),margin_pct:10,consumer_bps:''};
    keys.forEach(k=>{el(k).value=values[k];});
    put('first',bytes(r.first_got)); put('peak',bytes(r.peak));
    el('used').style.width=r.first_got/1024*100+'%';
    el('more').style.width=(r.peak-r.first_got)/1024*100+'%';
    put('verified','三次均通过的最小实测档位 '+bytes(r.verified_fifo)+' · DMA 环 128 B');
    put('observed','逐字节通过次数　128 B '+r.exact_128+'/3　·　512 B '+r.exact_512+'/3　·　1024 B '+r.exact_1024+
      '/3。512 B 队列单次最多拒收 '+bytes(r.dropped_512_max)+'。');
    put('source','UDR1 首次等待 '+r.first_wait_us+' µs，释放上界 '+r.release_upper_us+
      ' µs。UDR2 零额外门控延迟 '+g.zero_hold_us_max+' µs，首批复制最长 '+g.copy_us_max+' µs。');
    update(false);
  }
  el('case').addEventListener('change',preset);
  el('reset').addEventListener('click',preset);
  keys.forEach(k=>el(k).addEventListener('input',()=>update(true)));
  preset();
})();
</script>"""
