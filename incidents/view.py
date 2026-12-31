"""Portable viewer for the checked host replay results. No CDN, fetch or device I/O."""
import json
import re


def render(cases: list[dict]) -> str:
    """Embed display data as inert JSON. Use text nodes for every untrusted label."""
    if not cases or len({c["id"] for c in cases}) != len(cases):
        raise ValueError("Expected at least one incident and distinct case IDs")
    for case in cases:
        if not re.fullmatch(r"[a-z][a-z0-9-]*", case["id"]):
            raise ValueError("Invalid incident ID")
        if not re.fullmatch(r"https://github\.com/[\w-]+/(?!\.{1,2}/)[\w.-]+/(?:issues|pull)/[1-9]\d*/?(?:#[\w-]+)?",
                            case["url"], flags=re.ASCII):
            raise ValueError("Expected a public GitHub issue or pull request link")
        if len(case["runs"]) < 2:
            raise ValueError("Expected a comparison for each incident")
        for run in case["runs"]:
            if not all(type(run[key]) is int and 0 <= run[key] <= 2**53-1
                       for key in ("value", "expected")):
                raise ValueError("Expected nonnegative integer metrics")
            if not run["steps"] or not all(
                    isinstance(s, (list, tuple)) and len(s) == 3 and
                    all(isinstance(t, str) for t in s) for s in run["steps"]):
                raise ValueError("Expected a sequence of labelled steps")
    payload = json.dumps(cases, ensure_ascii=False, allow_nan=False,
                         separators=(",", ":")).replace("<", r"\u003c")
    return _TEMPLATE.replace("@@CASES@@", payload)


