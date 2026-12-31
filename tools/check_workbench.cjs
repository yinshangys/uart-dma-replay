// Optional offline browser smoke test. Use CHANNEL=msedge for Edge.
const {chromium}=require('playwright');
require('fs').mkdirSync('build',{recursive:true});
const {pathToFileURL}=require('url'),path=require('path'), assert=require('assert');
(async()=>{
 const b=await chromium.launch({channel:process.env.CHANNEL||undefined,headless:true,timeout:35000,args:['--disable-gpu']});
 try{
 for(const width of [1366,390,320]){
 const p=await b.newPage({viewport:{width,height:width===1366?768:845}});
 const net=[]; p.on('request',r=>{if(!r.url().startsWith('file:')&&!r.url().startsWith('about:'))net.push(r.url())})
 p.on('pageerror',err=>{console.error(err);net.push(String(err))});
 await p.goto(pathToFileURL(path.resolve(process.argv[2]||'workbench.html')).href,{timeout:19000});
 p.setDefaultTimeout(5400);
 const fit=async()=>{assert.ok(!/undefined|NaN/.test(await p.locator('body').innerText()));let s=await p.evaluate(()=>[document.documentElement.scrollWidth,document.documentElement.clientWidth]);assert.ok(s[0]<=s[1],JSON.stringify(s))};
 await p.screenshot({path:'build/main'+width+'.png'});
 for(const rate of ['1000000','115200']){
   await p.locator('#rate').selectOption(rate);
   for(const key of ['short','delay','corrupt']){
     await p.locator('[data-case='+key+']').click();await fit();
     if(key==='delay'&&rate==='1000000')await p.screenshot({path:'build/delay'+width+'.png'});
     await p.locator('#toggle').click();assert.strictEqual(await p.locator('tbody tr:visible').count(),16);await fit()
     await p.locator('#drill').click();
     const f=p.frameLocator('#sheet');
     await f.locator('#records').waitFor({state:'visible'});
     const expected=({short:'blind30',delay:'delayed',corrupt:'damaged'})[key]+'-'+rate+'-r1';
     await f.locator('#data').evaluate((d,exp)=>{
       const sel=d.ownerDocument.querySelector('#records');
       const r=JSON.parse(d.textContent).records[sel.selectedIndex];
       if(!r.source.includes(exp)||sel.options.length!==39)throw Error(r.source+' expected '+exp)
     },expected);
     await f.locator('#fault').click();
     await f.locator('#next').click({timeout:3000});
     const dims=await f.locator('html').evaluate(n=>[n.clientWidth,n.scrollWidth]);assert.ok(dims[0]>=dims[1],dims.toString());
     if(width===1366 && rate==='1000000' && key==='delay')await p.screenshot({path:'build/fault.png'});
     await p.locator('[data-tab=lab]').click()
   }
 }
 await p.locator('[data-case=run]').click();await fit();
 await p.locator('[data-tab=cube]').click();
 for(const rate of ['1000000','115200']){
   await p.locator('#cubeRate').selectOption(rate);
   await p.locator('[data-mode=fault]').click();await fit();
   const rows=p.locator('#cubeFigure .delivery');
   for(const [i,seq] of [[0,[4,1,2,3,4,1,2,3,4,5,6,7]],[1,[6,7]]]){
     assert.deepStrictEqual(await rows.nth(i).locator('b').allTextContents(),seq.map(n=>'#'+n))
   }
   assert.strictEqual(await p.locator('#cubeFigure .err').count(),5);
   if(rate==='1000000')await p.screenshot({path:'build/overwrite'+width+'.png',fullPage:true});
   await p.locator('[data-mode=lineage]').click();await fit();
   const selected=p.locator('#callbackSteps .on');
   const counts=p.locator('#cubeFigure .outcome b');
   const prev=p.locator('#callbackPrev'),next=p.locator('#callbackNext');
   assert.strictEqual(await selected.innerText(),'2 IDLE');
   assert.deepStrictEqual(await counts.allTextContents(),['160 B','160 B','32 B']);
   const repeated=p.locator('#cubeFigure .sourceSpan.again');
   assert.strictEqual(await repeated.locator('code').first().innerText(),'TX[128:160]');
   assert.ok((await repeated.locator('small').innerText()).includes('第 1 次'));
   if(rate==='1000000')await p.screenshot({path:'build/lineage'+width+'.png',fullPage:true});
   await prev.click();await fit();
   assert.ok(await prev.isDisabled());
   const order=['HT','IDLE','TC','HT','TC','IDLE'];
   for(const [i,irq] of order.entries()){
     if(i)await next.click();
     await fit();
     assert.strictEqual(await selected.innerText(),(i+1)+' '+irq);
     assert.deepStrictEqual(await counts.allTextContents(),[
       [160,160,160,192,256,256][i]+' B',[64,160,256,320,384,384][i]+' B',[0,32,96,32,0,0][i]+' B'
     ]);
     const fits=await p.locator('#cubeFigure .figure').evaluate(n=>n.scrollWidth<=n.clientWidth);
     assert.ok(fits,'clipped source intervals at width '+width);
   }
   assert.ok(await next.isDisabled());
   await p.locator('[data-callback="3"]').click();
   assert.ok((await repeated.locator('small').innerText()).includes('第 2 次'));
   await p.locator('[data-mode=cost]').click();await fit();
   assert.ok((await p.locator('#cubeFigure h2').innerText()).includes(rate==='1000000'?'0.51':'0.065'));
   await p.locator('#cubeTable summary').click();await fit();
   const details=p.locator('#cubeRows tr:visible');
   assert.strictEqual(await details.count(),34);
   assert.ok((await details.allTextContents()).every(t=>t.includes(rate+'-r')));
   await p.locator('#cubeTable summary').click();
 }
 await p.locator('[data-tab=public]').click();await fit();
 const book=p.frameLocator('#publicFrame');
 for(const [key,first] of [['h7','2048 B'],['f4','1 次'],['majerle','1 次'],['rtthread','32 B'],['zephyr','0 B'],['betaflight','0 B'],['c5','0 B'],['zephyrpipe','2 B']]){
   await book.locator('[data-case='+key+']').click();
   assert.strictEqual(await book.locator('#runs strong').first().innerText(),first);
   await book.locator('#next').click();
   assert.ok((await book.locator('#counter').innerText()).startsWith('02'));
   assert.strictEqual(await book.locator('.brand').isVisible(),false);
   assert.ok(await book.locator('html').evaluate(n=>n.scrollWidth<=n.clientWidth));
   if(key==='h7'){
     await p.waitForFunction(()=>{
       const frame=document.querySelector('#publicFrame');
       return frame.clientHeight>=frame.contentDocument.body.offsetHeight;
     });
     await p.evaluate(()=>window.scrollTo(0,0));
     await p.screenshot({path:'build/public'+width+'.png',fullPage:true});
   }
 }
 await p.locator('[data-tab=lifecycle]').click();await fit();
 const life=p.frameLocator('#lifeFrame');
 await life.locator('#jump button[data-n="12"]').click();
 assert.strictEqual(await life.locator('.word').last().textContent(),'NEW');
 await life.locator('[data-mode="3"]').click();
 assert.match(await life.locator('.word').first().textContent(),/6/);
 await p.locator('[data-tab=guide]').click();await fit();
 assert.strictEqual(net.length,0);await p.close();console.log('OK',width)
 }
 }finally{await b.close()}
})().catch(e=>{console.error(e);process.exitCode=1})
