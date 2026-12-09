// 파쇄상자 규칙 회귀 검사. 테스트 주소/저장소에서만 실행하고 실제 기록은 전송하지 않는다.
const fs = require('fs');
const path = require('path');
const assert = require('node:assert/strict');
const { chromium } = require(process.env.LOCALAPPDATA + '/rebound-video-tools/node_modules/playwright-core');
const root = path.resolve(__dirname, '..');

(async () => {
  const browser = await chromium.launch({ executablePath: 'C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe', headless: true });
  try {
    const page = await browser.newPage();
    const errors = [];
    page.on('pageerror', e => errors.push(e.message));
    await page.route('**/*', route => {
      const u = new URL(route.request().url());
      if (u.hostname !== 'rebound-fragile.test') return route.abort();
      const name = decodeURIComponent(u.pathname).replace(/^\//, '') || 'index.html';
      const file = path.resolve(root, name);
      if (!file.startsWith(root + path.sep) || !fs.existsSync(file)) return route.abort();
      return route.fulfill({ path: file, contentType: name.endsWith('.js') ? 'text/javascript' : 'text/html' });
    });
    await page.goto('https://rebound-fragile.test/');
    const result = await page.evaluate(async () => {
      const zero = { U: false, D: false, L: false, R: false };
      const open = buildStaticMap(['#######', '#.....#', '#.....#', '#######']);
      const wall = buildStaticMap(['#######', '#...#.#', '#.....#', '#######']);
      const step = (map, locks, key, boxes = [[3, 1, 2]], cracks = []) =>
        stepState(2, 1, boxes, cracks, [], [], locks, key, map);
      const brief = s => ({ x: s.px, boxes: s.crs, broken: s.shattered, locks: s.locks });
      const normalPush = brief(step(open, zero, 'R'));
      const reboundPush = brief(step(open, { ...zero, L: true }, 'L'));
      const normalBreak = brief(step(wall, zero, 'R'));
      const reboundBreak = brief(step(wall, { ...zero, L: true }, 'L'));
      const crateBlock = brief(step(open, zero, 'R', [[3, 1, 2], [4, 1, false]]));
      const crackBlock = brief(step(open, zero, 'R', [[3, 1, 2]], ['4,1']));
      const ordinary = brief(step(wall, zero, 'R', [[3, 1, false]]));
      const heavy = brief(step(wall, { ...zero, L: true }, 'L', [[3, 1, true]]));

      const demo = ['#######', '#..####', '#@.▣.★#', '#.#..##', '#######'];
      const bfs = solveStageBFS(demo);
      const astar = solveLargeStageAStar(demo);
      const worker = await runSolverAsync(demo);
      enterGameAtStage(0);
      editorMap = ['#######', '#.@▣#★#', '#.....#', '#######'];
      editorOpen = true;
      editorTesting = true;
      loadMapData(editorMap);
      triggerKey('R');
      const afterBreak = { count: crates.length, x: player.x };
      undo();
      const restored = { count: crates.length, x: crates[0].x, fragile: crates[0].fragile, lock: keyLocked.R };
      triggerKey('R');
      resetCurrent();
      const resetCount = crates.length;
      undo();
      const undoResetCount = crates.length;
      return { normalPush, reboundPush, normalBreak, reboundBreak, crateBlock, crackBlock, ordinary, heavy, bfs, astar, worker, afterBreak, restored, resetCount, undoResetCount };
    });
    for (const s of [result.normalPush, result.reboundPush]) {
      assert.equal(s.x, 3); assert.deepEqual(s.boxes, [[4, 1, 2]]); assert.equal(s.broken, false);
    }
    for (const s of [result.normalBreak, result.reboundBreak]) {
      assert.equal(s.x, 2); assert.deepEqual(s.boxes, []); assert.equal(s.broken, true);
    }
    assert.equal(result.normalBreak.locks.R, true);
    assert.equal(result.reboundBreak.locks.L, false);
    for (const s of [result.crateBlock, result.crackBlock, result.ordinary, result.heavy]) {
      assert.equal(s.x, 2); assert.equal(s.broken, false); assert.ok(s.boxes.length);
    }
    assert.equal(result.bfs.status, 'solved');
    assert.equal(result.astar.status, 'solved'); assert.equal(result.astar.moves, result.bfs.moves);
    assert.equal(result.worker.status, 'solved'); assert.equal(result.worker.moves, result.bfs.moves);
    assert.deepEqual(result.afterBreak, { count: 0, x: 2 });
    assert.deepEqual(result.restored, { count: 1, x: 3, fragile: true, lock: false });
    assert.equal(result.resetCount, 1); assert.equal(result.undoResetCount, 0);
    assert.deepEqual(errors, []);
    console.log(`PASS: wall crush on normal/rebound, open push, obstacle distinctions, undo/reset, BFS/A*/Worker (${result.bfs.moves} moves).`);
  } finally { await browser.close(); }
})().catch(e => { console.error(e); process.exit(1); });
