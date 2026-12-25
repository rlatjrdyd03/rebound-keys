// 저장소가 아닌 패키징된 공개 빌드를 검사한다. 먼저 package-opengame.cjs를 실행해야 한다.
// 첫 플레이·로컬 도구 비노출·챕터 구성·모바일 부팅을 검사하며 외부 요청은 차단한다.
const fs=require('fs'),path=require('path'),assert=require('assert/strict');
const {chromium}=require(process.env.LOCALAPPDATA+'/rebound-video-tools/node_modules/playwright-core');
const root=path.join(process.env.LOCALAPPDATA,'rebound-opengame','build');
(async()=>{
 const browser=await chromium.launch({executablePath:'C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe',headless:true,args:['--mute-audio']});
 const page=await browser.newPage({viewport:{width:1440,height:1000}}),errors=[];
 page.on('pageerror',e=>errors.push(e.message));
 await page.route('**/*',route=>{const u=new URL(route.request().url());if(u.hostname!=='rebound-release.test')return route.abort();const name=decodeURIComponent(u.pathname).replace(/^\//,'')||'index.html',p=path.resolve(root,name);if(!p.startsWith(root+path.sep)||!fs.existsSync(p))return route.abort();return route.fulfill({path:p,contentType:name.endsWith('.js')?'text/javascript':'text/html',headers:{'cache-control':'no-store'}});});
 await page.goto('https://rebound-release.test/');
 await page.locator('#continueBtn').click();await page.waitForTimeout(1000);
 assert.equal(await page.locator('#viewGame').isVisible(),true);
 for(const id of ['editBtn','editorPanel','selectLocalGroup','titleLocalGroup'])if(await page.locator('#'+id).count())assert.equal(await page.locator('#'+id).isVisible(),false,id);
 assert.equal(await page.evaluate(()=>localClearPreview),false);assert.equal(await page.evaluate(()=>previewClears.size),0);
 assert.deepEqual(await page.evaluate(()=>({count:STAGES.length,chapters:CHAPTER_DEFS.slice(-5).map(c=>c.end-c.start)})),{count:126,chapters:[8,5,4,8,8]});
 await page.keyboard.press('ArrowLeft');await page.keyboard.press('ArrowLeft');await page.keyboard.press('ArrowRight');await page.waitForTimeout(300);assert.equal(await page.evaluate(()=>cleared),true);
 await page.screenshot({path:path.join(process.env.LOCALAPPDATA,'rebound-opengame','release-first-clear.png')});
 await page.evaluate(()=>{selectChapIdx=CHAPTER_DEFS.findIndex(ch=>ch.label==="CHALLENGE");renderMacropadTray();});assert.equal(await page.locator('#macropadMount .stage-num').count(),4);
 await page.setViewportSize({width:390,height:844});await page.reload();await page.locator('#continueBtn').click();await page.waitForTimeout(500);assert.equal(await page.locator('#viewGame').isVisible(),true);assert.equal(await page.locator('#editBtn').isVisible(),false);
 assert.deepEqual(errors,[]);await browser.close();console.log('PASS: public first visit, real key clear, local tools hidden, EX 8/5 + challenges 4, mobile boot, no browser errors.');
})().catch(e=>{console.error(e);process.exit(1)});
