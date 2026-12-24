// 로컬 서버(127.0.0.1:8766)가 필요하다. 첫 방문 미리보기의 데일리 기록 격리/복원을 검사한다.
const fs=require('fs'),path=require('path'),assert=require('assert/strict');
const{chromium}=require(process.env.LOCALAPPDATA+'/rebound-video-tools/node_modules/playwright-core');
(async()=>{const b=await chromium.launch({executablePath:'C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe',headless:true,args:['--mute-audio']});try{
 const p=await b.newPage(),errors=[];p.on('pageerror',e=>errors.push(e.message));
 const original={bestStreak:7,records:{'2026-11-01':{moves:15,par:15,optimal:true}}};
 await p.addInitScript(data=>localStorage.setItem('rebound_daily_v1',JSON.stringify(data)),original);
 await p.goto(process.env.REBOUND_LOCAL_URL || 'http://127.0.0.1:8766/');
 await p.getByRole('button',{name:'첫 방문 미리보기',exact:true}).filter({visible:true}).first().click();
 assert.equal(await p.evaluate(()=>getDailyStats().totalCleared),0);
 await p.locator('#titleDailyBtn').click();
 const map=await p.evaluate(()=>currentDaily.map.join('|'));
 const daily=JSON.parse(fs.readFileSync(path.join(__dirname,'daily-puzzles.json'),'utf8')).find(d=>d.map.join('|')===map);assert.ok(daily);
 const keys={U:'ArrowUp',D:'ArrowDown',L:'ArrowLeft',R:'ArrowRight'};
 for(const k of daily.path)await p.keyboard.press(keys[k]);
 await p.waitForTimeout(200);
 assert.equal(await p.evaluate(()=>cleared),true);
 assert.equal(await p.evaluate(()=>getDailyStats().currentStreak),1);
 assert.equal(await p.evaluate(()=>getDailyStats().totalOptimal),1);
 assert.deepEqual(await p.evaluate(()=>JSON.parse(localStorage.getItem('rebound_daily_v1'))),original);
 await p.locator('#clearNextBtn').click();
 assert.equal(await p.locator('.daily-day-pip.is-today.is-par').count(),1);
 await p.getByRole('button',{name:'첫 방문 미리보기 종료',exact:true}).filter({visible:true}).first().click();
 assert.deepEqual(await p.evaluate(()=>dailyRecords),original.records);
 assert.equal(await p.evaluate(()=>getDailyStats().bestStreak),7);
 await p.getByRole('button',{name:'첫 방문 미리보기',exact:true}).filter({visible:true}).first().click();
 assert.equal(await p.evaluate(()=>getDailyStats().totalCleared),0);
 assert.deepEqual(errors,[]);console.log('PASS: first-visit daily streak 0->1, optimal pip, persistent records unchanged, exit restores records, reentry fresh.');
}finally{await b.close();}})().catch(e=>{console.error(e);process.exit(1)});
