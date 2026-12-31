// Exercise the saved report for each selectable schedule without network access.
const { chromium } = require('playwright');
const assert = require('node:assert/strict');
const { pathToFileURL } = require('node:url');
const path = require('node:path');
const fs = require('node:fs');

async function check(browser, width) {
  const page = await browser.newPage({ viewport: { width, height: width > 900 ? 900 : 844 } });
  const url = pathToFileURL(path.resolve(process.argv[2] || 'modem-pipe.html')).href;
  const errors = [];
  page.on('pageerror', e => errors.push(e.message));
  page.on('request', r => { if (r.url() !== url) errors.push(r.url()); });
  await page.context().setOffline(true);
  await page.goto(url);
  await page.screenshot({ path: 'build/close-' + width + '.png', fullPage: true });
  const titles = () => page.locator('.word').allTextContents();
  assert.deepEqual(await titles(), ['接收未启动', '接收未启动', 'NEW']);
  await page.locator('#jump button[data-n="12"]').click();
  assert.deepEqual(await titles(), ['夹带 36 B', 'NEW', 'NEW']);
  const checked = await page.evaluate(() => {
    let n = 0;
    for (const tab of document.querySelectorAll('#tabs button')) {
      tab.click();
      const slider = document.getElementById('take');
      const values = slider.hidden ?
        Array.from(document.querySelectorAll('#jump button'), b => +b.dataset.n) :
        Array.from({ length: +slider.max - +slider.min + 1 }, (_, i) => i + +slider.min);
      for (const value of values) {
        slider.value = value;
        slider.dispatchEvent(new Event('input'));
        if (document.documentElement.scrollWidth > document.documentElement.clientWidth ||
            /undefined|NaN/.test(document.body.innerText) ||
            document.querySelectorAll('.word').length !== 3 ||
            document.querySelectorAll('#pool .block').length !== 4) {
          throw Error('layout or values: ' + tab.dataset.mode + '/' + value);
        }
        n++;
      }
    }
    return n;
  });
  assert.equal(checked, 96);
  assert.deepEqual(await titles(), ['3 次通知', '3 次通知', '1 次通知']);
  await page.locator('summary').click();
  assert.equal(await page.locator('#totals tbody tr').count(), 5);
  assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth));
  assert.deepEqual(errors, []);
  await page.close();
  console.log('OK', width, checked);
}
(async () => {
  fs.mkdirSync('build', { recursive: true });
  const b = await chromium.launch({ channel: process.env.CHANNEL || undefined, headless: true,
                                    args: ['--disable-gpu'] });
  try {
    for (const w of [1366, 390, 320]) await check(b, w);
  } finally { await b.close(); }
})().catch(e => { console.error(e); process.exitCode = 1; });
