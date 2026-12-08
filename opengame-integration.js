/* OpenGame leaderboards are optional; local saves and play never depend on them. */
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
