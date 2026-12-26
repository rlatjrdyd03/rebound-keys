// REBOUND Analog-Tactile Web Audio Engine (v2) + Legacy Backup (v1)
// Warm stone, wood, ceramic, and brass mechanical tabletop palette.
// Pure procedural Web Audio API — zero external assets, zero copyright risk.
(function (global) {
  'use strict';

  const MODE_STORAGE_KEY = 'rebound_sound_mode';
  let mode = 'v2';
  try {
    const saved = localStorage.getItem(MODE_STORAGE_KEY);
    if (saved === 'legacy' || saved === 'v2') mode = saved;
  } catch (_) {}

  let ctx = null;
  let masterGain = null;
  let sfxBus = null;
  let uiBus = null;
  let fanfareBus = null;
  let analyser = null;
  let noiseBuffers = null;

  let activeVoices = [];
  const MAX_VOICES = 16;
  const lastCueTime = Object.create(null);
  const lastVariationIdx = Object.create(null);
  const cueActiveGroup = Object.create(null);

  // Per-cue minimum retrigger interval (seconds) to prevent muddiness on fast key spam
  const COOLDOWN_SEC = {
    move: 0.026,
    rebound: 0.028,
    wallCharge: 0.032,
    wallDischarge: 0.032,
    cratePush: 0.032,
    heavyPush: 0.038,
    heavyBlocked: 0.038,
    crackBreak: 0.04,
    rotate: 0.04,
    resetTile: 0.045,
    invertTile: 0.045,
    collapse: 0.035,
    undo: 0.04,
    restart: 0.09,
    uiClick: 0.03,
    stageSelect: 0.04,
    hintOn: 0.08,
    hintOff: 0.06,
    clearNormal: 0.15,
    clearPar: 0.15,
    chapterClear: 0.2
  };

  // Shuffled micro-variation offsets (pitch ratio, filter ratio, gain ratio)
  const VARIATIONS = [
    { p: 0.982, f: 0.94, g: 0.97 },
    { p: 0.993, f: 1.03, g: 1.00 },
    { p: 1.000, f: 0.98, g: 1.02 },
    { p: 1.012, f: 1.05, g: 0.98 },
    { p: 1.024, f: 0.96, g: 1.01 }
  ];

  // Catalog metadata for dev sound test page & documentation
  const CATALOG = [
    { id: 'move', group: '이동 · 충돌', label: '1. 일반 이동 (장전)', legacy: 'latch', desc: '석재 타일 위 아날로그 스위치가 안착하며 장전되는 따뜻한 노크 + 래치 틱' },
    { id: 'wallCharge', group: '이동 · 충돌', label: '2a. 벽 충돌 (충전)', legacy: 'thud', desc: '단단한 돌벽 충격 + 끝부분 탄성 압축 상승 울림' },
    { id: 'wallDischarge', group: '이동 · 충돌', label: '2b. 벽 충돌 (방전)', legacy: 'thud', desc: '돌벽 충격 + 장전이 풀리는 짧은 하강 울림' },
    { id: 'rebound', group: '이동 · 충돌', label: '3. 반동 이동', legacy: 'rebound', desc: '압축된 탄성이 풀리며 튕겨 나가는 상승 공명 + 공기 흐름 + 착지' },
    { id: 'cratePush', group: '상자 · 지형', label: '4. 일반 상자 이동 (□)', legacy: 'latch', desc: '나무 상자가 석재 바닥을 밀려가는 따뜻한 목재 마찰 + 정지 툭' },
    { id: 'heavyPush', group: '상자 · 지형', label: '5a. 반동 상자 이동 (■)', legacy: 'rebound', desc: '무거운 현무암/철제 상자가 반동 충격으로 밀리는 저역 마찰 + 중량감 있는 정지' },
    { id: 'heavyBlocked', group: '상자 · 지형', label: '5b. 반동 상자 막힘 (■)', legacy: 'thud', desc: '반동 없이 무거운 상자를 쳤을 때의 묵직한 철제/석재 저항 울림' },
    { id: 'crackBreak', group: '상자 · 지형', label: '6. 파쇄벽 파괴 (▤)', legacy: 'crumble', desc: '건조한 벽돌·석회석 파열 충격 + 3연 균열 스냅 + 묵직한 돌조각 낙하' },
    { id: 'rotate', group: '특수 타일', label: '7. 회전판 작동 (↻)', legacy: 'rotate', desc: '기계식 턴테이블 90° 래칫 3연 클릭 + 5도 상승 브라스 톤' },
    { id: 'resetTile', group: '특수 타일', label: '8. 초기화판 작동 (◇)', legacy: 'resetTile', desc: '모든 충전이 맑게 비워지는 유리/세라믹 하강 아르페지오 + 방전 숨결' },
    { id: 'invertTile', group: '특수 타일', label: '9. 반전판 작동 (◐)', legacy: 'resetTile', desc: '극성이 동시에 뒤집히는 상승·하강 교차 듀얼 톤 + 자기 접점 플립' },
    { id: 'collapse', group: '특수 타일', label: '10. 붕괴 기믹 (░)', legacy: 'crumble', desc: '발판이 무너지며 자갈이 흘러내린 뒤 단단한 돌벽으로 굳는 2단계 타격' },
    { id: 'undo', group: '조작 · UI', label: '11a. 되돌리기 (Undo)', legacy: 'uiClick', desc: '가볍고 절제된 역방향 스냅 (연속 홀드 시 피로 없는 미세 하강)' },
    { id: 'restart', group: '조작 · UI', label: '11b. 재시작 (Reset)', legacy: 'uiClick', desc: '보드 말들이 제자리로 정돈되는 부드러운 브러시 스윕 + 2음 정돈' },
    { id: 'stageSelect', group: '조작 · UI', label: '12a. 스테이지 선택', legacy: 'uiClick', desc: '퍼즐 보드로 진입하는 깊이 있는 2층 세라믹/목재 탭' },
    { id: 'uiClick', group: '조작 · UI', label: '12b. 일반 UI 조작', legacy: 'uiClick', desc: '따뜻하고 짧은 아날로그 버튼 탭' },
    { id: 'clearNormal', group: '클리어 · 힌트', label: '13. 일반 클리어', legacy: 'win', desc: '기존 V1 원형 그대로 — 맑은 순수 사인 3음 상행(C5→E5→G5)' },
    { id: 'clearPar', group: '클리어 · 힌트', label: '14. 최단수(PAR) 클리어', legacy: 'win', desc: 'V1 클리어 강화 — C5→E5→G5에서 옥타브 C6 해결과 은은한 고역 여운 추가' },
    { id: 'chapterClear', group: '클리어 · 힌트', label: '15. 챕터 클리어 / 해금', legacy: 'unlock', desc: 'V1 사인 패밀리 확장 — C5→E5→G5→C6→E6 완성 상행 + 따뜻한 저역 화음 지지' },
    { id: 'hintOn', group: '클리어 · 힌트', label: '16a. 힌트 활성화', legacy: 'uiClick', desc: '노트가 펼쳐지듯 부드러운 페이퍼 스윕 + 은은한 5도 상승 벨' },
    { id: 'hintOff', group: '클리어 · 힌트', label: '16b. 힌트 비활성화', legacy: 'uiClick', desc: '노트를 조용히 접는 짧은 하강 벨' }
  ];

  // Soft-clipping curve (tanh saturation) to guarantee zero harsh digital clipping
  function makeSoftClipCurve(amount) {
    const n = 2048;
    const curve = new Float32Array(n);
    const k = amount || 1.35;
    const norm = Math.tanh(k);
    for (let i = 0; i < n; i++) {
      const x = (i * 2) / n - 1;
      curve[i] = Math.tanh(k * x) / norm;
    }
    return curve;
  }

  function buildNoiseBuffers(audioCtx) {
    const sr = audioCtx.sampleRate;
    const len = Math.floor(sr * 1.2);

    // 1. White noise (crisp transient clicks & cracks)
    const white = audioCtx.createBuffer(1, len, sr);
    const wd = white.getChannelData(0);
    for (let i = 0; i < len; i++) wd[i] = Math.random() * 2 - 1;

    // 2. Pink noise (Paul Kellet's filter — warm stone/wood sliding & paper brush)
    const pink = audioCtx.createBuffer(1, len, sr);
    const pd = pink.getChannelData(0);
    let b0 = 0, b1 = 0, b2 = 0, b3 = 0, b4 = 0, b5 = 0, b6 = 0;
    for (let i = 0; i < len; i++) {
      const w = Math.random() * 2 - 1;
      b0 = 0.99886 * b0 + w * 0.0555179;
      b1 = 0.99332 * b1 + w * 0.0750759;
      b2 = 0.96900 * b2 + w * 0.1538520;
      b3 = 0.86650 * b3 + w * 0.3104856;
      b4 = 0.55000 * b4 + w * 0.5329522;
      b5 = -0.7616 * b5 - w * 0.0168980;
      pd[i] = (b0 + b1 + b2 + b3 + b4 + b5 + b6 + w * 0.5362) * 0.11;
      b6 = w * 0.115926;
    }

    // 3. Granular crackle noise (sparse stone crumbs & gravel texture)
    const grain = audioCtx.createBuffer(1, len, sr);
    const gd = grain.getChannelData(0);
    for (let i = 0; i < len; i++) {
      const r = Math.random();
      gd[i] = r < 0.06 ? (Math.random() * 2 - 1) * 0.95 : (Math.random() * 2 - 1) * 0.12;
    }

    // 4. High-crest brittle fracture crackle (dry masonry/brick break)
    const crackle = audioCtx.createBuffer(1, len, sr);
    const cd = crackle.getChannelData(0);
    for (let i = 0; i < len; i++) {
      const r = Math.random();
      cd[i] = r < 0.055 ? (Math.random() * 2 - 1) * 1.0 : (Math.random() * 2 - 1) * 0.07;
    }

    return { white, pink, grain, crackle };
  }

  function ensureContext() {
    if (!ctx) {
      const AC = global.AudioContext || global.webkitAudioContext;
      if (!AC) return null;
      ctx = new AC();

      // Master Chain: Buses -> Gentle Air Tamer + Presence Clarity -> Glue -> Limiter -> Soft Clip -> Master
      const airShelf = ctx.createBiquadFilter();
      airShelf.type = 'highshelf';
      airShelf.frequency.value = 7500;
      airShelf.gain.value = -1.5;

      const presence = ctx.createBiquadFilter();
      presence.type = 'peaking';
      presence.frequency.value = 2600;
      presence.Q.value = 0.85;
      presence.gain.value = 1.8;

      const glue = ctx.createDynamicsCompressor();
      glue.threshold.value = -14;
      glue.knee.value = 12;
      glue.ratio.value = 2.8;
      glue.attack.value = 0.004;
      glue.release.value = 0.14;

      const limiter = ctx.createDynamicsCompressor();
      limiter.threshold.value = -1.6;
      limiter.knee.value = 2;
      limiter.ratio.value = 20;
      limiter.attack.value = 0.001;
      limiter.release.value = 0.055;

      const softClip = ctx.createWaveShaper();
      softClip.curve = makeSoftClipCurve(1.2);
      softClip.oversample = '2x';

      masterGain = ctx.createGain();
      masterGain.gain.value = 0.94;

      analyser = ctx.createAnalyser();
      analyser.fftSize = 1024;

      sfxBus = ctx.createGain();
      sfxBus.gain.value = 1.0;

      uiBus = ctx.createGain();
      uiBus.gain.value = 0.82;

      fanfareBus = ctx.createGain();
      fanfareBus.gain.value = 0.92;

      sfxBus.connect(presence);
      uiBus.connect(presence);
      fanfareBus.connect(presence);

      presence.connect(airShelf);
      airShelf.connect(glue);
      glue.connect(limiter);
      limiter.connect(softClip);
      softClip.connect(masterGain);
      masterGain.connect(analyser);
      analyser.connect(ctx.destination);

      noiseBuffers = buildNoiseBuffers(ctx);
    }
    if (ctx.state === 'suspended') {
      ctx.resume().catch(() => {});
    }
    return ctx;
  }

  function pickVariation(cueId) {
    const prev = lastVariationIdx[cueId];
    let idx = Math.floor(Math.random() * VARIATIONS.length);
    if (idx === prev) idx = (idx + 1 + Math.floor(Math.random() * (VARIATIONS.length - 1))) % VARIATIONS.length;
    lastVariationIdx[cueId] = idx;
    return VARIATIONS[idx];
  }

  function pruneVoices(now) {
    activeVoices = activeVoices.filter(v => v.endTime > now + 0.005);
  }

  function registerVoice(gainNode, endTime, groupKey, priority) {
    const now = ctx.currentTime;
    pruneVoices(now);

    // Gentle choke for rapid same-group repeats (e.g., fast walking or undo hold)
    if (groupKey && cueActiveGroup[groupKey]) {
      const prev = cueActiveGroup[groupKey];
      if (prev.endTime > now + 0.02) {
        try {
          prev.gain.gain.cancelScheduledValues(now);
          prev.gain.gain.setValueAtTime(Math.max(0.0001, prev.gain.gain.value), now);
          prev.gain.gain.exponentialRampToValueAtTime(0.0001, now + 0.016);
          prev.endTime = now + 0.018;
        } catch (_) {}
      }
    }

    // Enforce voice cap by gently stealing the lowest-priority oldest voice
    while (activeVoices.length >= MAX_VOICES) {
      let stealIdx = 0;
      for (let i = 1; i < activeVoices.length; i++) {
        if (activeVoices[i].priority < activeVoices[stealIdx].priority) {
          stealIdx = i;
        }
      }
      const victim = activeVoices.splice(stealIdx, 1)[0];
      try {
        victim.gain.gain.cancelScheduledValues(now);
        victim.gain.gain.setValueAtTime(Math.max(0.0001, victim.gain.gain.value), now);
        victim.gain.gain.exponentialRampToValueAtTime(0.0001, now + 0.012);
      } catch (_) {}
    }

    const entry = { gain: gainNode, endTime, priority: priority || 1 };
    activeVoices.push(entry);
    if (groupKey) cueActiveGroup[groupKey] = entry;
  }

  // Helper: pitched tone with filter and smooth non-clicking envelope
  function addTone(dest, opts) {
    const t0 = opts.t;
    const dur = opts.dur;
    const osc = ctx.createOscillator();
    osc.type = opts.type || 'sine';
    osc.frequency.setValueAtTime(Math.max(24, opts.f0), t0);
    if (opts.f1 && opts.f1 !== opts.f0) {
      osc.frequency.exponentialRampToValueAtTime(Math.max(24, opts.f1), t0 + (opts.fDur || dur));
    }

    let tail = osc;
    if (opts.lp) {
      const flt = ctx.createBiquadFilter();
      flt.type = 'lowpass';
      flt.frequency.setValueAtTime(opts.lp, t0);
      if (opts.lpEnd) flt.frequency.exponentialRampToValueAtTime(Math.max(80, opts.lpEnd), t0 + dur);
      flt.Q.value = opts.q || 0.9;
      tail.connect(flt);
      tail = flt;
    }

    const g = ctx.createGain();
    const atk = opts.atk || 0.003;
    const peak = Math.max(0.0002, opts.vol || 0.12);
    g.gain.setValueAtTime(0.0001, t0);
    g.gain.linearRampToValueAtTime(peak, t0 + atk);
    if (opts.hold) {
      g.gain.setValueAtTime(peak, t0 + atk + opts.hold);
    }
    g.gain.exponentialRampToValueAtTime(0.0001, t0 + dur);

    tail.connect(g);
    g.connect(dest);
    osc.start(t0);
    osc.stop(t0 + dur + 0.015);
  }

  // Helper: filtered noise burst (wood/stone friction, paper brush, gravel crack)
  function addNoise(dest, opts) {
    const t0 = opts.t;
    const dur = opts.dur;
    const src = ctx.createBufferSource();
    src.buffer = noiseBuffers[opts.color || 'pink'];
    const maxOffset = Math.max(0.01, src.buffer.duration - dur - 0.05);
    const offset = Math.random() * maxOffset;

    const flt = ctx.createBiquadFilter();
    flt.type = opts.filter || 'bandpass';
    flt.frequency.setValueAtTime(opts.f0 || 1000, t0);
    if (opts.f1 && opts.f1 !== opts.f0) {
      flt.frequency.exponentialRampToValueAtTime(Math.max(60, opts.f1), t0 + dur);
    }
    flt.Q.value = opts.q || 1.2;

    const g = ctx.createGain();
    const atk = opts.atk || 0.004;
    const peak = Math.max(0.0002, opts.vol || 0.08);
    g.gain.setValueAtTime(0.0001, t0);
    g.gain.linearRampToValueAtTime(peak, t0 + atk);
    g.gain.exponentialRampToValueAtTime(0.0001, t0 + dur);

    src.connect(flt);
    flt.connect(g);
    g.connect(dest);
    src.start(t0, offset, dur + 0.02);
  }

  // Helper: rigid-body fixed-pitch modal shard click (zero synthetic pitch sweep)
  function addShardPing(dest, freq, t0, dur, vol, ratios) {
    (ratios || [[1, 1, 1], [1.62, 0.45, 0.5]]).forEach(([r, a, dm]) => {
      const f = freq * r;
      if (f > 11500) return;
      addTone(dest, { t: t0, dur: dur * dm, type: 'sine', f0: f, vol: vol * a, atk: 0.0005 });
    });
  }

  // =========================================================================
  // LEGACY SOUND ENGINE BACKUP (Exact original index.html playSwitchSound v1)
  // =========================================================================
  function playLegacy(type, pitchScale) {
    const ac = ensureContext();
    if (!ac) return;
    const now = ac.currentTime;
    const pScale = pitchScale || 1;

    // Map new semantic cue names back to original legacy types for A/B listening
    const alias = {
      move: 'latch',
      wallCharge: 'thud',
      wallDischarge: 'thud',
      cratePush: 'latch',
      heavyPush: 'rebound',
      heavyBlocked: 'thud',
      crackBreak: 'crumble',
      invertTile: 'resetTile',
      collapse: 'crumble',
      undo: 'uiClick',
      restart: 'uiClick',
      stageSelect: 'uiClick',
      hintOn: 'uiClick',
      hintOff: 'uiClick',
      clearNormal: 'win',
      clearPar: 'win',
      chapterClear: 'unlock'
    };
    const legacyType = alias[type] || type;

    if (legacyType === 'win') {
      [523.25, 659.25, 783.99].forEach((freq, i) => {
        const o = ac.createOscillator();
        const g = ac.createGain();
        o.type = 'sine';
        o.frequency.setValueAtTime(freq, now + i * 0.07);
        g.gain.setValueAtTime(0.09, now + i * 0.07);
        g.gain.exponentialRampToValueAtTime(0.001, now + i * 0.07 + 0.28);
        o.connect(g);
        g.connect(ac.destination);
        o.start(now + i * 0.07);
        o.stop(now + i * 0.07 + 0.3);
      });
      return;
    }

    const osc = ac.createOscillator();
    const gain = ac.createGain();
    osc.connect(gain);
    gain.connect(ac.destination);

    if (legacyType === 'uiClick') {
      const ps = type === 'undo' ? 0.92 : pScale;
      osc.type = 'triangle';
      osc.frequency.setValueAtTime(165 * ps, now);
      osc.frequency.exponentialRampToValueAtTime(78 * ps, now + 0.032);
      gain.gain.setValueAtTime(0.11, now);
      gain.gain.exponentialRampToValueAtTime(0.001, now + 0.036);
      osc.start(now);
      osc.stop(now + 0.04);
    } else if (legacyType === 'unlock') {
      osc.type = 'triangle';
      osc.frequency.setValueAtTime(140, now);
      osc.frequency.exponentialRampToValueAtTime(340, now + 0.14);
      gain.gain.setValueAtTime(0.16, now);
      gain.gain.exponentialRampToValueAtTime(0.001, now + 0.16);
      osc.start(now);
      osc.stop(now + 0.17);
    } else if (legacyType === 'latch') {
      osc.type = 'triangle';
      osc.frequency.setValueAtTime(210, now);
      osc.frequency.exponentialRampToValueAtTime(95, now + 0.045);
      gain.gain.setValueAtTime(0.14, now);
      gain.gain.exponentialRampToValueAtTime(0.001, now + 0.05);
      osc.start(now);
      osc.stop(now + 0.055);
    } else if (legacyType === 'rebound') {
      osc.type = 'sine';
      osc.frequency.setValueAtTime(180, now);
      osc.frequency.exponentialRampToValueAtTime(460, now + 0.065);
      gain.gain.setValueAtTime(0.16, now);
      gain.gain.exponentialRampToValueAtTime(0.001, now + 0.07);
      osc.start(now);
      osc.stop(now + 0.075);
    } else if (legacyType === 'thud') {
      osc.type = 'sine';
      osc.frequency.setValueAtTime(115, now);
      osc.frequency.exponentialRampToValueAtTime(44, now + 0.075);
      gain.gain.setValueAtTime(0.22, now);
      gain.gain.exponentialRampToValueAtTime(0.001, now + 0.08);
      osc.start(now);
      osc.stop(now + 0.085);
    } else if (legacyType === 'rotate') {
      osc.type = 'triangle';
      osc.frequency.setValueAtTime(320, now);
      osc.frequency.exponentialRampToValueAtTime(520, now + 0.06);
      gain.gain.setValueAtTime(0.11, now);
      gain.gain.exponentialRampToValueAtTime(0.001, now + 0.065);
      osc.start(now);
      osc.stop(now + 0.07);
    } else if (legacyType === 'resetTile') {
      osc.type = 'sine';
      osc.frequency.setValueAtTime(460, now);
      osc.frequency.exponentialRampToValueAtTime(190, now + 0.075);
      gain.gain.setValueAtTime(0.13, now);
      gain.gain.exponentialRampToValueAtTime(0.001, now + 0.08);
      osc.start(now);
      osc.stop(now + 0.085);
    } else if (legacyType === 'crumble') {
      osc.type = 'sawtooth';
      osc.frequency.setValueAtTime(150, now);
      osc.frequency.exponentialRampToValueAtTime(52, now + 0.09);
      gain.gain.setValueAtTime(0.14, now);
      gain.gain.exponentialRampToValueAtTime(0.001, now + 0.095);
      osc.start(now);
      osc.stop(now + 0.1);
    }
  }

  // =========================================================================
  // NEW ANALOG-TACTILE SOUND ENGINE (V2)
  // =========================================================================
  function playV2(rawType, opts) {
    const ac = ensureContext();
    if (!ac) return;

    // Normalize legacy callers if any
    const legacyToV2 = {
      latch: 'move',
      thud: 'wallCharge',
      crumble: 'crackBreak',
      win: 'clearNormal',
      unlock: 'chapterClear'
    };
    const type = legacyToV2[rawType] || rawType;
    const now = ac.currentTime;

    const cd = COOLDOWN_SEC[type] || 0.025;
    if (lastCueTime[type] && now - lastCueTime[type] < cd) return;
    lastCueTime[type] = now;

    const v = pickVariation(type);
    const pScale = (opts && opts.pitchScale ? opts.pitchScale : 1) * v.p;
    const fScale = v.f;
    const gScale = v.g;

    const voiceGain = ac.createGain();
    voiceGain.gain.value = gScale;

    let bus = sfxBus;
    let durTotal = 0.12;
    let groupKey = null;
    let priority = 2;

    if (type === 'uiClick' || type === 'stageSelect' || type === 'hintOn' || type === 'hintOff') {
      bus = uiBus;
      priority = 1;
    } else if (type === 'clearNormal' || type === 'clearPar' || type === 'chapterClear') {
      bus = fanfareBus;
      priority = 4;
    }

    voiceGain.connect(bus);

    switch (type) {
      // 1. 일반 이동 (장전): 선명한 세라믹/목재 택타일 탭 + 경쾌한 래치 틱
      case 'move': {
        durTotal = 0.068;
        groupKey = 'step';
        addTone(voiceGain, { t: now, dur: 0.044, type: 'triangle', f0: 255 * pScale, f1: 128 * pScale, lp: 2400 * fScale, vol: 0.155, atk: 0.0008 });
        addTone(voiceGain, { t: now, dur: 0.022, type: 'sine', f0: 760 * pScale, f1: 520 * pScale, vol: 0.068, atk: 0.0008 });
        addNoise(voiceGain, { t: now, dur: 0.010, color: 'white', filter: 'bandpass', f0: 2700 * fScale, f1: 1500 * fScale, q: 1.6, vol: 0.088, atk: 0.0005 });
        break;
      }

      // 2a. 벽 충돌 + 충전: 단단한 돌벽 충격 + 선명한 접촉 스냅 + 탄성 압축 상승 공명
      case 'wallCharge': {
        durTotal = 0.105;
        groupKey = 'step';
        addTone(voiceGain, { t: now, dur: 0.074, type: 'sine', f0: 148 * pScale, f1: 54 * pScale, vol: 0.22, atk: 0.0008 });
        addTone(voiceGain, { t: now, dur: 0.036, type: 'triangle', f0: 310 * pScale, f1: 140 * pScale, lp: 1800 * fScale, vol: 0.11, atk: 0.0008 });
        addNoise(voiceGain, { t: now, dur: 0.014, color: 'white', filter: 'bandpass', f0: 1850 * fScale, f1: 720, q: 1.2, vol: 0.11, atk: 0.0006 });
        // 탄성 충전 시그니처: 선명한 상승 공명
        addTone(voiceGain, { t: now + 0.012, dur: 0.055, type: 'triangle', f0: 320 * pScale, f1: 520 * pScale, lp: 2800 * fScale, vol: 0.085, atk: 0.002 });
        break;
      }

      // 2b. 벽 충돌 + 방전(해제): 돌벽 충격 + 장전이 풀리는 선명한 하강 공명
      case 'wallDischarge': {
        durTotal = 0.105;
        groupKey = 'step';
        addTone(voiceGain, { t: now, dur: 0.074, type: 'sine', f0: 138 * pScale, f1: 50 * pScale, vol: 0.21, atk: 0.0008 });
        addNoise(voiceGain, { t: now, dur: 0.014, color: 'white', filter: 'bandpass', f0: 1600 * fScale, f1: 600, q: 1.2, vol: 0.10, atk: 0.0006 });
        addTone(voiceGain, { t: now + 0.010, dur: 0.056, type: 'triangle', f0: 385 * pScale, f1: 195 * pScale, lp: 2400 * fScale, vol: 0.095, atk: 0.002 });
        break;
      }

      // 3. 반동 이동: 탄성 해제 팝 + 선명한 상승 공명 + 경쾌한 공기 흐름 + 착지 탭
      case 'rebound': {
        durTotal = 0.11;
        groupKey = 'step';
        addTone(voiceGain, { t: now, dur: 0.068, type: 'sine', f0: 225 * pScale, f1: 540 * pScale, vol: 0.15, atk: 0.001 });
        addTone(voiceGain, { t: now, dur: 0.048, type: 'triangle', f0: 450 * pScale, f1: 880 * pScale, lp: 3800 * fScale, vol: 0.072, atk: 0.001 });
        addNoise(voiceGain, { t: now, dur: 0.036, color: 'white', filter: 'bandpass', f0: 1900 * fScale, f1: 3800 * fScale, q: 1.5, vol: 0.068, atk: 0.002 });
        addTone(voiceGain, { t: now + 0.030, dur: 0.036, type: 'triangle', f0: 245 * pScale, f1: 132 * pScale, lp: 2100, vol: 0.088, atk: 0.001 });
        break;
      }

      // 4. 일반 상자 이동 (□): 나무 접촉 클릭 + 선명한 목재 슬라이드 + 똑 떨어지는 정지
      case 'cratePush': {
        durTotal = 0.135;
        groupKey = 'crate';
        const isReb = !!(opts && opts.rebound);
        if (isReb) {
          addTone(voiceGain, { t: now, dur: 0.048, type: 'sine', f0: 240 * pScale, f1: 500 * pScale, vol: 0.09, atk: 0.001 });
        }
        // 접촉 목재 클릭
        addNoise(voiceGain, { t: now, dur: 0.010, color: 'white', filter: 'bandpass', f0: 2200 * fScale, q: 1.6, vol: 0.095, atk: 0.0006 });
        // 목재 마찰 슬라이드
        addNoise(voiceGain, { t: now + 0.004, dur: 0.072, color: 'pink', filter: 'bandpass', f0: 1180 * fScale, f1: 520 * fScale, q: 1.2, vol: 0.135, atk: 0.003 });
        addTone(voiceGain, { t: now, dur: 0.055, type: 'triangle', f0: 295 * pScale, f1: 178 * pScale, lp: 2000 * fScale, vol: 0.115, atk: 0.001 });
        // 정지 목재 클랙
        addTone(voiceGain, { t: now + 0.050, dur: 0.038, type: 'triangle', f0: 280 * pScale, f1: 142 * pScale, lp: 1900, vol: 0.105, atk: 0.001 });
        addNoise(voiceGain, { t: now + 0.050, dur: 0.009, color: 'white', filter: 'bandpass', f0: 1750 * fScale, q: 1.8, vol: 0.068, atk: 0.0006 });
        break;
      }

      // 5a. 반동 상자 이동 (■): 깊은 저역 무게감 + 선명한 철제/현무암 모서리 어택 + 묵직한 정지
      case 'heavyPush': {
        durTotal = 0.185;
        groupKey = 'crate';
        addTone(voiceGain, { t: now, dur: 0.058, type: 'sine', f0: 205 * pScale, f1: 420 * pScale, vol: 0.10, atk: 0.001 });
        addTone(voiceGain, { t: now, dur: 0.105, type: 'sine', f0: 108 * pScale, f1: 48 * pScale, vol: 0.22, atk: 0.001 });
        // 선명한 금속/석재 접촉 어택
        addNoise(voiceGain, { t: now, dur: 0.012, color: 'white', filter: 'bandpass', f0: 1550 * fScale, q: 1.5, vol: 0.11, atk: 0.0006 });
        addNoise(voiceGain, { t: now + 0.008, dur: 0.105, color: 'pink', filter: 'bandpass', f0: 560 * fScale, f1: 240 * fScale, q: 1.1, vol: 0.15, atk: 0.005 });
        // 철제/현무암 공명
        addTone(voiceGain, { t: now + 0.003, dur: 0.082, type: 'triangle', f0: 220 * pScale, f1: 195 * pScale, lp: 1850 * fScale, vol: 0.085, atk: 0.001 });
        addTone(voiceGain, { t: now + 0.003, dur: 0.068, type: 'sine', f0: 418 * pScale, f1: 382 * pScale, vol: 0.052, atk: 0.001 });
        // 중량감 정지 쿵 + 모서리 틱
        addTone(voiceGain, { t: now + 0.072, dur: 0.068, type: 'sine', f0: 118 * pScale, f1: 48 * pScale, vol: 0.155, atk: 0.001 });
        addNoise(voiceGain, { t: now + 0.072, dur: 0.011, color: 'white', filter: 'bandpass', f0: 1350 * fScale, q: 1.4, vol: 0.07, atk: 0.0006 });
        break;
      }

      // 5b. 반동 상자 막힘 (■ 일반 이동 충돌): 묵직하고 또렷한 철제/석재 '텅!'
      case 'heavyBlocked': {
        durTotal = 0.135;
        groupKey = 'step';
        addTone(voiceGain, { t: now, dur: 0.088, type: 'sine', f0: 112 * pScale, f1: 46 * pScale, vol: 0.22, atk: 0.0008 });
        addTone(voiceGain, { t: now, dur: 0.072, type: 'triangle', f0: 235 * pScale, f1: 215 * pScale, lp: 1950, vol: 0.095, atk: 0.0008 });
        addTone(voiceGain, { t: now, dur: 0.058, type: 'sine', f0: 465 * pScale, f1: 438 * pScale, vol: 0.058, atk: 0.0008 });
        addNoise(voiceGain, { t: now, dur: 0.014, color: 'white', filter: 'bandpass', f0: 1450 * fScale, q: 1.5, vol: 0.11, atk: 0.0005 });
        break;
      }

      // 6. 파쇄벽 파괴 (▤): 건조한 벽돌·석회석 파열 (B1) — 단단한 충격 + 3연 균열 스냅 + 돌조각 낙하
      case 'crackBreak': {
        durTotal = 0.20;
        priority = 3;
        const j = () => 0.97 + Math.random() * 0.06;
        addTone(voiceGain, { t: now, dur: 0.062, type: 'sine', f0: 148 * pScale * j(), f1: 52, vol: 0.22, atk: 0.0006 });
        addNoise(voiceGain, { t: now, dur: 0.012, color: 'white', filter: 'bandpass', f0: 2100 * fScale * j(), q: 1.5, vol: 0.18, atk: 0.0003 });
        addNoise(voiceGain, { t: now + 0.011, dur: 0.022, color: 'crackle', filter: 'bandpass', f0: 1500 * fScale * j(), f1: 720, q: 1.1, vol: 0.20, atk: 0.0004 });
        addNoise(voiceGain, { t: now + 0.034, dur: 0.028, color: 'crackle', filter: 'bandpass', f0: 1150 * fScale * j(), f1: 480, q: 1.3, vol: 0.14, atk: 0.0005 });
        // 건조한 석재 파편 2개 낙하 (스윕 없는 고정 비배음)
        addShardPing(voiceGain, 620 * pScale * j(), now + 0.052, 0.024, 0.07, [[1, 1, 1], [1.62, 0.45, 0.5]]);
        addNoise(voiceGain, { t: now + 0.052, dur: 0.008, color: 'white', filter: 'bandpass', f0: 1950 * fScale * j(), q: 2.0, vol: 0.075, atk: 0.0004 });
        addShardPing(voiceGain, 490 * pScale * j(), now + 0.088, 0.020, 0.05, [[1, 1, 1], [1.78, 0.4, 0.45]]);
        addNoise(voiceGain, { t: now + 0.088, dur: 0.007, color: 'white', filter: 'bandpass', f0: 1550 * fScale * j(), q: 2.2, vol: 0.055, atk: 0.0004 });
        break;
      }

      // 7. 회전판 작동 (↻): 정밀 시계 태엽 3연 클릭 + 맑은 90° 5도 상승 톤
      case 'rotate': {
        durTotal = 0.165;
        priority = 3;
        [0, 0.022, 0.044].forEach((dt, idx) => {
          const fClick = (2300 + idx * 520) * fScale;
          addNoise(voiceGain, { t: now + dt, dur: 0.008, color: 'white', filter: 'bandpass', f0: fClick, q: 2.8, vol: 0.082 - idx * 0.008, atk: 0.0005 });
          addTone(voiceGain, { t: now + dt, dur: 0.016, type: 'triangle', f0: (640 + idx * 140) * pScale, f1: (440 + idx * 90) * pScale, lp: 3200, vol: 0.052, atk: 0.0006 });
        });
        addTone(voiceGain, { t: now + 0.006, dur: 0.11, type: 'triangle', f0: 329.63 * pScale, f1: 493.88 * pScale, lp: 3200 * fScale, vol: 0.11, atk: 0.003 });
        addTone(voiceGain, { t: now + 0.012, dur: 0.095, type: 'sine', f0: 659.25 * pScale, f1: 987.77 * pScale, vol: 0.048, atk: 0.003 });
        break;
      }

      // 8. 초기화판 작동 (◇): 맑은 유리/세라믹 하강 차임 (A5 -> E5 -> A4) + 크리스프 방전
      case 'resetTile': {
        durTotal = 0.27;
        priority = 3;
        const notes = [880.0, 659.25, 440.0];
        notes.forEach((freq, i) => {
          const dt = i * 0.042;
          addTone(voiceGain, { t: now + dt, dur: 0.14, type: 'sine', f0: freq * pScale, vol: 0.095 - i * 0.01, atk: 0.0012 });
          addTone(voiceGain, { t: now + dt, dur: 0.075, type: 'triangle', f0: freq * 2 * pScale, lp: 5200, vol: 0.036, atk: 0.001 });
          addTone(voiceGain, { t: now + dt, dur: 0.032, type: 'sine', f0: freq * 3 * pScale, vol: 0.016, atk: 0.0008 });
        });
        addNoise(voiceGain, { t: now, dur: 0.075, color: 'white', filter: 'bandpass', f0: 3200 * fScale, f1: 1200 * fScale, q: 1.5, vol: 0.048, atk: 0.003 });
        break;
      }

      // 9. 반전판 작동 (◐): 또렷한 자기 접점 스냅 + 밝은 극성 교차 듀얼 톤
      case 'invertTile': {
        durTotal = 0.23;
        priority = 3;
        addNoise(voiceGain, { t: now, dur: 0.010, color: 'white', filter: 'bandpass', f0: 3100 * fScale, q: 2.2, vol: 0.092, atk: 0.0005 });
        addTone(voiceGain, { t: now + 0.004, dur: 0.135, type: 'triangle', f0: 293.66 * pScale, f1: 440.0 * pScale, lp: 3600 * fScale, vol: 0.105, atk: 0.002 });
        addTone(voiceGain, { t: now + 0.004, dur: 0.135, type: 'triangle', f0: 587.33 * pScale, f1: 369.99 * pScale, lp: 3800 * fScale, vol: 0.095, atk: 0.002 });
        addTone(voiceGain, { t: now + 0.058, dur: 0.12, type: 'sine', f0: 739.99 * pScale, vol: 0.055, atk: 0.002 });
        break;
      }

      // 10. 붕괴 기믹 (░): 선명한 자갈 무너짐 -> 돌벽이 딱 굳어 닫히는 2단계 타격
      case 'collapse': {
        durTotal = 0.22;
        priority = 3;
        addNoise(voiceGain, { t: now + 0.010, dur: 0.062, color: 'grain', filter: 'bandpass', f0: 2150 * fScale, f1: 920 * fScale, q: 1.3, vol: 0.125, atk: 0.0015 });
        addTone(voiceGain, { t: now + 0.014, dur: 0.048, type: 'triangle', f0: 360 * pScale, f1: 165 * pScale, lp: 2100, vol: 0.072, atk: 0.001 });
        // 2단계: 돌벽이 단단히 굳어 잠김
        addTone(voiceGain, { t: now + 0.056, dur: 0.105, type: 'sine', f0: 158 * pScale, f1: 58 * pScale, vol: 0.19, atk: 0.001 });
        addTone(voiceGain, { t: now + 0.056, dur: 0.058, type: 'triangle', f0: 410 * pScale, f1: 280 * pScale, lp: 2400, vol: 0.08, atk: 0.001 });
        addNoise(voiceGain, { t: now + 0.056, dur: 0.016, color: 'white', filter: 'bandpass', f0: 1650 * fScale, f1: 620, q: 1.3, vol: 0.105, atk: 0.0006 });
        break;
      }

      // 11a. 되돌리기 (Undo): 산뜻하고 가벼운 역방향 틱
      case 'undo': {
        durTotal = 0.06;
        groupKey = 'undo';
        const chain = Math.min(8, (opts && opts.chain) || 0);
        const drop = Math.pow(0.985, chain);
        addTone(voiceGain, { t: now, dur: 0.038, type: 'triangle', f0: 360 * pScale * drop, f1: 215 * pScale * drop, lp: 2600 * fScale, vol: 0.098, atk: 0.0008 });
        addNoise(voiceGain, { t: now, dur: 0.009, color: 'white', filter: 'bandpass', f0: 2400 * fScale, f1: 1300 * fScale, q: 1.7, vol: 0.052, atk: 0.0006 });
        break;
      }

      // 11b. 재시작 (Reset): 깔끔한 보드 스윕 + 산뜻한 2음 정돈
      case 'restart': {
        durTotal = 0.18;
        groupKey = 'undo';
        addNoise(voiceGain, { t: now, dur: 0.075, color: 'white', filter: 'bandpass', f0: 2400 * fScale, f1: 950 * fScale, q: 1.2, vol: 0.068, atk: 0.003 });
        addTone(voiceGain, { t: now + 0.012, dur: 0.058, type: 'triangle', f0: 392.0 * pScale, f1: 329.63 * pScale, lp: 2800, vol: 0.095, atk: 0.0015 });
        addTone(voiceGain, { t: now + 0.056, dur: 0.078, type: 'triangle', f0: 293.66 * pScale, f1: 220.0 * pScale, lp: 2400, vol: 0.10, atk: 0.0015 });
        break;
      }

      // 12a. 스테이지 선택: 명료한 2층 세라믹/목재 탭 + 맑은 D5 공명
      case 'stageSelect': {
        durTotal = 0.095;
        groupKey = 'ui';
        addTone(voiceGain, { t: now, dur: 0.048, type: 'triangle', f0: 330 * pScale, f1: 185 * pScale, lp: 2800 * fScale, vol: 0.12, atk: 0.0008 });
        addTone(voiceGain, { t: now + 0.010, dur: 0.068, type: 'sine', f0: 587.33 * pScale, vol: 0.072, atk: 0.0012 });
        addNoise(voiceGain, { t: now, dur: 0.008, color: 'white', filter: 'bandpass', f0: 2900 * fScale, q: 1.7, vol: 0.072, atk: 0.0005 });
        break;
      }

      // 12b. 일반 UI 조작: 경쾌하고 깔끔한 미니멀 클릭
      case 'uiClick': {
        durTotal = 0.048;
        groupKey = 'ui';
        addTone(voiceGain, { t: now, dur: 0.030, type: 'triangle', f0: 310 * pScale, f1: 155 * pScale, lp: 2800 * fScale, vol: 0.105, atk: 0.0008 });
        addNoise(voiceGain, { t: now, dur: 0.007, color: 'white', filter: 'bandpass', f0: 2850 * fScale, q: 1.9, vol: 0.065, atk: 0.0005 });
        break;
      }

      // 13. 일반 클리어: 기존 V1 원형 그대로 (맑은 순수 사인 C5 -> E5 -> G5)
      case 'clearNormal': {
        durTotal = 0.46;
        [523.25, 659.25, 783.99].forEach((freq, i) => {
          addTone(voiceGain, { t: now + i * 0.07, dur: 0.28, type: 'sine', f0: freq, vol: 0.095, atk: 0.002 });
        });
        break;
      }

      // 14. 최단수(PAR) 클리어: 기존 V1 클리어 강화 (C5 -> E5 -> G5 -> 옥타브 C6 해결 + 맑은 여운)
      case 'clearPar': {
        durTotal = 0.68;
        [
          [523.25, 0.00, 0.28, 0.095],
          [659.25, 0.065, 0.30, 0.098],
          [783.99, 0.13, 0.34, 0.102],
          [1046.50, 0.195, 0.44, 0.120]
        ].forEach(([freq, dt, dur, vol]) => {
          addTone(voiceGain, { t: now + dt, dur, type: 'sine', f0: freq, vol, atk: 0.002 });
        });
        // 마지막 C6에 은은한 화음 지지(E5)와 맑은 고역 반짝임(C7)
        addTone(voiceGain, { t: now + 0.195, dur: 0.40, type: 'sine', f0: 659.25, vol: 0.045, atk: 0.004 });
        addTone(voiceGain, { t: now + 0.20, dur: 0.26, type: 'sine', f0: 2093.0, vol: 0.026, atk: 0.003 });
        break;
      }

      // 15. 챕터 클리어 / 해금: V1 순수 사인 패밀리 완성 확장 (C5 -> E5 -> G5 -> C6 -> E6 + C4·G4 지지)
      case 'chapterClear': {
        durTotal = 0.96;
        [
          [523.25, 0.00, 0.32, 0.095],
          [659.25, 0.065, 0.34, 0.098],
          [783.99, 0.13, 0.38, 0.102],
          [1046.50, 0.20, 0.50, 0.115],
          [1318.51, 0.28, 0.62, 0.125]
        ].forEach(([freq, dt, dur, vol]) => {
          addTone(voiceGain, { t: now + dt, dur, type: 'sine', f0: freq, vol, atk: 0.002 });
        });
        // 마무리 따뜻한 순수 사인 화음 지지 (C4 + G4)
        addTone(voiceGain, { t: now + 0.20, dur: 0.68, type: 'sine', f0: 261.63, vol: 0.078, atk: 0.008 });
        addTone(voiceGain, { t: now + 0.28, dur: 0.60, type: 'sine', f0: 392.0, vol: 0.055, atk: 0.006 });
        addTone(voiceGain, { t: now + 0.285, dur: 0.34, type: 'sine', f0: 2093.0, vol: 0.024, atk: 0.003 });
        break;
      }

      // 16a. 힌트 활성화: 산뜻한 종이 플릭 + 맑은 상승 5도 벨 (A5 -> E6)
      case 'hintOn': {
        durTotal = 0.22;
        groupKey = 'hint';
        addNoise(voiceGain, { t: now, dur: 0.042, color: 'white', filter: 'bandpass', f0: 2600 * fScale, f1: 4000 * fScale, q: 1.4, vol: 0.044, atk: 0.002 });
        addTone(voiceGain, { t: now + 0.008, dur: 0.13, type: 'sine', f0: 587.33 * pScale, vol: 0.078, atk: 0.0015 });
        addTone(voiceGain, { t: now + 0.050, dur: 0.15, type: 'sine', f0: 880.0 * pScale, vol: 0.088, atk: 0.0015 });
        addTone(voiceGain, { t: now + 0.050, dur: 0.06, type: 'triangle', f0: 1760.0 * pScale, lp: 4600, vol: 0.022, atk: 0.001 });
        break;
      }

      // 16b. 힌트 비활성화: 산뜻하게 접는 짧은 하강 벨 (E5 -> A4)
      case 'hintOff': {
        durTotal = 0.125;
        groupKey = 'hint';
        addNoise(voiceGain, { t: now, dur: 0.028, color: 'white', filter: 'bandpass', f0: 2800 * fScale, f1: 1400 * fScale, q: 1.5, vol: 0.036, atk: 0.0015 });
        addTone(voiceGain, { t: now, dur: 0.068, type: 'sine', f0: 739.99 * pScale, f1: 493.88 * pScale, vol: 0.065, atk: 0.0012 });
        break;
      }

      default: {
        // Safe fallback
        durTotal = 0.05;
        addTone(voiceGain, { t: now, dur: 0.036, type: 'triangle', f0: 220 * pScale, f1: 120 * pScale, lp: 1000, vol: 0.09, atk: 0.002 });
        break;
      }
    }

    registerVoice(voiceGain, now + durTotal + 0.02, groupKey, priority);
  }

  function play(type, optsOrPitch) {
    const opts = typeof optsOrPitch === 'number' ? { pitchScale: optsOrPitch } : (optsOrPitch || {});
    try {
      if (mode === 'legacy') {
        playLegacy(type, opts.pitchScale || 1);
      } else {
        playV2(type, opts);
      }
    } catch (_) {}
  }

  function setMode(nextMode) {
    if (nextMode !== 'v2' && nextMode !== 'legacy') return mode;
    mode = nextMode;
    try {
      localStorage.setItem(MODE_STORAGE_KEY, mode);
    } catch (_) {}
    return mode;
  }

  function getMode() {
    return mode;
  }

  function getContext() {
    return ctx;
  }

  function unlock() {
    ensureContext();
  }

  function getPeakLevel() {
    if (!analyser) return 0;
    const buf = new Float32Array(analyser.fftSize);
    analyser.getFloatTimeDomainData(buf);
    let peak = 0;
    for (let i = 0; i < buf.length; i++) {
      const a = Math.abs(buf[i]);
      if (a > peak) peak = a;
    }
    return peak;
  }

  function getVoiceCount() {
    if (!ctx) return 0;
    pruneVoices(ctx.currentTime);
    return activeVoices.length;
  }

  // Resume cleanly on return from background tab (mobile Safari / Chrome)
  if (typeof document !== 'undefined') {
    document.addEventListener('visibilitychange', () => {
      if (!document.hidden && ctx && ctx.state === 'suspended') {
        if (!global.ReboundOpenGame?.muted && !global.ReboundOpenGame?.paused) {
          ctx.resume().catch(() => {});
        }
      }
    });
  }

  global.ReboundAudio = {
    play,
    playV2,
    playLegacy,
    getMode,
    setMode,
    getContext,
    unlock,
    getPeakLevel,
    getVoiceCount,
    CATALOG
  };
})(typeof window !== 'undefined' ? window : globalThis);
