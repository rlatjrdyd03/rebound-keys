// 데일리 통합 검사: 공개 묶음 일치, 실제 키 입력 클리어, 기록 분리, 스트릭·날짜 순환을 검증한다.
// 격리한 브라우저 저장소와 테스트 주소를 사용하므로 실제 계정 기록을 바꾸지 않는다.
const fs = require('fs');
const path = require('path');
const assert = require('assert/strict');
const { chromium } = require(process.env.LOCALAPPDATA + '/rebound-video-tools/node_modules/playwright-core');

const root = path.resolve(__dirname, '..');
const fullDaily = JSON.parse(fs.readFileSync(path.join(root, 'tools', 'daily-puzzles.json'), 'utf8'));
const keyMap = { U: 'ArrowUp', D: 'ArrowDown', L: 'ArrowLeft', R: 'ArrowRight' };

(async () => {
  const browser = await chromium.launch({
    executablePath: 'C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe',
    headless: true,
    args: ['--mute-audio']
  });

  const page = await browser.newPage({ viewport: { width: 1280, height: 900 } });
  const errors = [];
  page.on('pageerror', e => errors.push(e.message));

  await page.route('**/*', route => {
    const u = new URL(route.request().url());
    if (u.hostname !== 'rebound-daily.test') return route.abort();
    const name = decodeURIComponent(u.pathname).replace(/^\//, '') || 'index.html';
    const p = path.resolve(root, name);
    if (!p.startsWith(root + path.sep) || !fs.existsSync(p)) return route.abort();
    const ctype = name.endsWith('.js') ? 'text/javascript' : (name.endsWith('.json') ? 'application/json' : 'text/html');
    return route.fulfill({ path: p, contentType: ctype, headers: { 'cache-control': 'no-store' } });
  });

  await page.goto('https://rebound-daily.test/');
  await page.waitForTimeout(300);

  // 1. Verify bundle loaded & campaign untouched
  const bootInfo = await page.evaluate(() => ({
    stageCount: STAGES.length,
    dailyCount: window.REBOUND_DAILY?.puzzles?.length || 0,
    todayIso: formatLocalISO(),
    dailyBtnVisible: document.getElementById('titleDailyBtn')?.offsetParent !== null
  }));
  assert.equal(bootInfo.stageCount, 108);
  assert.equal(bootInfo.dailyCount, fullDaily.length);
  assert.equal(bootInfo.dailyBtnVisible, true);

  // 2. Click DAILY on Title Screen -> enters Daily in-game mode
  await page.locator('#titleDailyBtn').click();
  await page.waitForTimeout(250);
  const inDaily = await page.evaluate(() => ({
    view: currentView,
    dailyMode,
    hudCode: document.getElementById('hudStageCode').textContent,
    effDate: currentDaily?.effectiveDate,
    mapJoin: currentDaily?.map?.join('|')
  }));
  assert.equal(inDaily.view, 'game');
  assert.equal(inDaily.dailyMode, true);
  assert.equal(inDaily.hudCode.startsWith('DAILY '), true);

  // Find matching solution from tools/daily-puzzles.json
  const matchEntry = fullDaily.find(x => x.map.join('|') === inDaily.mapJoin);
  assert.ok(matchEntry, 'Could not find matching daily entry in daily-puzzles.json');

  // 3. Replay exact optimal solution via real keyboard events
  for (const dir of matchEntry.path) {
    await page.keyboard.press(keyMap[dir]);
  }
  await page.waitForTimeout(300);

  const afterClear = await page.evaluate(() => ({
    cleared,
    clearParAchieved,
    barOpen: document.getElementById('postClearBar').classList.contains('open'),
    barText: document.getElementById('postClearBar').textContent.replace(/\s+/g, ' ').trim(),
    savedDaily: JSON.parse(localStorage.getItem('rebound_daily_v1') || '{}'),
    campaignSaved: JSON.parse(localStorage.getItem('rebound_cleared_v2') || '[]')
  }));
  assert.equal(afterClear.cleared, true);
  assert.equal(afterClear.clearParAchieved, true);
  assert.equal(afterClear.barOpen, true);
  assert.equal(afterClear.barText.includes('1D'), true);
  assert.equal(afterClear.barText.includes(`PAR ${matchEntry.par}`), true);
  assert.equal(afterClear.campaignSaved.length, 0, 'Daily clear must not pollute campaign saves');

  // 4. Click DAILY next button -> opens Stage Select on DAILY tab with lit today pip & countdown
  await page.locator('#clearNextBtn').click();
  await page.waitForTimeout(250);
  const selectState = await page.evaluate(() => ({
    view: currentView,
    selectDailyMode,
    streakStats: getDailyStats(),
    countdown: document.getElementById('dailyCountdownText')?.textContent || '',
    todayPipPar: document.querySelector('.daily-day-pip.is-today')?.classList.contains('is-par') || false
  }));
  assert.equal(selectState.view, 'select');
  assert.equal(selectState.selectDailyMode, true);
  assert.equal(selectState.streakStats.currentStreak, 1);
  assert.equal(selectState.streakStats.bestStreak, 1);
  assert.equal(selectState.streakStats.totalCleared, 1);
  assert.match(selectState.countdown, /^\d{2}:\d{2}:\d{2}$/);
  assert.equal(selectState.todayPipPar, true);

  // 5. Seed yesterday + 2 days ago, reload, and verify 3-day consecutive streak & out-of-range weekday/weekend wrap
  await page.evaluate(() => {
    const t = formatLocalISO();
    const y1 = shiftISODate(t, -1);
    const y2 = shiftISODate(t, -2);
    dailyRecords[y1] = { moves: 15, par: 15, optimal: true };
    dailyRecords[y2] = { moves: 18, par: 16, optimal: false };
    saveDailyProgress();
  });
  await page.reload();
  await page.waitForTimeout(250);

  const reloadCheck = await page.evaluate(() => ({
    stats: getDailyStats(),
    titleMeta: document.getElementById('titleDailyMeta')?.textContent || '',
    satWrap: getDailyPuzzleForDate('2028-06-10'),
    monWrap: getDailyPuzzleForDate('2028-06-12')
  }));
  assert.equal(reloadCheck.stats.currentStreak, 3);
  assert.equal(reloadCheck.stats.bestStreak, 3);
  assert.equal(reloadCheck.stats.totalCleared, 3);
  assert.equal(reloadCheck.stats.totalOptimal, 2);
  assert.equal(reloadCheck.titleMeta.includes('3'), true);
  assert.equal(reloadCheck.satWrap.slot, 'weekend');
  assert.equal(reloadCheck.monWrap.slot, 'weekday');

  assert.deepEqual(errors, []);
  await browser.close();
  console.log('PASS: Daily puzzle load, real key optimal clear, streak 1->3 persistence, select rail, countdown, modulo wrap, zero errors.');
})().catch(e => {
  console.error(e);
  process.exit(1);
});
