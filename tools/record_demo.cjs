// Usage: node tools/record_demo.cjs [workbench.html] [output.mp4]
// Needs Playwright, Chromium and FFmpeg with libx264. Use CHANNEL=msedge
// to select a locally installed Edge browser, or FFMPEG for a specific binary.
'use strict';
const {chromium} = require('playwright');
const fs = require('node:fs/promises');
const path = require('node:path');
const {pathToFileURL} = require('node:url');
const {spawnSync} = require('node:child_process');
const input = path.resolve(process.argv[2] || 'workbench.html');
const out = path.resolve(process.argv[3] || 'build/demo/replay.mp4');
const dir = path.resolve('build/demo');
const meta = [];
const WIDTH = 1440, HEIGHT = 900, CAPTION = 80;

async function main() {
  await fs.mkdir(dir, {recursive:true});
  const doc = await fs.readFile(input,'utf8');
  if (/MODEL PREVIEW|SIMULATED PREVIEW|模型预览|模拟预览/.test(doc))
    throw Error('Run showcase.py on the real archive first');
  const browser = await chromium.launch({headless:true, channel:process.env.CHANNEL || undefined});
  try {
    const page = await browser.newPage({viewport:{width:WIDTH,height:HEIGHT}, reducedMotion:'reduce'});
    page.setDefaultTimeout(6000);
    const failures = [];
    page.on('pageerror', err => failures.push(String(err)));
    await page.route(/^https?:/, route => route.abort());
    await page.goto(pathToFileURL(input).href);
    await page.evaluate(({c})=>{
      const proof = JSON.parse(document.getElementById('evidence').textContent);
      if(proof.long.blocks !== 80 || proof.long.elapsed_s < 1800 ||
         proof.cube.rows.length !== 68 || proof.long.frames !== 5242880 || proof.cases['1000000'].damaged.frames !== 6)
        throw Error('Missing board capture');
      const style=document.createElement('style');
      style.textContent='#sheet {height:calc(100vh - 68px - '+c+'px)}';
      document.head.appendChild(style);
      document.body.style.paddingBottom = c+'px';
      const strip=document.createElement('div');
      strip.id='film-strip';
      strip.style.cssText = 'position:fixed;left:0;right:0;bottom:0;background:#10283c;z-index:2147483647;display:flex;align-items:center;gap:28px;padding:0 52px;height:'+c+'px;color:white;text-align:left;font:500 25px "Microsoft YaHei",sans-serif;box-sizing:border-box;pointer-events:none;';
      strip.innerHTML='<b style="color:#6de3c5;font:700 20px Consolas,monospace"></b><span></span><i style="position:absolute;left:0;top:0;height:4px;background:#53d7ba"></i>';
      document.body.appendChild(strip);
    },{c:CAPTION});
    const shot=async (chapter, caption, secs=4)=>{
      await page.evaluate(({chapter,caption})=>{
        const strip=document.getElementById('film-strip');
        strip.children[0].textContent = '0'+chapter+' / 06';
        strip.children[1].textContent = caption;
        strip.children[2].style.width = (chapter*100/6)+'%';
      },{chapter,caption});
      await page.waitForTimeout(320);
      const name=String(meta.length+1).padStart(3,'0')+'.png';
      await page.screenshot({path:path.join(dir,name),animations:'disabled'});
      meta.push({name,secs});
    };
    const pick = async name => {
      await page.locator('[data-case="'+name+'"]').first().click();
      await page.evaluate(()=>window.scrollTo(0,0));
    };
    const frame = page.frameLocator('#sheet');
    const dive = async () => {
      await page.locator('#drill').click();
      await frame.locator('#records').waitFor({state:'attached'});
    };
    const back = async () => {
      await page.locator('[data-tab=lab]').first().click();
      await page.evaluate(()=>window.scrollTo(0,0));
    };
    const selectFrame = async n => {
      const pos = await frame.locator('#data').evaluate((el,target)=>{
        const i=el.ownerDocument.getElementById('records').selectedIndex;
        const record=JSON.parse(el.textContent).records[i];
        return record.events.find(e=>e.event==='FRAME' && e.seq===target).index;
      },n);
      await frame.locator('#slider').evaluate((el,i)=>{
        el.value=i;
        el.dispatchEvent(new Event('input'));
      },pos);
      await frame.locator('#current').evaluate(el=>el.scrollIntoView({block:'center'}));
    };
    const resetScroll = async () => {
      await page.evaluate(()=>window.scrollTo(0,0));
      await frame.locator('html').evaluate(el=>el.scrollTop=0);
    };
    await shot(1,'同一块 STM32F103，为什么短帧已经写入内存，应用却收不到？',4);
    await page.locator('#rate').selectOption('115200');
    await shot(1,'换到 115200 Bd，结果相同。30 字节不到半环，打开 IDLE 就能取走尾包。',4);
    await page.locator('#rate').selectOption('1000000');
    await page.locator('#toggle').click();
    await page.locator('#matrix').evaluate(el=>el.scrollIntoView({block:'start'}));
    await shot(1,'每个速率各做 16 组。重点看 63、64、65 字节跨过半环时的入队量。',4);
    await pick('delay');
    await shot(2,'延迟第一次中断服务，让半满和全满标志同时挂起。接收器拒收首圈。',4);
    await dive();
    await frame.locator('#fault').click();
    await shot(2,'跳到首次异常。此时 DMA 位置已经回到起点，单看位置无法判断圈数。',4);
    await selectFrame(5);
    await shot(2,'通过 #4 的分隔符重新对齐，恢复交付的第一帧是 #5。',4);
    await back();
    await pick('corrupt');
    await shot(3,'另一组实验在 #2 翻转一位，在 #5 删除一个编码字节。',4);
    await dive();
    await frame.locator('#fault').click();
    await shot(3,'首个故障指向 CRC 校验。此次进入队列的字节数与发送端一致。',4);
    await selectFrame(3);
    await shot(3,'单步检查 #3，确认紧随坏帧的好帧仍能交付。',3);
    await frame.locator('#records').selectOption({index:0});
    await resetScroll();
    await shot(4,'切换到 F407 实测。第 10 个事件，512 槽的队列已满，拒收 64 字节。',4);
    await frame.locator('#diff').click();
    await frame.locator('#current').evaluate(el=>el.scrollIntoView({block:'center'}));
    await shot(4,'到第 18 个事件，应用才读到差异。整段交付流短了 320 字节。',4);
    await frame.locator('#records').selectOption({index:1});
    await resetScroll();
    await shot(4,'同一任务负载下改用 1024 槽，峰值 896 槽，1027 字节全部对齐。',4);
    await back();
    await pick('run');
    await shot(5,'F103 长测用另一套固定帧程序，单次打开串口发送 160 MiB。',4);
    await shot(5,'序号回绕 79 次，累计核对 5,242,880 帧。每个点对应一次 2 MiB 写入。',4);
    await page.locator('[data-tab=cube]').click();
    await shot(6,'换用 HAL 和 FreeRTOS。让 DMA 覆盖最早的 32 字节，8 帧输入竟交付了 12 帧。',5);
    await page.locator('#cubeRate').selectOption('115200');
    await shot(6,'换到另一档速率，重复帧的 CRC 仍全部通过。检查路径报告缺口，从 #6 恢复。',5);
    await page.locator('#cubeRate').selectOption('1000000');
    await page.locator('[data-mode=lineage]').click();
    await shot(6,'回放推演到第 2 次回调，收发各 160 字节。橙色的 32 字节已经是第二次读取。',5);
    await page.locator('#callbackNext').click();
    await shot(6,'第 3 次回调又读了 96 字节旧数据。此时，单看总量也能发现异常。',5);
    await page.locator('[data-mode=cost]').click();
    await shot(6,'在独立的 1 MBd 连续接收实验里，增加检查后，接收耗时占比高了 0.51 个百分点。',5);
    await page.locator('[data-tab=guide]').click();
    await shot(6,'打开 workbench.html 即可回放。解压项目后，可从原始记录重新生成报告。',4);
    if (failures.length) throw Error(failures.join('\n'));
  } finally { await browser.close(); }
  const list = ['ffconcat version 1.0'];
  for(const {name,secs} of meta) list.push('file '+name, 'duration '+secs);
  list.push('file '+meta[meta.length-1].name, '');
  await fs.writeFile(path.join(dir,'cuts.ffconcat'), list.join('\n'));
  const r=spawnSync(process.env.FFMPEG || 'ffmpeg', ['-nostdin','-loglevel','error','-y',
    '-f','concat','-safe','1','-i','cuts.ffconcat','-an','-vf','fps=24,format=yuv420p',
    '-c:v','libx264','-preset','veryfast','-crf','17','-movflags','+faststart',out],
    {cwd:dir,stdio:'inherit'});
  if(r.error) throw r.error;
  if(r.status!==0) throw Error('ffmpeg failed');
  console.log(out);
}
main().catch(err=>{console.error(err);process.exitCode=1;});
