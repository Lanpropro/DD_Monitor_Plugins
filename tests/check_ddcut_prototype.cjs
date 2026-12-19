// Run with Playwright and a local static server rooted at design/ddcut.
const {chromium} = require('playwright');
const assert = require('node:assert/strict');
const {existsSync} = require('node:fs');
const {resolve} = require('node:path');
const {pathToFileURL} = require('node:url');
const mode = process.argv[2] || 'desktop';
const base = mode === 'portable' ? pathToFileURL(resolve('DDCut.html')).href :
  process.env.DDCUT_PREVIEW_URL || 'http://127.0.0.1:41738/';
const edge = 'C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe';
const viewport = {compact:[1024,740],narrow:[780,690],desktop:[1440,900],home:[1366,768]}[mode] || [1366,850];
async function test() {
  const browser = await chromium.launch({headless:true,executablePath:existsSync(edge) ? edge : undefined});
  try {
    const page=await browser.newPage({viewport:{width:viewport[0],height:viewport[1]},acceptDownloads:true});
    page.setDefaultTimeout(4500);
    const errors=[];
    if(mode==='portable') await page.context().setOffline(true);
    page.on('pageerror',err=>errors.push(err.message));
    page.on('console',message=>{if (['error','warning'].includes(message.type())) errors.push(message.text())});
    await page.goto(base);
    const click=selector=>page.locator(selector).first().click();
    const visible=selector=>page.locator(selector).first().waitFor({state:'visible'});
    const follow='#follow [data-host=toggle]';
    async function capture(name,suffix='') {
      await page.waitForTimeout(145);
      const stats = await page.evaluate(()=>{
        const root = document.querySelector('.page-root');
        const bar=document.querySelector('#bar');
        return [root.scrollWidth,root.clientWidth,root.scrollHeight,root.clientHeight,bar.scrollWidth,bar.clientWidth];
      });
      console.log(name+suffix,...stats);
      await page.screenshot({path:mode+'-'+name+suffix+'.png'});
      assert.ok(stats[0] <= stats[1]+1, name+' wider than viewport');
      assert.ok(stats[4] <= stats[5]+1, name+' navigation overflow');
      if(name==='review'||name==='editor') {
        const [screen,button]=name==='review'?['.rv-stage','.rv-play']:['.ed-view','.ed-play'];
        const center=async selector=>page.locator(selector).evaluate(n=>{
          const rect=n.getBoundingClientRect();
          return rect.x+rect.width/2;
        });
        assert.ok(Math.abs(await center(screen)-await center(button))<2,name+' transport alignment');
      }
    }
    try {
      await visible('.dd-feature');
      await capture('home');
      assert.equal(await page.getAttribute(follow,'aria-expanded'),'false');
      assert.equal(await page.locator('#host-rail [data-host=home]').isVisible(),true);
      if(mode==='home'||mode==='desktop'||mode==='portable') {
        const width=()=>page.locator('#plugin-frame').evaluate(el=>el.clientWidth);
        const initial=await width();
        await click(follow);
        assert.equal(initial-await width(),188);
        await capture('home','-expanded');
        const search=page.locator('#follow input');
        await search.fill('月光');
        assert.equal(await page.locator('#follow .host-room').count(),1);
        await search.clear();
        await click('#follow [data-host=live]');
        assert.equal(await page.locator('.host-status.live').count(),2);
        await click('#follow [data-host=all]');
        await click('[data-group="0"]');
        await click('#follow [data-room="3"]');
        await click('#prompt [data-yes]');
        await visible('.rv-tracks');
        assert.equal(await page.evaluate(()=>DD.state.active),3);
        await click(follow);
        await click('#host-rail [data-host=home]');
      }
      if(mode==='narrow') {
        await click('#host-rail [data-host=search]');
        assert.equal(await page.locator('#follow input').evaluate(n=>n===document.activeElement),true);
        await capture('home','-overlay');
        await page.keyboard.press('Escape');
        assert.equal(await page.getAttribute(follow,'aria-expanded'),'false');
      }
      if(mode==='home') {assert.deepEqual(errors,[]);return;}
      if(mode==='flow') {
        await click('[data-act=play]');
        await page.waitForTimeout(240);
        await click('[data-act=play]');
        assert.ok(await page.evaluate(()=>DD.state.time>1168));
        await click('.dd-tile-thumb');
        assert.equal(await page.evaluate(()=>DD.state.active),2);
        await click('.dd-open');
        await visible('.rv-tracks');
        await page.keyboard.press('m');
        await click('[data-rv="section:2"]');
        await click('[data-rv^="peak-add:"]');
        await click('[data-rv="section:0"]');
        await click('[data-rv=project]');
        await visible('.ed');
        await capture('created');
        const clipCount=()=>page.locator('.ed-clip').count();
        const before=await clipCount();
        const empty=await page.locator('[data-lane=v2]').boundingBox();
        const audio=await page.locator('[data-lane=a1]').boundingBox();
        await page.mouse.move(empty.x+70,empty.y+10);
        await page.mouse.down();
        await page.mouse.move(audio.x+160,audio.y+18,{steps:6});
        await page.mouse.up();
        assert.equal(await page.locator('.ed-clip.chosen').count(),2);
        await page.keyboard.press('Delete');
        assert.equal(await clipCount(),before-2);
        await page.keyboard.press('Control+z');
        assert.equal(await clipCount(),before);
        await click('[data-asset="1"]');
        await click('[data-sticker="0"]');
        assert.equal(await clipCount(),before+1);
        await click(follow);
        await capture('editor','-sticker');
        await click(follow);
        assert.equal(await page.locator('.ed-clip.chosen').count(),1);
        const sticker=page.locator('.ed-canvas [data-type=sticker]');
        await sticker.waitFor();
        const tile=await page.locator('[data-lane=v2] .ed-clip').boundingBox();
        await page.mouse.move(tile.x+tile.width/2,tile.y+tile.height/2);
        await page.mouse.down();
        await page.mouse.move(tile.x+200,tile.y+tile.height/2,{steps:3});
        assert.equal(await sticker.count(),0);
        await page.mouse.move(tile.x+tile.width/2,tile.y+tile.height/2,{steps:3});
        assert.equal(await sticker.count(),1);
        await page.mouse.up();
        await page.keyboard.press('Delete');
        assert.equal(await clipCount(),before);
        await page.keyboard.press('Control+z');
        assert.equal(await clipCount(),before+1);
        await click('[data-ed=save]');
        await click('#bar [data-page=cover]');
        await visible('.ut-stage canvas');
        await click('[data-util=text]');
        await page.waitForTimeout(350);
        await click('[data-util=export]');
        await visible('.ut-preview-save a');
        const sizes=await page.locator('.ut-preview-save img').evaluateAll(async images=>{
          await Promise.all(images.map(image=>image.decode()));
          return images.map(image=>[image.naturalWidth,image.naturalHeight]);
        });
        assert.deepEqual(sizes,[[1920,1080],[1440,1080]]);
        await click('[data-yes]');
        await click('#bar [data-page=editor]');
        assert.equal(await clipCount(),before+1);
        await click('[data-inspect="1"]');
        await click('[data-ed=recognition]');
        await click('[data-yes]');
        await click('[data-caption]');
        await page.selectOption('[data-field=captionStyle]',{label:'暖黄暗底'});
        await visible('.ed-canvas [data-style="暖黄暗底"]');
        const srt=page.waitForEvent('download');
        await click('[data-ed=exportSrt]');
        assert.match((await srt).suggestedFilename(),/\.srt$/);
        await capture('subtitles');
        await click('[data-ed=export]');
        await click('[data-yes]');
        await click('#bar [data-page=tasks]');
        await visible('.dd-task');
        await click('[data-act=cancel]');
        await click('#bar [data-page=library]');
        await click('[data-id="1"] .dd-tile-thumb');
        await click('#bar [data-page=tasks]');
        await click('[data-act=retry]');
        assert.equal(await page.evaluate(()=>DD.state.tasks[0].mediaId),2);
        await click('#bar [data-page=home]');
        await click('[data-act=watch]');
        await visible('dialog .dd-watch');
        await page.keyboard.press('Escape');
        await click('#bar [data-page=library]');
        await page.locator('#workspace input[type=search]').fill('月光');
        assert.equal(await page.locator('.dd-tile').count(),1);
        await click('[data-act=multi]');
        await click('.dd-tile-thumb');
        assert.equal(await page.locator('.dd-tile.checked').count(),1);
        await click('[data-act=unindex]');
        await click('[data-yes]');
        assert.equal(await page.locator('.dd-tile').count(),0);
        await click('#notice button');
        assert.equal(await page.locator('.dd-tile').count(),1);
        await click('[data-act=create]');
        await page.selectOption('[name=size]',{label:'1080 × 1920'});
        await click('[data-yes]');
        assert.equal(await page.evaluate(()=>DD.state.project.edit.ratio),'9/16');
        await click('[data-ed=save]');
        await page.reload();
        await visible('.ed-canvas');
        assert.equal(await page.evaluate(()=>DD.state.project.edit.resolution),'1080 × 1920');
        await capture('portrait');
        await click('#bar [data-page=settings]');
        await click('[data-tab=外观]');
        await page.selectOption('[data-pref=background]',{label:'毛玻璃'});
        await click('#bar [data-page=home]');
        await visible('body.glass .dd-feature');
        await capture('glass');
        console.log('Passed edit, undo, cover, retry, restore, portrait and settings.');
      } else {
        for (const name of ['library','review','editor','cover','inputs','tasks','settings','home','projects']) {
          await click(name==='projects' ? '.dd-short [data-page=projects]' : '#bar [data-page='+name+']');
          await visible('[data-view='+name+']');
          if (name!=='home') await capture(name);
          if(mode==='desktop'||mode==='compact'||mode==='portable') {
            const original=await page.locator('.page-root').elementHandle();
            await click(follow);
            await capture(name,'-expanded');
            assert.equal(await original.evaluate(el=>el.isConnected),true);
            await click(follow);
          }
        }
        await click('#bar [data-page=settings]');
        await click('[data-tab=独立窗口]');
        await click('[data-pref=collapse]');
        assert.equal(await page.getAttribute(follow,'aria-expanded'),'true');
        await click('[data-pref=solo]');
        assert.equal(await page.locator('#host').isVisible(),false);
        await click('[data-pref=solo]');
        await click('[data-pref=collapse]');
        assert.equal(await page.getAttribute(follow,'aria-expanded'),'false');
        if(mode==='desktop'||mode==='portable') {
          const expanded=new URL(base);
          expanded.searchParams.set('follow','expanded');
          await page.goto(expanded.href);
          await visible('.dd-feature');
          assert.equal(await page.getAttribute(follow,'aria-expanded'),'true');
          await page.setViewportSize({width:2048,height:1152});
          await capture('home','-wide');
          await click(follow);
          await capture('home','-wide-compact');
        }
      }
    } finally {
      if(errors.length) console.log(errors);
      await page.screenshot({path:mode+'-last.png'});
    }
    assert.deepEqual(errors,[]);
  } finally {
    await browser.close();
  }
}
test().catch(error=>{console.error(error);process.exitCode=1});
