// DDCUT_NAV_URL may point at navigation.html or its standalone file: build.
const {chromium} = require('playwright');
const assert = require('node:assert/strict');
const {existsSync} = require('node:fs');
const edge = 'C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe';
const entry = new URL(process.env.DDCUT_NAV_URL || 'http://127.0.0.1:41738/navigation.html');
entry.searchParams.set('variant','B');
entry.searchParams.delete('open');
entry.hash='editor';
const routes=['home','library','review','projects','cover','inputs','tasks','settings','editor'];
const triggers={A:'[data-route-home]', B:'[data-switch-page]', C:'#host-rail [data-host=home]'};

async function test() {
  const browser=await chromium.launch({headless:true,executablePath:existsSync(edge)?edge:undefined});
  try {
    const page=await browser.newPage({viewport:{width:1440,height:900}});
    page.setDefaultTimeout(4500);
    const errors=[];
    page.on('pageerror',error=>errors.push(error.message));
    if(entry.protocol==='file:') await page.context().setOffline(true);
    await page.goto(entry.href);
    const follow=page.locator('#follow [data-host=toggle]');
    const menu=page.locator('#page-list');
    const stickers=()=>page.locator('[data-clip][data-type=sticker]').evaluateAll(nodes=>nodes.map(n=>n.dataset.clip));
    async function checkPage(route) {
      const root=page.locator(`.page-root[data-view="${route}"]`);
      await root.waitFor();
      assert.equal(await page.locator('#bar').isVisible(),false);
      const overflow=await root.evaluate(el=>el.scrollWidth-el.clientWidth);
      assert.ok(overflow<=1,`${route} overflows by ${overflow}px`);
    }

    await checkPage('editor');
    assert.equal(await page.getAttribute('[data-variant=B]','aria-pressed'),'true');
    const before=await stickers();
    await page.click('[data-asset="1"]');
    await page.click('[data-sticker="0"]');
    const added=await stickers();
    assert.equal(added.length,before.length+1);
    for(const mode of ['A','B','C']) {
      const button=page.locator(`#window-title [data-variant=${mode}]`);
      await button.click();
      assert.equal(await button.getAttribute('aria-pressed'),'true');
      const trigger=page.locator(triggers[mode]+':visible').first();
      for(const expanded of [false,true]) {
        if(await follow.getAttribute('aria-expanded')!==String(expanded)) await follow.click();
        assert.equal(await follow.getAttribute('aria-expanded'),String(expanded));
        await checkPage('editor');
        await trigger.waitFor();
        await page.locator('.ed-canvas [data-type=sticker]').first().waitFor();
        assert.deepEqual(await stickers(),added);
      }
      if(mode==='A') {
        await page.screenshot({path:'navigation-A.png'});
        for(const route of ['review','editor']) {
          await trigger.click();
          await checkPage('home');
          await page.locator(`#workspace .dd-quick[data-page=${route}]`).click();
          await checkPage(route);
        }
      } else {
        for(const route of routes) {
          await trigger.click();
          await menu.waitFor();
          assert.equal(await menu.locator('[aria-current]:focus').count(),1);
          assert.equal(await menu.locator('[data-page]').count(),routes.length);
          if(route==='home') await page.screenshot({path:`navigation-${mode}.png`});
          await menu.locator(`[data-page=${route}]`).click();
          await menu.waitFor({state:'hidden'});
          await checkPage(route);
        }
      }
      assert.deepEqual(await stickers(),added);
      console.log('Navigation',mode,'OK');
    }
    await page.setViewportSize({width:780,height:690});
    if(await follow.getAttribute('aria-expanded')==='true')await follow.click();
    await page.click('[data-variant=B]');
    const compact=page.locator('.route-extra [data-switch-page]:visible');
    await compact.click();
    await menu.locator('[data-page=review]').click();
    await checkPage('review');
    await compact.click();
    await menu.waitFor();
    await compact.click();
    await menu.waitFor({state:'hidden'});
    await compact.click();
    await page.keyboard.press('ArrowDown');
    await menu.locator('[data-page=editor]:focus').waitFor();
    await page.keyboard.press('Escape');
    await menu.waitFor({state:'hidden'});
    await compact.click();
    await menu.locator('[data-page=inputs]').click();
    await page.locator('.ut-inputs [data-room="2"]').click();
    await page.locator('.ut-inputs [data-switch-page]').click();
    await menu.locator('[data-page=settings]').click();
    // Constrain the plugin pane independently of the mock desktop's minimum width.
    const pane=page.locator('#plugin-frame');
    await pane.evaluate(el=>el.style.flex='0 0 640px');
    await page.locator('.ut-nav [data-switch-page] svg').waitFor();
    await page.click('[data-variant=A]');
    await page.locator('.ut-nav [data-route-home] svg').waitFor();
    await pane.evaluate(el=>el.style.removeProperty('flex'));
    await page.click('[data-variant=B]');
    await page.locator('[data-tab=独立窗口]').click();
    await page.locator('[data-pref=solo]').click();
    await page.click('[data-variant=C]');
    await page.locator('.ut-nav [data-switch-page]').click();
    await menu.locator('[data-page=home]').click();
    await checkPage('home');
    assert.equal(await page.evaluate(()=>localStorage.getItem('ddcut.preview.v1')),null);
    console.log('Compact, redraw, solo and separate demo storage OK');
    await page.evaluate(()=>{DD.state.media=[]; DD.state.projects=[]; DD.state.project=null; DD.go('review')});
    await page.click('[data-variant=B]');
    await page.locator('.page-root [data-switch-page]:visible').click();
    await menu.locator('[data-page=editor]').click();
    await page.click('[data-variant=A]');
    await page.locator('.page-root [data-route-home]:visible').waitFor();
    console.log('Empty review and editor navigation OK');
    assert.deepEqual(errors,[]);
  } finally {
    await browser.close();
  }
}
test().catch(error=>{console.error(error);process.exitCode=1});
