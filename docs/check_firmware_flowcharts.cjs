// Documentation QA only. Uses the bundled browser runtime; never imports Pi code.
const fs = require('fs');
const path = require('path');
const { pathToFileURL } = require('url');
const { chromium } = require('C:/Users/vinhv/.cache/codex-runtimes/codex-primary-runtime/dependencies/node/node_modules/playwright');
const base = 'C:/Users/vinhv/.codex/visualizations/2026/09/26/01a0dddd-a2ab-7e70-b67f-a85ef6413b11';
const preview = path.join(base, 'firmware-flowcharts-preview.html');
const charts = JSON.parse(fs.readFileSync(path.join(__dirname, 'firmware_flowcharts.json'), 'utf8'));

(async () => {
  const browser = await chromium.launch({ headless: true, channel: 'msedge' });
  const page = await browser.newPage({ viewport: { width: 768, height: 1000 } });
  const errors = [];
  page.on('pageerror', error => errors.push(error.message));
  await page.goto(pathToFileURL(preview).href);
  const frame = page.frames().find(f => f.parentFrame());
  if (!frame) throw new Error('Missing preview iframe');
  await frame.waitForSelector('#smartcart-flow-select option', {state:'attached'});
  const failures = [];
  let checks = 0;
  for (const width of [320, 736]) {
    await page.setViewportSize({ width, height: 1000 });
    for (const chart of charts) {
      await frame.locator('select').selectOption(chart.key);
      await frame.evaluate(() => new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve))));
      const result = await frame.evaluate(() => {
        const root = document.getElementById('smartcart-firmware-flow');
        const svg = root.querySelector('svg');
        const bounds = svg.getBoundingClientRect();
        const texts = Array.from(svg.querySelectorAll('text'));
        return {
          selected: root.querySelector('select').value,
          textCount: texts.length,
          overflow: document.documentElement.scrollWidth > document.documentElement.clientWidth + 1,
          clipped: texts.filter(t => {
            const box = t.getBoundingClientRect();
            return box.left < bounds.left - 1 || box.right > bounds.right + 1 || box.bottom > bounds.bottom + 1;
          }).map(t => t.textContent),
          tooSmall: texts.filter(t => parseFloat(getComputedStyle(t).fontSize) < 11).map(t => t.textContent),
          // Compare global label rectangles, including branch annotations.
          overlaps: texts.flatMap((a, i) => texts.slice(i+1).filter(b => {
            const x = a.getBoundingClientRect(), y = b.getBoundingClientRect();
            return x.left < y.right && x.right > y.left && x.top < y.bottom - 1 && x.bottom > y.top + 1;
          }).map(b => [a.textContent,b.textContent]))
        };
      });
      checks++;
      if (result.selected !== chart.key || result.textCount === 0 || result.overflow || result.clipped.length || result.tooSmall.length || result.overlaps.length) {
        failures.push({ width, chart:chart.key, ...result });
      }
    }
  }
  await page.setViewportSize({width:736,height:1600});
  await frame.locator('select').selectOption('overall');
  await page.screenshot({path:path.join(base,'firmware-overall-qa.png'),fullPage:true});
  await frame.locator('select').selectOption('gm65');
  await page.screenshot({path:path.join(base,'firmware-gm65-qa.png'),fullPage:true});
  await page.emulateMedia({colorScheme:'dark'});
  await page.screenshot({path:path.join(base,'firmware-gm65-dark-qa.png'),fullPage:true});
  const report={checks,errors,failures};
  fs.writeFileSync(path.join(base,'firmware-flowcharts-qa.json'),JSON.stringify(report,null,2));
  console.log(JSON.stringify(report));
  await browser.close();
  if(errors.length || failures.length) process.exitCode=1;
})().catch(error => { console.error(error); process.exitCode=1; });
