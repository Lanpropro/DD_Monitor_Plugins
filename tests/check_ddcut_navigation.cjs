// DDCUT_NAV_URL may point at navigation.html or its standalone file: build.
const {chromium} = require('playwright');
const assert = require('node:assert/strict');
const {existsSync} = require('node:fs');
const edge = 'C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe';
const entry = new URL(process.env.DDCUT_NAV_URL || 'http://127.0.0.1:41738/navigation.html');
entry.searchParams.delete('variant');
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
    const tasks=page.locator('#task-panel');
    const taskToggle=page.locator('#workspace [data-task-toggle]:visible');
    const stickers=()=>page.locator('[data-clip][data-type=sticker]').evaluateAll(nodes=>nodes.map(n=>n.dataset.clip));
    async function checkPage(route) {
      const root=page.locator(`.page-root[data-view="${route}"]`);
      await root.waitFor();
      await taskToggle.waitFor();
      assert.equal(await page.locator('#bar').isVisible(),false);
      const overflow=await root.evaluate(el=>el.scrollWidth-el.clientWidth);
      assert.ok(overflow<=1,`${route} overflows by ${overflow}px`);
    }

    await checkPage('editor');
    assert.equal(await page.getAttribute('[data-variant=A]','aria-pressed'),'true');
    assert.equal(await page.locator('#compare').isVisible(),false);
    await page.setViewportSize({width:1600,height:960});
    await follow.click();
    await page.locator('[data-route-home]:visible').click();
    await checkPage('home');
    await page.screenshot({path:'workflow-home.png'});
    await page.locator('.dd-quick[data-page=review]').click();
    await checkPage('review');
    await page.locator('[data-rv=project]').click();
    await checkPage('editor');
    await page.locator('[data-ed=export]').click();
    await page.locator('#prompt [data-yes]').click();
    await taskToggle.click();
    await tasks.waitFor();
    await page.waitForFunction(()=>parseInt(document.querySelector('#task-panel [data-task] > span')?.textContent)>10);
    await page.screenshot({path:'workflow-tasks.png'});
    await tasks.locator('[data-dismiss-tasks]').click();
    await page.screenshot({path:'workflow-editor.png'});
    await page.setViewportSize({width:1440,height:900});
    entry.searchParams.set('variant','A');
    await page.goto(entry.href);
    await checkPage('editor');
    assert.equal(await page.locator('#compare').isVisible(),true);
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
        const editor=await page.locator('.page-root[data-view=editor]').elementHandle();
        await page.click('[data-ed=export]');
        const filename=await page.locator('#prompt input').first().inputValue();
        await page.click('#prompt [data-yes]');
        await taskToggle.click();
        await tasks.waitFor();
        const job=tasks.locator('[data-task]').filter({hasText:filename});
        await job.locator('[data-act=cancel]').waitFor();
        await tasks.locator('[data-filter]').first().waitFor();
        await tasks.locator('[data-act=clear]').waitFor();
        await page.waitForFunction(()=>!document.querySelector('#notice.show'));
        await page.screenshot({path:'tasks-A.png'});
        await page.locator('[data-clip][data-type=sticker].chosen').waitFor();
        await page.keyboard.press('Delete');
        assert.deepEqual(await stickers(),added);
        await job.locator('[data-act=cancel]').click();
        await job.locator('[data-act=retry]').click();
        await job.locator('[data-act=cancel]').waitFor();
        await page.keyboard.press('Escape');
        await tasks.waitFor({state:'hidden'});
        await taskToggle.click();
        await tasks.waitFor();
        await taskToggle.click();
        await tasks.waitFor({state:'hidden'});
        assert.ok(await editor.evaluate(el=>el.isConnected),'Task actions replaced the editor');
        await checkPage('editor');
        assert.deepEqual(await stickers(),added);
        console.log('Task panel, retry, shortcut isolation and editor preservation OK');
        await page.locator('[data-quick-settings]:visible').click();
        await page.locator('#prompt [data-key=project_play]').waitFor();
        await page.screenshot({path:'settings-A.png'});
        await page.keyboard.press('Escape');
        await page.locator('#prompt').waitFor({state:'hidden'});
        assert.ok(await editor.evaluate(el=>el.isConnected));
        await page.locator('.ed-right [data-page=cover]').click();
        await checkPage('cover');
        await page.screenshot({path:'cover-A.png'});
        await page.locator('.return-editor').click();
        await checkPage('editor');
        await page.locator('[data-clip][data-type=sticker].chosen').waitFor();
        await page.keyboard.press('Control+z');
        assert.deepEqual(await stickers(),before);
        await page.keyboard.press('Control+Shift+z');
        assert.deepEqual(await stickers(),added);
        console.log('Quick settings, cover round trip and undo history OK');
        for(const route of ['review','editor']) {
          await trigger.click();
          await checkPage('home');
          await page.locator(`#workspace .dd-quick[data-page=${route}]`).click();
          await checkPage(route);
          if(route==='review') {
            await page.locator('[data-rv=next]').click();
            const review=await page.locator('.rv').elementHandle();
            const time=await page.evaluate(()=>DD.state.time);
            await page.locator('[data-quick-settings]:visible').click();
            await page.locator('#prompt [data-pref=chat]').click();
            await page.screenshot({path:'review-prefs-A.png'});
            await page.locator('#prompt [data-close]').click();
            await page.locator('.rv-comments').waitFor({state:'hidden'});
            await page.locator('[data-rv=cut]').click();
            await page.locator('#prompt [data-yes]').click();
            await page.locator('#notice.show button').click();
            await tasks.waitFor();
            await tasks.locator('[data-filter=进行中]').click();
            await tasks.locator('[data-act=cancel]').first().waitFor();
            await page.waitForTimeout(550);
            await page.screenshot({path:'review-tasks-A.png'});
            await tasks.locator('[data-filter=已完成]').click();
            await tasks.locator('[data-act=clear]').click();
            await tasks.locator('.dd-empty').waitFor();
            await page.locator('.rv-list .rv-head strong').click();
            await tasks.waitFor({state:'hidden'});
            assert.ok(await review.evaluate(el=>el.isConnected));
            assert.equal(await page.evaluate(()=>DD.state.time),time);
          }
        }
      } else {
        for(const route of routes) {
          await trigger.click();
          await menu.waitFor();
          assert.equal(await menu.locator('[aria-current]:focus').count(),1);
          assert.equal(await menu.locator('[data-page]').count(),routes.length);
          if(route==='home') await page.screenshot({path:`navigation-${mode}.png`});
          const previous=page.url();
          await menu.locator(`[data-page=${route}]`).click();
          await menu.waitFor({state:'hidden'});
          if(route==='tasks') {
            await tasks.waitFor();
            assert.equal(page.url(),previous);
            await tasks.locator('[data-dismiss-tasks]').click();
            await tasks.waitFor({state:'hidden'});
            await checkPage(new URL(previous).hash.slice(1));
          } else await checkPage(route);
        }
      }
      assert.deepEqual(await stickers(),added);
      console.log('Navigation',mode,'OK');
    }
    await page.setViewportSize({width:780,height:690});
    if(await follow.getAttribute('aria-expanded')==='true')await follow.click();
    await page.click('[data-variant=A]');
    await page.locator('.ed-right [data-ed=right]').click();
    await taskToggle.click();
    await tasks.waitFor();
    await page.screenshot({path:'editor-narrow-tasks-A.png'});
    await tasks.locator('[data-dismiss-tasks]').click();
    await page.locator('.ed-screen [data-quick-settings]').click();
    await page.locator('#prompt [data-key=project_play]').waitFor();
    await page.keyboard.press('Escape');
    await page.locator('.ed-screen [data-ed=right]').click();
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
    entry.searchParams.delete('variant');
    entry.searchParams.set('follow','expanded');
    entry.searchParams.set('open','tasks');
    entry.hash='editor';
    await page.setViewportSize({width:1600,height:960});
    await page.goto(entry.href);
    await checkPage('editor');
    await tasks.waitFor();
    assert.equal(await follow.getAttribute('aria-expanded'),'true');
    await tasks.locator('[data-act=open]').first().click();
    await checkPage('review');
    await tasks.waitFor({state:'hidden'});
    entry.searchParams.delete('open');
    entry.searchParams.set('follow','compact');
    entry.hash='tasks';
    await page.goto(entry.href);
    await checkPage('home');
    await tasks.waitFor();
    await page.keyboard.press('Escape');
    await tasks.waitFor({state:'hidden'});
    await page.setViewportSize({width:760,height:680});
    for(const route of routes.filter(key=>key!=='tasks')) {
      await page.evaluate(key=>DD.go(key),route);
      await checkPage(route);
      const inputPage=route==='inputs' && await page.locator('.ut-inputs').elementHandle();
      await taskToggle.click();
      if(inputPage)assert.ok(await inputPage.evaluate(el=>el.isConnected),'Task click redrew inputs');
      await tasks.waitFor();
      const bounds=await tasks.boundingBox();
      assert.ok(bounds.x>=0 && bounds.x+bounds.width<=760 && bounds.y>=0 && bounds.y+bounds.height<=680,route+JSON.stringify(bounds));
      await tasks.locator('[data-dismiss-tasks]').click();
      if(route!=='settings' && route!=='home') {
        await page.locator('[data-quick-settings]:visible').click();
        await page.locator('#prompt .quick-settings').waitFor();
        await page.keyboard.press('Escape');
        await page.locator('#prompt').waitFor({state:'hidden'});
      }
      await checkPage(route);
    }
    console.log('Direct task links and compact workflows OK');
    assert.deepEqual(errors,[]);
  } finally {
    await browser.close();
  }
}
test().catch(error=>{console.error(error);process.exitCode=1});
