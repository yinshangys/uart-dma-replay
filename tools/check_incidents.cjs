// Optional end-to-end check. Run node tools/check_incidents.cjs incidents.html.
const { chromium } = require('playwright');
const assert = require('node:assert/strict');
const path = require('node:path');
const { pathToFileURL } = require('node:url');
const fs = require('node:fs');

const source = pathToFileURL(path.resolve(process.argv[2] || 'incidents.html')).href;
const active = 'button[aria-pressed="true"]';
fs.mkdirSync('build', { recursive: true });

async function verify(browser, width) {
  const page = await browser.newPage({ viewport: { width, height: width >= 900 ? 768 : 840 } });
  const errors = [];
  page.on('pageerror', e => errors.push(e.message));
  page.on('request', req => { if (req.url() !== source) errors.push(req.url()); });
  page.on('console', line => { if (line.type() === 'error') errors.push(line.text()); });
  await page.context().setOffline(true);
  page.setDefaultTimeout(5000);
  await page.goto(source);
  const el = selector => page.locator(selector);
  const txt = selector => el(selector).textContent();
  const cases = JSON.parse(await txt('#records'));
  const ids = cases.map(x => x.id);
  // The CLI also exports a single case. Explicit hashes take priority on all pages.
  const catalog = ['h7','f4','majerle','rtthread','zephyr','betaflight','c5','zephyrpipe'];
  assert.ok(ids.length > 0);
  const complete = ids.length === catalog.length && catalog.every(id => ids.includes(id));
  const home = complete ? 'c5' : ids.includes('h7') ? 'h7' : ids[0];
  assert.equal(new Set(ids).size, ids.length);
  assert.deepEqual(await el('#cases button').evaluateAll(items => items.map(b => b.dataset.case)), ids);
  assert.equal(await el('#cases ' + active).getAttribute('data-case'), home);
  const fit = async () => {
    const tooWide = await page.evaluate(() => [...document.querySelectorAll(
      'html,header,.mast,#cases,#cases b,#status,.intro,main,.workspace,button,#runs,#steps,#detail,.facts,.facts>div'
    )].filter(n => n.scrollWidth > n.clientWidth + 1).map(n => n.tagName + '#' + n.id));
    assert.deepEqual(tooWide, [], 'overflow at ' + width + ': ' + tooWide);
    assert.ok(!/\b(undefined|NaN)\b/.test(await el('body').innerText()));
  };
  await fit();
  await page.screenshot({ path: 'build/incidents-' + width + '.png', fullPage: true });
  const waitCase = async id => {
    await page.waitForFunction(key => document.querySelector('#cases [aria-pressed=true]').dataset.case === key, id);
    assert.equal(await el('#cases ' + active).count(), 1);
    assert.equal(new URL(page.url()).hash, '#' + id);
  };
  const first = el('#cases button').first();
  const last = el('#cases button').last();
  await first.press('ArrowLeft');
  await waitCase(ids.at(-1));
  await last.press('ArrowRight');
  await waitCase(ids[0]);
  await first.press('End');
  await waitCase(ids.at(-1));
  await last.press('Home');
  await waitCase(ids[0]);
  const pad = n => String(n).padStart(2, '0');
  for (const [index, item] of cases.entries()) {
    const tab = el('[data-case="' + item.id + '"]');
    await tab.click();
    await waitCase(item.id);
    assert.equal(await tab.getAttribute('title'), item.title);
    const candidate = ['c5', 'zephyrpipe'].includes(item.id);
    assert.equal(await txt('#status'), candidate ? '开放报告 · 本地候选修复' : '已有对照');
    assert.ok(await el('#status').isVisible());
    assert.ok((await tab.getAttribute('aria-label')).includes(item.project));
    if (candidate) {
      assert.equal(await tab.locator('small').textContent(), item.id === 'c5' ? '回调重启' : '重开残留');
    }
    assert.equal(await txt('#position'), pad(index + 1) + ' / ' + pad(cases.length));
    assert.equal(await el('#issue').getAttribute('href'), item.url);
    const link = item.url.match(/^https:\/\/github\.com\/[\w-]+\/(?!\.{1,2}\/)[\w.-]+\/(issues|pull)\/([1-9]\d*)\/?(?:#[\w-]+)?$/);
    assert.ok(link);
    assert.equal(await txt('#issue'), (link[1] === 'pull' ? '查看 PR #' : '查看原帖 #') + link[2] + ' ↗');
    assert.equal(await el('#issue').getAttribute('target'), '_blank');
    assert.equal(await el('#issue').getAttribute('rel'), 'noopener noreferrer');
    for (const key of ['title', 'summary', 'setup', 'conclusion', 'metric']) {
      assert.equal(await txt('#' + key), item[key]);
    }
    assert.ok(item.runs.some(run => run.value !== run.expected));
    assert.ok(item.runs.some(run => run.value === run.expected));
    assert.equal(await el('#runs button').count(), item.runs.length);
    for (const [i, run] of item.runs.entries()) {
      await el('#runs button').nth(i).click();
      assert.equal(await txt('#runs ' + active + ' b'), run.label);
      assert.equal(await txt('#path'), run.label);
      assert.equal(await txt('#note'), run.note);
      const state = run.value === run.expected ? '.match' : '.miss';
      assert.equal(await txt('#runs ' + active + ' strong' + state), run.value + ' ' + item.unit);
      assert.equal(await txt('#runs ' + active + ' .row:nth-child(2) small'), '预期 ' + run.expected + ' ' + item.unit);
      assert.equal(await el('#steps button').count(), run.steps.length);
      const step = async j => {
        const [name, value, explanation] = run.steps[j];
        assert.equal(await txt('#steps ' + active + ' span'), name);
        assert.equal(await txt('#steps ' + active + ' code'), value);
        assert.equal(await txt('#explanation'), explanation);
        assert.equal(await txt('#counter'), pad(j + 1) + ' / ' + pad(run.steps.length));
        assert.equal(await el('#prev').isDisabled(), j === 0);
        assert.equal(await el('#next').isDisabled(), j === run.steps.length - 1);
        await fit();
      };
      for (let j = 0; j < run.steps.length; j++) {
        if (j) await el('#next').click();
        await step(j);
      }
      if (run.steps.length > 1) {
        await el('#prev').click();
        await step(run.steps.length - 2);
      }
      await el('#steps button').first().click();
      await step(0);
    }
  }
  const deepLink = ids.find(id => id !== home) || home;
  await page.goto(source + '#' + deepLink);
  await waitCase(deepLink);
  await page.goto(source + '#unknown');
  await page.waitForFunction(id => document.querySelector('#cases [aria-pressed=true]').dataset.case === id, home);
  assert.deepEqual(errors, []);
  await page.close();
  console.log('OK', width);
}

(async () => {
  const browser = await chromium.launch({
    channel: process.env.CHANNEL || undefined, headless: true, timeout: 35000, args: ['--disable-gpu']
  });
  try {
    for (const width of [1366, 390, 320]) await verify(browser, width);
  } finally {
    await browser.close();
  }
})().catch(e => { console.error(e); process.exitCode = 1; });
