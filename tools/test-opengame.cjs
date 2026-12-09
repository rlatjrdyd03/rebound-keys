// SDK를 모형으로 교체해 중복 전송, 재시도, 일시정지, 로컬 제외를 검사한다.
// 실제 서비스의 점수 저장 성공 여부는 이 검사로 증명하지 않는다.
const fs=require('fs'),path=require('path'),assert=require('assert/strict');
const {chromium}=require(process.env.LOCALAPPDATA+'/rebound-video-tools/node_modules/playwright-core');
const root=path.resolve(__dirname,'..');
const stub=`window.scoreCalls=[];window.testFailure=false;window.OpenGame={og:{capabilities:['leaderboards'],init:async()=>{},ready:()=>window.readyCount=(window.readyCount||0)+1,onPause:fn=>window.pauseTest=fn,audio:{muted:false,onHostMute:fn=>window.muteTest=fn},player:{onChange:fn=>fn({id:'test-only'})},leaderboard:key=>({submit:async(value)=>{scoreCalls.push([key,value]);return testFailure?{ok:false,error:'unavailable'}:{ok:true,value:{state:'ok'}};}})}};`;
(async()=>{
const browser=await chromium.launch({executablePath:'C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe',headless:true,args:['--mute-audio']});
async function open(host,{mock=true,missing=false}={}){
 const page=await browser.newPage();const errors=[];page.on('pageerror',e=>errors.push(e.message));
 await page.route('**/*',route=>{
  const u=new URL(route.request().url());let name=decodeURIComponent(u.pathname).replace(/^\//,'')||'index.html';
  if(name==='vendor/opengame.js'&&mock)return route.fulfill({contentType:'text/javascript',body:missing?'':stub});
  const p=path.join(root,name);if(!p.startsWith(root+path.sep)||!fs.existsSync(p))return route.abort();
  route.fulfill({path:p,contentType:name.endsWith('.js')?'text/javascript':name.endsWith('.json')?'application/json':'text/html'});
 });
 await page.goto(host);await page.waitForTimeout(500);assert.deepEqual(errors,[]);return page;
}
const page=await open('https://rebound.test/');
assert.equal(await page.evaluate(()=>readyCount),1);
assert.deepEqual(await page.evaluate(()=>scoreCalls),[]);
await page.evaluate(()=>{enterGameAtStage(0);triggerKey('L');triggerKey('L');triggerKey('R');});
await page.waitForTimeout(500);assert.deepEqual(await page.evaluate(()=>scoreCalls),[['optimal_clears',1],['stages_cleared',1]]);
await page.evaluate(()=>{saveProgress();saveProgress();});await page.waitForTimeout(500);
assert.equal(await page.evaluate(()=>scoreCalls.length),2);
await page.evaluate(()=>{enterGameAtStage(1);pauseTest(true);triggerKey('R');});
assert.equal(await page.evaluate(()=>history.length),0);await page.evaluate(()=>pauseTest(false));
await page.evaluate(()=>{testFailure=true;loadStage(0);triggerKey('R');triggerKey('R');triggerKey('L');triggerKey('L');triggerKey('R');});
await page.waitForTimeout(450);assert.equal(await page.evaluate(()=>scoreCalls.length),2);
// Newly cleared second stage during a simulated network failure retries later.
await page.evaluate(()=>{loadStage(1);for(const k of ['L','L','U','L','L','R'])triggerKey(k);});
await page.waitForTimeout(450);assert.deepEqual(await page.evaluate(()=>scoreCalls.slice(-2)),[['optimal_clears',2],['stages_cleared',2]]);
await page.evaluate(()=>{testFailure=false;window.dispatchEvent(new Event('online'));});await page.waitForTimeout(450);
assert.deepEqual(await page.evaluate(()=>scoreCalls.slice(-2)),[['optimal_clears',2],['stages_cleared',2]]);
const local=await open('http://localhost/');await local.evaluate(()=>{enterGameAtStage(0);for(const k of ['L','L','R'])triggerKey(k);});await local.waitForTimeout(450);assert.deepEqual(await local.evaluate(()=>scoreCalls),[]);
const missing=await open('https://no-sdk.test/',{missing:true});await missing.evaluate(()=>{enterGameAtStage(0);for(const k of ['L','L','R'])triggerKey(k);});assert.equal(await missing.evaluate(()=>cleared),true);
const real=await open('https://offline.test/',{mock:false});await real.evaluate(()=>{enterGameAtStage(0);for(const k of ['L','L','R'])triggerKey(k);});assert.equal(await real.evaluate(()=>cleared),true);
await browser.close();console.log('PASS: counting, deduplication, pause, retry, local exclusion, absent SDK, real SDK offline play.');
})().catch(e=>{console.error(e);process.exit(1)});
