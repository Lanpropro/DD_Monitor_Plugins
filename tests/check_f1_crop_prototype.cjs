// Pass the local preview URL and optionally a directory for screenshots.
const assert = require('node:assert/strict');
const path = require('node:path');
const { chromium } = require('playwright');

(async () => {
  const browser = await chromium.launch({ channel: 'msedge', headless: true });
  try {
    const page = await browser.newPage({ viewport: { width: 1440, height: 900 } });
    const errors = [];
    page.on('pageerror', error => errors.push(error.message));
    await page.goto(process.argv[2]);
    await page.waitForFunction(() => document.querySelector('#source').naturalWidth > 0);
    async function pixels() {
      return page.locator('#preview').evaluate(canvas => canvas.toDataURL());
    }
    async function screenshot(name) {
      if (process.argv[3]) await page.screenshot({ path: path.join(process.argv[3], name + '.png') });
    }
    const initial = await pixels();
    await screenshot('wall');
    const hasTower = await page.evaluate(() => Boolean(ocrData?.confirmed));
    if (hasTower) {
      assert.equal(await page.locator('#preview').evaluate(c => c.height > c.width), true);
      assert.match(await page.locator('#towerNote').textContent(), /^22 行/);
      assert.equal(await page.locator('#enhance').getAttribute('aria-pressed'), 'false');
      await page.locator('#enhance').click();
      assert.notEqual(await pixels(), initial);
      await page.locator('#zoom').click();
      await page.locator('#zoomEnhance').click();
      assert.equal(await pixels(), initial);
      assert.equal(await page.locator('#full').evaluate(canvas => canvas.toDataURL()), initial);
      await page.keyboard.press('Escape');
      await page.locator('[data-mode="raw"]').click();
      assert.notEqual(await pixels(), initial);
      await page.locator('[data-mode="stack"]').click();
      assert.equal(await pixels(), initial);
    }
    await page.locator('#edit').click();
    await screenshot('select');
    const rect = await page.locator('#region').boundingBox();
    await page.locator('#redraw').click();
    assert(await page.locator('#apply').isDisabled());
    await page.mouse.move(rect.x + rect.width * .04, rect.y + rect.height * .12);
    await page.mouse.down();
    await page.mouse.move(rect.x + rect.width * .38, rect.y + rect.height * .43, { steps: 10 });
    await page.mouse.up();
    const selected = await pixels();
    assert.notEqual(selected, initial);
    await page.locator('#apply').click();
    assert(await page.locator('#broadcast').isVisible());
    assert.equal(await pixels(), selected);
    await page.locator('#edit').click();
    const handle = await page.locator('.se').boundingBox();
    await page.mouse.move(handle.x + 5, handle.y + 5);
    await page.mouse.down();
    await page.mouse.move(handle.x + 60, handle.y + 25);
    await page.mouse.up();
    assert.notEqual(await pixels(), selected);
    await page.locator('#region').press('Shift+ArrowRight');
    await page.locator('#cancel').click();
    assert.equal(await pixels(), selected);
    await page.locator('#zoom').click();
    assert(await page.locator('dialog').isVisible());
    assert.equal(await page.locator('#full').evaluate(canvas => canvas.toDataURL()), selected);
    await page.keyboard.press('Escape');
    await page.locator('#split').press('ArrowLeft');
    assert.equal(await page.locator('#split').getAttribute('aria-valuenow'), '58');
    await page.locator('#toggle').click();
    assert(await page.locator('#telemetry').isHidden());
    await page.locator('#toggle').click();
    assert.equal(await pixels(), selected);
    await page.locator('#clear').click();
    assert(await page.locator('#empty').isVisible());
    await page.locator('#first').click();
    await page.locator('#example').click();
    await page.locator('#apply').click();
    assert.equal(await pixels(), initial);
    await page.setViewportSize({ width: 390, height: 844 });
    assert(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth));
    await page.locator('#edit').click();
    assert(await page.locator('#region').isVisible());
    assert.deepEqual(errors, []);
    console.log('PASS: crop, resize, apply, cancel, zoom, panel controls and mobile layout');
  } finally {
    await browser.close();
  }
})().catch(error => { console.error(error); process.exitCode = 1; });
