// Run via python tools/media.py --gif. Only locally generated SVGs are read.
'use strict';
const {chromium} = require('playwright');
const {spawnSync} = require('node:child_process');
const fs = require('node:fs/promises');
const path = require('node:path');
const {pathToFileURL} = require('node:url');

async function main(dir) {
  const times = JSON.parse(await fs.readFile(path.join(dir, 'timing.json'), 'utf8'));
  const browser = await chromium.launch({headless:true, channel:process.env.CHANNEL || undefined});
  const cuts = ['ffconcat version 1.0'];
  try {
    const tab = await browser.newPage({viewport:{width:980,height:370}, offline:true});
    for(let i=0; i<times.length; i++) {
      const filename = path.join(dir, i+'.svg');
      await tab.goto(pathToFileURL(filename).href);
      await tab.evaluate(() => document.fonts.ready);
      await tab.locator('svg').screenshot({path:path.join(dir,i+'.png')});
      cuts.push('file '+i+'.png', 'option framerate 100', 'duration '+(times[i]/100).toFixed(2));
    }
  } finally { await browser.close(); }
  await fs.writeFile(path.join(dir,'frames.ffconcat'), cuts.join('\n')+'\n');
  const ff = spawnSync(process.env.FFMPEG || 'ffmpeg', [
    '-nostdin','-hide_banner','-loglevel','error','-f','concat','-safe','0','-i','frames.ffconcat',
    '-filter_complex','[0:v]split[a][b];[a]palettegen=reserve_transparent=1[p];[b][p]paletteuse=dither=none',
    '-fps_mode','vfr','-loop','0','-final_delay', String(times.at(-1)), 'fifo.gif'
  ], {cwd:dir,stdio:'inherit'});
  if (ff.error) throw ff.error;
  if (ff.status!==0) throw Error('Failed to render FIFO animation');
}
main(path.resolve(process.argv[2])).catch(error => {
  console.error(error);
  process.exitCode=1;
});
