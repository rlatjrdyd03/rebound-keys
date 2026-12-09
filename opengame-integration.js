/*
 * OpenGame 연결 경계. 플랫폼이 없어도 게임과 로컬 저장은 계속 동작해야 한다.
 * 게임 내부 상태를 직접 읽지 않고 connect(callbacks)로 전달받은 인터페이스만 사용한다.
 * 규칙/저장 형식 변경은 index.html에서, 호스트 음소거·일시정지·점수 전송은 여기서 처리한다.
 */
(() => {
  'use strict';
  const og = window.OpenGame?.og;
  let game = null;
  let initialized = false;
  let timer = null;
  let sending = false;
  let dirty = false;
  let paused = false;
  let muted = window.parent !== window;
  let playerId = null;
  // 계정별 이번 페이지 세션에서 전송에 성공한 최대값. 서버 기록이나 영구 저장소는 아니다.
  const sent = new Map();

  function updateAudio() {
    const audio = game?.audioContext();
    if (!audio) return;
    const operation = muted || paused || game.isMuted() ? audio.suspend() : audio.resume();
    operation?.catch(() => {});
  }

  function syncProgress() {
    if (!game || !initialized || !og?.capabilities.includes('leaderboards') || game.isTest()) return;
    dirty = true;
    clearTimeout(timer);
    timer = setTimeout(flush, 300);
  }

  // 단일 전송만 허용하고, 전송 중 생긴 변경은 dirty로 남겨 다음 전송에 반영한다.
  // await 사이에 계정이 바뀔 수 있으므로 identity를 다시 확인해 다른 계정의 캐시를 오염시키지 않는다.
  async function flush() {
    if (sending || !dirty || !game || game.isTest()) return;
    sending = true;
    dirty = false;
    const identity = playerId;
    const progress = game.getProgress();
    try {
      for (const [key, value] of [['optimal_clears', progress.optimal], ['stages_cleared', progress.cleared]]) {
        if (game.isTest() || identity !== playerId) break;
        // Do not create empty entries or repeatedly submit unchanged totals.
        if (!Number.isInteger(value) || value <= 0 || value <= (sent.get(key) ?? -1)) continue;
        const result = await og.leaderboard(key).submit(value);
        if (identity !== playerId) break;
        if (result.ok && result.value.state === 'ok') sent.set(key, value);
        // A failed save retries on the next clear, reconnect or visible visit.
      }
    } catch (_) {
      // Offline play continues with the game's existing local save.
    } finally {
      sending = false;
      if (dirty) syncProgress();
    }
  }

  window.ReboundOpenGame = {
    get paused() { return paused; },
    get muted() { return muted; },
    syncProgress,
    updateAudio,
    connect(callbacks) {
      game = callbacks;
      started.then(() => {
        initialized = true;
        muted = !!og?.audio.muted;
        og?.ready();
        updateAudio();
        syncProgress();
      });
    }
  };

  const started = og ? og.init() : Promise.resolve();
  og?.onPause(value => { paused = value; updateAudio(); window.ReboundWake?.(); });
  og?.audio.onHostMute(value => {
    if (!initialized && window.parent !== window) return;
    muted = value;
    updateAudio();
  });
  og?.player.onChange(player => {
    if (player.id !== playerId) { playerId = player.id; sent.clear(); }
    syncProgress();
  });
  window.addEventListener('online', syncProgress);
  document.addEventListener('visibilitychange', () => {
    if (!document.hidden) syncProgress();
  });
})();
