// 音（Web Audio API で作る。音声ファイルは使わない）
// 鳴らす入口は Sound.play(名前, {delay, round, ...}) の1か所だけ。
// あとで音声ファイルに差し替えるときは、下の SOUND_FILES に URL を書けば、その名前の音はファイルで鳴る。
"use strict";

(() => {
  // ---- 音量・高さ・響き（あとで調整） ----
  const CONF = {
    MASTER: 0.8,                 // 全体の音量
    SFX: 0.7,                    // 効果音の音量
    BGM: 0.2,                    // BGM の音量
    BGM_FADE_IN: 6,              // BGM のフェードイン（秒）
    BGM_CUTOFF: 1600,            // BGM のこもり具合（ローパスの周波数）
    CHORD_SEC: 10,               // 和音が移り変わる間隔（秒）
    CHORD_FADE: 4,               // 和音の重なり（立ち上がり・消え際、秒）
    NOTE_GAP: [3, 8],            // ペンタトニックの音がときどき鳴る間隔（秒、最小〜最大）
    NOTE_VOL: 0.07,              // その音の音量
    NOTE_REVERB: 5,              // その音の響き（秒）

    DROP: { freq: 480, rise: 2.4, riseSec: 0.04, decay: 0.18, vol: 0.55, reverb: 1.8, wet: 0.35 },   // 人形に触れた「ぽちゃん」
    RING: { pitchStep: 0.84, reverbBase: 2.2, reverbStep: 1.3, wet: 0.5 },  // 輪が広がる：周ごとに pitchStep 倍の高さ、響きは base + step×周
    POP:  { freq: 760, rise: 1.6, riseSec: 0.025, decay: 0.08, vol: 0.28, reverb: 0.8, wet: 0.2 },   // 泡の「ぽこっ」
    SWELL: { sec: 1.4, vol: 0.22 },                                          // 結果の前の「ため」（長さは app.js の SWELL_MS と合わせる）
    BELL: { freq: 1046.5, vol: 0.32, reverb: 5, wet: 0.55,
            partials: [[1, 1, 3.4], [2.76, 0.45, 2.2], [5.4, 0.22, 1.2], [8.93, 0.1, 0.6]] },  // [倍音の比, 大きさ, 減衰秒]
    DIVE: { freq: 520, fall: 0.45, fallSec: 0.5, decay: 0.7, vol: 0.4, reverb: 3.5, wet: 0.6 },  // 潜る：高さが下がっていく水音
    UNDERWATER_CUTOFF: 420,      // 潜っているときの BGM のこもり具合
    UNDERWATER_SEC: 0.8,         // こもる・戻るまでの時間
    SHIFT: { notes: [76, 79, 83, 88], gap: 0.09, decay: 0.9, vol: 0.04, reverb: 3, wet: 0.55 },  // 見かたの切り替え：小さな分散和音（戻すときは逆順）
    LIGHT: { notes: [84, 86, 88, 91, 93, 96], decay: 0.6, vol: 0.05, reverb: 2.5, wet: 0.5 },     // 灯りがともる音（MIDI 番号）
  };
  // 和音（MIDI 番号）：C add9 → Am7 → F maj7 → G sus（ゆっくり移り変わる）
  const CHORDS = [[48, 55, 62, 64], [45, 52, 55, 60], [41, 48, 57, 64], [43, 50, 55, 57]];
  const PENTA = [72, 74, 76, 79, 81, 84];   // C D E G A C（ときどき鳴る音）

  // 名前 → 音声ファイルの URL（null なら Web Audio で作った音）
  const SOUND_FILES = { drop: null, ring: null, pop: null, swell: null, bell: null, light: null, dive: null, shift: null };

  const MUTE_KEY = "kabu-map-muted";
  let ctx = null, master = null, sfxBus = null, bgmBus = null, bgmGain = null;
  let muted = localStorage.getItem(MUTE_KEY) === "1";
  const reverbs = new Map();
  const buffers = new Map();
  const mtof = (m) => 440 * Math.pow(2, (m - 69) / 12);

  function ensure() {
    if (!ctx) {
      const AC = window.AudioContext || window.webkitAudioContext;
      if (!AC) return false;
      ctx = new AC();
      const comp = ctx.createDynamicsCompressor();
      comp.connect(ctx.destination);
      master = ctx.createGain();
      master.gain.value = muted ? 0 : CONF.MASTER;
      master.connect(comp);
      sfxBus = ctx.createGain();
      sfxBus.gain.value = CONF.SFX;
      sfxBus.connect(master);
      const lp = ctx.createBiquadFilter();
      lp.type = "lowpass";
      lp.frequency.value = CONF.BGM_CUTOFF;
      bgmGain = ctx.createGain();
      bgmGain.gain.value = 0;
      bgmBus = lp;
      lp.connect(bgmGain).connect(master);
    }
    if (ctx.state === "suspended") ctx.resume();
    return true;
  }

  // 響き：減衰するノイズを畳み込む（長さごとに作って使い回す）
  function reverb(sec) {
    const key = Math.round(sec * 10) / 10;
    if (reverbs.has(key)) return reverbs.get(key);
    const len = Math.floor(ctx.sampleRate * key);
    const buf = ctx.createBuffer(2, len, ctx.sampleRate);
    for (let ch = 0; ch < 2; ch++) {
      const d = buf.getChannelData(ch);
      for (let i = 0; i < len; i++) d[i] = (Math.random() * 2 - 1) * Math.pow(1 - i / len, 3);
    }
    const conv = ctx.createConvolver();
    conv.buffer = buf;
    conv.connect(master);
    reverbs.set(key, conv);
    return conv;
  }

  // 音の出口：dry は bus へ、wet は響きへ
  function out(node, { bus = sfxBus, rev = 0, wet = 0 } = {}) {
    node.connect(bus);
    if (rev > 0 && wet > 0) {
      const g = ctx.createGain();
      g.gain.value = wet;
      node.connect(g).connect(reverb(rev));
    }
  }

  function env(g, t, vol, attack, decay) {
    g.gain.setValueAtTime(0.0001, t);
    g.gain.exponentialRampToValueAtTime(Math.max(vol, 0.0002), t + attack);
    g.gain.exponentialRampToValueAtTime(0.0001, t + attack + decay);
  }

  // 水滴：高さが一瞬上がってすぐ消える
  function droplet(t, p) {
    const o = ctx.createOscillator(), g = ctx.createGain();
    o.type = "sine";
    o.frequency.setValueAtTime(p.freq, t);
    o.frequency.exponentialRampToValueAtTime(p.freq * p.rise, t + p.riseSec);
    env(g, t, p.vol, 0.004, p.decay);
    o.connect(g);
    out(g, { rev: p.reverb, wet: p.wet });
    o.start(t);
    o.stop(t + p.decay + 0.1);
  }

  const SYNTH = {
    drop(t) {
      const p = CONF.DROP;
      droplet(t, p);
      droplet(t + 0.07, { ...p, freq: p.freq * 1.5, vol: p.vol * 0.25, decay: p.decay * 0.6 });   // 小さな跳ね返り
    },
    ring(t, o) {
      const r = o.round || 1, p = CONF.DROP, q = CONF.RING;
      const k = Math.pow(q.pitchStep, r);
      const rev = q.reverbBase + q.reverbStep * (r - 1);
      droplet(t, { ...p, freq: p.freq * k, decay: p.decay * (1 + 0.3 * r), reverb: rev, wet: q.wet });
      droplet(t + 0.09, { ...p, freq: p.freq * k * 1.5, vol: p.vol * 0.2, decay: p.decay * 0.7, reverb: rev, wet: q.wet });
    },
    pop(t) {
      droplet(t, CONF.POP);
    },
    swell(t) {
      const p = CONF.SWELL, sec = p.sec;
      // ふわっと高まるノイズ（フィルタが開いていく）
      const len = Math.floor(ctx.sampleRate * (sec + 0.3));
      const buf = ctx.createBuffer(1, len, ctx.sampleRate);
      const d = buf.getChannelData(0);
      for (let i = 0; i < len; i++) d[i] = Math.random() * 2 - 1;
      const n = ctx.createBufferSource();
      n.buffer = buf;
      const f = ctx.createBiquadFilter();
      f.type = "bandpass";
      f.Q.value = 1.2;
      f.frequency.setValueAtTime(300, t);
      f.frequency.exponentialRampToValueAtTime(3200, t + sec);
      const g = ctx.createGain();
      g.gain.setValueAtTime(0.0001, t);
      g.gain.exponentialRampToValueAtTime(p.vol * 0.6, t + sec);
      g.gain.exponentialRampToValueAtTime(0.0001, t + sec + 0.25);
      n.connect(f).connect(g);
      out(g, { rev: 2, wet: 0.4 });
      n.start(t);
      n.stop(t + sec + 0.3);
      // 上がっていく和音
      [60, 64, 67, 72].forEach((m) => {
        const o = ctx.createOscillator(), og = ctx.createGain();
        o.type = "sine";
        o.frequency.setValueAtTime(mtof(m), t);
        o.frequency.exponentialRampToValueAtTime(mtof(m + 12), t + sec);
        og.gain.setValueAtTime(0.0001, t);
        og.gain.exponentialRampToValueAtTime(p.vol * 0.25, t + sec);
        og.gain.exponentialRampToValueAtTime(0.0001, t + sec + 0.3);
        o.connect(og);
        out(og, { rev: 3, wet: 0.5 });
        o.start(t);
        o.stop(t + sec + 0.4);
      });
    },
    bell(t) {
      const p = CONF.BELL;
      p.partials.forEach(([ratio, amp, dec]) => {
        const o = ctx.createOscillator(), g = ctx.createGain();
        o.type = "sine";
        o.frequency.value = p.freq * ratio;
        env(g, t, p.vol * amp, 0.003, dec);
        o.connect(g);
        out(g, { rev: p.reverb, wet: p.wet });
        o.start(t);
        o.stop(t + dec + 0.1);
      });
    },
    dive(t) {
      const p = CONF.DIVE;
      const o = ctx.createOscillator(), g = ctx.createGain();
      o.type = "sine";
      o.frequency.setValueAtTime(p.freq, t);
      o.frequency.exponentialRampToValueAtTime(p.freq * p.fall, t + p.fallSec);
      env(g, t, p.vol, 0.01, p.decay);
      o.connect(g);
      out(g, { rev: p.reverb, wet: p.wet });
      o.start(t);
      o.stop(t + p.decay + 0.1);
      [0.12, 0.27, 0.41].forEach((dt, k) => droplet(t + dt, { ...CONF.POP, freq: CONF.POP.freq * (1.2 - k * 0.15), vol: CONF.POP.vol * 0.5 }));  // 泡の粒
    },
    shift(t, o) {
      const p = CONF.SHIFT;
      const notes = o.back ? [...p.notes].reverse() : p.notes;
      notes.forEach((m, k) => {
        const s = t + k * p.gap;
        const osc = ctx.createOscillator(), g = ctx.createGain();
        osc.type = "sine";
        osc.frequency.value = mtof(m);
        env(g, s, p.vol, 0.006, p.decay);
        osc.connect(g);
        out(g, { rev: p.reverb, wet: p.wet });
        osc.start(s);
        osc.stop(s + p.decay + 0.1);
      });
    },
    light(t) {
      const p = CONF.LIGHT;
      const m = p.notes[Math.floor(Math.random() * p.notes.length)];
      const o = ctx.createOscillator(), g = ctx.createGain();
      o.type = "sine";
      o.frequency.value = mtof(m);
      env(g, t, p.vol, 0.005, p.decay);
      o.connect(g);
      out(g, { rev: p.reverb, wet: p.wet });
      o.start(t);
      o.stop(t + p.decay + 0.1);
    },
  };

  // 音声ファイルで鳴らす（SOUND_FILES に URL があるとき）
  async function playFile(name, t, o) {
    let buf = buffers.get(name);
    if (!buf) {
      const res = await fetch(SOUND_FILES[name]);
      buf = await ctx.decodeAudioData(await res.arrayBuffer());
      buffers.set(name, buf);
    }
    const src = ctx.createBufferSource(), g = ctx.createGain();
    src.buffer = buf;
    if (name === "ring") src.playbackRate.value = Math.pow(CONF.RING.pitchStep, (o.round || 1) - 1);
    g.gain.value = o.vol ?? 1;
    src.connect(g);
    out(g);
    src.start(Math.max(t, ctx.currentTime));
  }

  // ---- 鳴らす入口（ここだけ） ----
  function play(name, o = {}) {
    if (!ensure()) return;
    const t = ctx.currentTime + 0.01 + (o.delay || 0);
    try {
      if (SOUND_FILES[name]) playFile(name, t, o);
      else if (SYNTH[name]) SYNTH[name](t, o);
    } catch (e) {
      console.warn("sound", name, e);
    }
  }

  // ---- BGM：柔らかい和音がゆっくり移り変わり、ペンタトニックの音がときどき鳴る ----
  let bgmTimer = null, nextChord = 0, chordIdx = 0, nextNote = 0;
  function pad(t, notes) {
    const dur = CONF.CHORD_SEC + CONF.CHORD_FADE;
    notes.forEach((m) => {
      [-4, 4].forEach((cents, j) => {
        const o = ctx.createOscillator(), g = ctx.createGain();
        o.type = j ? "triangle" : "sine";
        o.frequency.value = mtof(m);
        o.detune.value = cents;
        const v = 0.06 / notes.length * (j ? 0.5 : 1);
        g.gain.setValueAtTime(0.0001, t);
        g.gain.exponentialRampToValueAtTime(v, t + CONF.CHORD_FADE);
        g.gain.setValueAtTime(v, t + dur - CONF.CHORD_FADE);
        g.gain.exponentialRampToValueAtTime(0.0001, t + dur);
        o.connect(g);
        out(g, { bus: bgmBus, rev: 4, wet: 0.3 });
        o.start(t);
        o.stop(t + dur + 0.1);
      });
    });
  }
  function note(t) {
    const m = PENTA[Math.floor(Math.random() * PENTA.length)];
    const o = ctx.createOscillator(), g = ctx.createGain();
    o.type = "sine";
    o.frequency.value = mtof(m);
    env(g, t, CONF.NOTE_VOL, 0.02, 2.5);
    o.connect(g);
    out(g, { bus: bgmBus, rev: CONF.NOTE_REVERB, wet: 0.6 });
    o.start(t);
    o.stop(t + 2.7);
  }
  function tick() {
    const ahead = ctx.currentTime + 1.5;
    while (nextChord < ahead) {
      pad(nextChord, CHORDS[chordIdx % CHORDS.length]);
      chordIdx++;
      nextChord += CONF.CHORD_SEC;
    }
    while (nextNote < ahead) {
      note(nextNote);
      const [a, b] = CONF.NOTE_GAP;
      nextNote += a + Math.random() * (b - a);
    }
  }
  function startBgm() {
    if (!ensure() || bgmTimer) return;
    const t = ctx.currentTime;
    bgmGain.gain.cancelScheduledValues(t);
    bgmGain.gain.setValueAtTime(0.0001, t);
    bgmGain.gain.exponentialRampToValueAtTime(CONF.BGM, t + CONF.BGM_FADE_IN);
    nextChord = t + 0.05;
    nextNote = t + CONF.NOTE_GAP[0];
    tick();
    bgmTimer = setInterval(tick, 500);
  }

  function setMuted(m) {
    muted = m;
    localStorage.setItem(MUTE_KEY, m ? "1" : "0");
    if (ctx) {
      const t = ctx.currentTime;
      master.gain.cancelScheduledValues(t);
      master.gain.setTargetAtTime(m ? 0 : CONF.MASTER, t, 0.08);
    }
  }

  // 潜っているあいだは BGM をこもらせる（水中の感じ）
  function setUnderwater(on) {
    if (!ensure()) return;
    const f = bgmBus.frequency, t = ctx.currentTime;
    f.cancelScheduledValues(t);
    f.setValueAtTime(f.value, t);
    f.exponentialRampToValueAtTime(on ? CONF.UNDERWATER_CUTOFF : CONF.BGM_CUTOFF, t + CONF.UNDERWATER_SEC);
  }

  window.Sound = {
    CONF, SOUND_FILES, play, startBgm, setMuted, setUnderwater,
    toggleMute() { setMuted(!muted); return muted; },
    get muted() { return muted; },
  };
})();