_TEMPLATE = r"""<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'; script-src 'unsafe-inline'; base-uri 'none'; form-action 'none'">
<title>UART DMA Replay · 公开问题回放</title>
<style>
:root{--ink:#132e39;--dim:#4e6771;--teal:#006b60;--paper:#f2f5f4;--line:#d2dede;--dark:#102f3b;
  --mint:#81ecc9;--warm:#aa4613;--mono:Consolas,"Microsoft Yahei",monospace}
*{box-sizing:border-box}
body{margin:0;background:var(--paper);color:var(--ink);font:15px/1.6 system-ui,"Microsoft Yahei",sans-serif;
  font-variant-numeric:tabular-nums;overflow-wrap:anywhere}
.wrap{width:92%;max-width:1120px;margin:auto}
header{background:white;border-bottom:1px solid var(--line)}
.mast,.brand,.row,.controls,.facts{display:flex;align-items:center;gap:12px}
.mast,.row{justify-content:space-between}
.mast{min-height:66px}
.brand{font:700 19px var(--mono);gap:9px;white-space:nowrap}
.brand svg{color:var(--teal)}
.brand small{font:13px var(--mono);color:var(--dim);border:1px solid var(--line);border-radius:5px;padding:3px 6px}
p,h1,h2{margin:0}
button{cursor:pointer;background:none;border:none;padding:0;color:inherit;font:inherit;overflow-wrap:anywhere}
button:focus-visible,a:focus-visible{outline:3px solid #2b95d7;outline-offset:2px}
button:disabled{cursor:default;opacity:.48}
nav{display:grid;grid-auto-flow:column;grid-auto-columns:minmax(0,1fr);flex:1;align-self:stretch;max-width:100%}
nav[data-count="1"]{max-width:220px}
nav button{min-width:0;border-bottom:3px solid transparent;color:var(--dim);padding:10px 3px 7px;line-height:1.45}
nav b,nav small{display:block}
nav b{font:600 15px/1.45 var(--mono)}
nav small{font-size:12px}
nav button:hover{background:#f3f8f7;color:var(--teal)}
nav button[aria-pressed=true]{color:var(--teal);border-color:currentColor;background:#e9f6f1}
.intro{padding:24px 0 21px}
.intro .row{flex-wrap:wrap;gap:5px 12px}
.origin{display:flex;align-items:center;flex-wrap:wrap;gap:5px 12px}
#status{font-size:12px;line-height:1.6;padding:1px 8px;border-radius:5px;color:#395963;background:#e0e9ea}
#status.candidate{color:#884207;background:#ffebce}
.kicker,a,.metric{font-size:13px;font-weight:650;color:var(--teal)}
.kicker{letter-spacing:.04em}
a{text-decoration:none}a:hover{text-decoration:underline;text-underline-offset:4px}
h1{font-size:clamp(23px,3vw,36px);letter-spacing:-.025em;line-height:1.35;margin:6px 0;text-wrap:balance}
h1 span{display:inline-block;max-width:100%}
h2{font-size:18px}
p{color:var(--dim);text-wrap:pretty}
#summary{max-width:92ch}
.workspace{background:white;box-shadow:0 4px 12px #28414d09;display:grid;grid-template-columns:1fr 1.28fr;
  align-items:stretch;border-radius:14px}
.workspace>*,.facts>*{min-width:0}
.comparison,.trace{padding:22px 26px 24px}
.trace{background:var(--dark);color:white;border-radius:0 14px 14px 0}
.controls{gap:7px}
.controls button{border:1px solid #52717b;border-radius:6px;padding:6px 11px;color:#edfffc;font-size:13px}
.controls button:enabled:hover{color:var(--mint);border-color:currentColor}
.trace .row{flex-wrap:wrap}
#steps,#runs{display:grid;gap:7px;margin:14px 0 0}
#steps button{display:grid;grid-template-columns:25px minmax(27%,1fr) minmax(0,max-content);align-items:center;gap:10px;
  border-radius:7px;background:#1d404d;padding:10px 14px;text-align:left;color:#e7f3f6;font-size:14px}
#steps button:hover{background:#2a515f}
#steps button[aria-pressed=true]{background:#20594f;box-shadow:inset 3px 0 var(--mint)}
#steps b{font:600 14px var(--mono);color:#b1ccd4}
#steps code{font:600 15px var(--mono);text-align:right}
#steps button[aria-pressed=true] :is(code,b){color:var(--mint)}
#steps button>*{min-width:0}
#detail{display:grid;grid-template-columns:auto 1fr;align-items:start;gap:14px;margin-top:16px;
  padding-top:14px;border-top:1px solid #ffffff26}
#counter{font:600 13px/1.8 var(--mono);color:var(--mint)}
#explanation{color:#e4eff2;font-size:14px;min-height:3.2em}
.metric{display:flex;flex-wrap:wrap;justify-content:space-between;gap:2px 9px}
.metric span:last-child{font-weight:400;color:var(--dim)}
#runs button{padding:12px 14px 13px;border:1px solid var(--line);border-radius:9px;text-align:left}
#runs button:hover{border-color:#68a99f}
#runs button[aria-pressed=true]{border-color:var(--teal);box-shadow:inset 0 0 0 1px var(--teal);background:#f1f8f6}
#runs b{font-size:15px}
#runs .row{gap:4px 12px;flex-wrap:wrap}
#runs strong{font:700 23px var(--mono)}
#runs small{font-size:13px;color:var(--dim)}
#runs .row+.row{margin-top:6px}
#runs .match{color:var(--teal)}
#runs .miss{color:var(--warm)}
.track{display:block;background:#dce9e8;height:5px;border-radius:4px;margin-top:8px}
.track i{display:block;height:100%;border-radius:4px;background:currentColor}
#note{margin-top:14px;font-size:14px}
.facts{align-items:start;margin:22px 0 24px;gap:40px}
.facts>div{flex:1}
.facts h2{font-size:15px;color:var(--teal);margin-bottom:4px}
.facts p{font-size:14px}
footer{padding:14px 0 24px;font-size:13px;color:var(--dim);border-top:1px solid var(--line)}
@media(max-width:1140px){
 .mast{flex-direction:column;gap:9px;padding-top:13px}
 nav[data-count="1"]{align-self:center;width:100%}
}
@media(max-width:890px){
 .comparison,.trace{padding:18px}nav b{font-size:14px}
 #steps button{grid-template-columns:21px 1fr;gap:3px 9px}
 #steps code{grid-column:2;text-align:left}
}
@media(max-width:740px){
 nav{grid-auto-flow:row;grid-template-columns:repeat(3,minmax(0,1fr));row-gap:3px}
 nav[data-count="1"]{grid-template-columns:1fr}
 nav:is([data-count="2"],[data-count="4"]){grid-template-columns:repeat(2,minmax(0,1fr))}
 nav:is([data-count="7"],[data-count="8"]){grid-template-columns:repeat(4,minmax(0,1fr))}
 nav button{padding:7px 1px 4px;text-wrap:balance}
 nav b{font-size:13px}
 .intro{padding:17px 0}
 .workspace{display:block}
 .trace{border-radius:0 0 14px 14px}
 .comparison,.trace{padding:16px}
 #steps button{grid-template-columns:22px minmax(27%,1fr) minmax(0,max-content);gap:8px;padding:11px 10px}
 #steps code{grid-column:3;text-align:right}
 #runs button{padding:10px 11px}
 .facts{display:grid;gap:14px;margin:17px 0}
 .controls button{min-height:40px}
 .row h2{font-size:16px}
 #detail{gap:10px}
}
@media(max-width:510px){
 .origin{display:contents}
 .intro .row{display:grid;grid-template-columns:1fr auto;justify-items:start}
 #status{grid-row:2;grid-column:1/-1}
 #steps button{grid-template-columns:20px minmax(0,1fr);gap:2px 8px}
 #steps code{grid-column:2;text-align:left}
 .brand{font-size:17px}
 .controls button{padding:6px 8px}
}
@media(max-width:370px){
 nav b{font-size:12px}
}
.embedded .brand{display:none}
.embedded .mast{justify-content:center;min-height:48px;padding-top:0}
</style>
</head>
<body>
<header><div class="wrap mast">
<div class="brand"><svg viewBox="0 0 48 30" width="41" height="28" aria-hidden="true">
<path d="M0 23H9V7H19V23H29V7H39V23H48" fill="none" stroke="currentColor" stroke-width="3.5"/>
</svg>UART DMA Replay <small>v2.9</small></div>
<nav id="cases" aria-label="选择上游问题"></nav>
</div></header>
<main class="wrap">
<noscript>请启用浏览器的 JavaScript 查看本地回放。</noscript>
<div class="intro">
<div class="row"><div class="origin"><span class="kicker">公开问题回放　<span id="position"></span></span>
<span id="status"></span></div>
<a href="#" id="issue" target="_blank" rel="noopener noreferrer"></a></div>
<h1 id="title"></h1>
<p id="summary"></p>
</div>
<div class="workspace">
<section class="comparison" aria-labelledby="metric">
<div class="metric"><span id="metric"></span><span>选择一条路径查看过程</span></div>
<div id="runs" role="group" aria-label="对照路径"></div>
<p id="note"></p>
</section>
<section class="trace" aria-labelledby="path">
<div class="row"><h2 id="path"></h2><div class="controls">
<button id="prev">← 上一步</button><button id="next">下一步 →</button></div></div>
<div id="steps" role="group" aria-label="处理顺序"></div>
<div id="detail" aria-live="polite"><span id="counter"></span><p id="explanation"></p></div>
</section>
</div>
<section class="facts">
<div><h2>如何复现</h2><p id="setup"></p></div>
<div><h2>对照结论</h2><p id="conclusion"></p></div>
</section>
<footer>离线回放 · 在电脑上运行上游代码片段，用测试桩模拟外设和事件顺序。本页展示已保存的结果，未连接开发板。</footer>
</main>
<script id="records" type="application/json">@@CASES@@</script>
<script>
'use strict';
const embedded = window.self !== window.top;
if (embedded) document.body.classList.add('embedded');
const get = id => document.getElementById(id);
const cases = JSON.parse(get('records').textContent);
const candidates = new Set(['c5', 'zephyrpipe']);
function node(tag, text, cls) {
  const el = document.createElement(tag);
  if (text !== undefined) el.textContent = text;
  if (cls) el.className = cls;
  return el;
}
function select(id, index) {
  Array.from(get(id).children).forEach((b, i) => b.setAttribute('aria-pressed', String(i === index)));
}
const pad = n => String(n).padStart(2, '0');
let steps, current;
function showStep(index) {
  if (index < 0 || index >= steps.length) return;
  current = index;
  select('steps', index);
  get('counter').textContent = pad(index + 1) + ' / ' + pad(steps.length);
  get('explanation').textContent = steps[index][2];
  get('prev').disabled = index === 0;
  get('next').disabled = index === steps.length - 1;
}
get('prev').onclick = () => showStep(current - 1);
get('next').onclick = () => showStep(current + 1);
function showRun(item, index) {
  const run = item.runs[index];
  select('runs', index);
  get('path').textContent = run.label;
  get('note').textContent = run.note;
  steps = run.steps;
  get('steps').replaceChildren(...steps.map(([name, value], i) => {
    const button = node('button');
    button.append(node('b', pad(i + 1)), node('span', name), node('code', value));
    button.onclick = () => showStep(i);
    return button;
  }));
  showStep(0);
}
function showCase(index) {
  const item = cases[index];
  select('cases', index);
  get('position').textContent = pad(index + 1) + ' / ' + pad(cases.length);
  const candidate = candidates.has(item.id);
  get('status').textContent = candidate ? '开放报告 · 本地候选修复' : '已有对照';
  get('status').classList.toggle('candidate', candidate);
  // Prefer the pause between Chinese clauses, even when a longer clause needs to wrap.
  const clauses = item.title.match(/[^，。？！]+[，。？！]*|[，。？！]+/gu) || [];
  get('title').replaceChildren(...clauses.map(part => node('span', part)));
  for (const key of ['summary','metric','setup','conclusion']) get(key).textContent = item[key];
  get('issue').href = item.url;
  const [, kind, number] = item.url.match(/\/(issues|pull)\/(\d+)\/?(?:#[\w-]+)?$/);
  get('issue').textContent = (kind === 'pull' ? '查看 PR #' : '查看原帖 #') + number + ' ↗';
  const peak = Math.max(1, ...item.runs.flatMap(r => [r.value, r.expected]));
  get('runs').replaceChildren(...item.runs.map((run, i) => {
    const button = node('button');
    const match = run.value === run.expected;
    const state = match ? 'match' : 'miss';
    const heading = node('span', undefined, 'row');
    heading.append(node('b', run.label), node('small', match ? '符合预期' : '偏离预期', state));
    const result = node('span', undefined, 'row');
    result.append(node('strong', run.value + ' ' + item.unit, state),
                  node('small', '预期 ' + run.expected + ' ' + item.unit));
    const bar = node('span', undefined, 'track ' + state);
    const fill = node('i');
    fill.style.width = (run.value * 100 / peak) + '%';
    bar.append(fill);
    bar.setAttribute('aria-hidden', 'true');
    button.append(heading, result, bar);
    button.onclick = () => showRun(item, i);
    return button;
  }));
  showRun(item, 0);
}
const topics = new Map([
  ['h7', '接收长度'], ['f4', '空闲通知'], ['majerle', '零长度调用'],
  ['betaflight', '发送余量'], ['zephyr', '重启接收'], ['rtthread', '首包计数'],
  ['c5', '回调重启'], ['zephyrpipe', '重开残留']
]);
get('cases').dataset.count = cases.length;
get('cases').replaceChildren(...cases.map((item, i) => {
  const button = node('button');
  const name = item.project.replace(/\s*·?\s*#\d+\s*$/, '');
  button.append(node('b', name), node('small', topics.get(item.id) || item.metric));
  button.title = item.title;
  button.dataset.case = item.id;
  button.setAttribute('aria-label', item.project + '，' + (topics.get(item.id) || item.metric) +
                      (candidates.has(item.id) ? '，开放报告，本地候选修复' : '，已有对照'));
  button.onclick = () => {
    if (!embedded && location.hash !== '#' + item.id) location.hash = item.id;
    else showCase(i);
  };
  return button;
}));
get('cases').addEventListener('keydown', event => {
  if (event.altKey || event.ctrlKey || event.metaKey || event.shiftKey) return;
  const buttons = get('cases').children;
  const index = Array.from(buttons).indexOf(event.target);
  if (index < 0) return;
  let next;
  switch (event.key) {
    case 'ArrowLeft': next = (index + buttons.length - 1) % buttons.length; break;
    case 'ArrowRight': next = (index + 1) % buttons.length; break;
    case 'Home': next = 0; break;
    case 'End': next = buttons.length - 1; break;
    default: return;
  }
  event.preventDefault();
  buttons[next].focus();
  buttons[next].click();
});
function route() {
  const active = cases.findIndex(c => c.id === location.hash.slice(1));
  const full = cases.length === topics.size && cases.every(c => topics.has(c.id));
  const first = cases.findIndex(c => c.id === (full ? 'c5' : 'h7'));
  showCase(active < 0 ? Math.max(first, 0) : active);
}
window.addEventListener('hashchange', route);
route();
</script>
</body>
</html>
"""
