// 水面の画面（docs/design.md 3）。float → input → ripple → result
// API：POST /api/expand, GET /api/explain, POST /api/result（api.py）
"use strict";

// ---- 設定 ----
const CX = 640, CY = 430;                                  // 水面の中心（舞台 1280×800）
const R = [[150, 84], [240, 144], [350, 210], [460, 276]]; // 入力・1周目・2周目・3周目の楕円の半径
const INPUT_ANGLES = { 1: [180], 2: [180, 0], 3: [200, 340, 90], 4: [205, 335, 25, 155], 5: [180, 232, 308, 0, 90] }; // 入力の語の角度（自分の頭と重ならないように）
const INPUT_RING = [210, 126];                             // input で泡を並べる楕円
const BUBBLE_SLOTS = [180, 215, 325, 0, 145];              // 泡の角度（度）
const MAX_WORDS = 5;
const SHOWN = [5, 15, 24, 30];                             // 輪に出す語の数の上限（周ごと。スコアの高い順）
const SPREAD = [0, 26, 16, 11];                            // 兄弟の語を親の角度のまわりに広げる幅（度）
const MIN_GAP = [0, 30, 19, 12];                           // 同じ輪の語どうしの最小の角度
const N_LANTERNS = 30;                                     // 灯りの数（スコア上位）
const N_NAMED = 15;                                        // 名前の札を付ける灯りの数
const TAG_FOCUS_MS = 380;                                  // 泡を押してから、その泡の灯り全部に札を付けなおすまで（灯りが明るくなるのを先に見せる）
const LANTERN_ELLIPSE = [470, 262];                        // 灯りを並べる楕円（f=1 のとき）
const LANTERN_ARCS = { f0: 0.74, step: 0.15 };              // 方角の中で、内側の弧から外へ f0, f0+step, … と並べる
const LANTERN_GAP = 50;                                    // 同じ弧の灯りの間隔（px）
const SECTOR_MARGIN = 10;                                  // 方角どうしのすき間（度）
const SRC_RING = [232, 128];                               // 結果で入力の泡を置く楕円
const PREFETCH_CONCURRENCY = 3;                            // 結果が出たら、灯りの会社の説明を裏で作る（同時にいくつまで）
const N_NEIGHBORS = 4;                                     // 潜る画面の「となりの灯り」の数
// 業界で見る
const N_IND = 5;                                           // 色を付ける業界の数（業種スコアの上位）
const IND_COLORS = ["#FFE6A0", "#F5A35C", "#2EAE98", "#CC5289", "#6A5FE0"]; // 1〜5位。明るさも段々に変える
const IND_OTHER = "#7A8A91";                               // その他（淡く、小さく）
const IND_START = 160;                                     // 業界の方角を並べはじめる角度（ここから時計回りに 1位, 2位, …, その他）
const IND_MIN_WEIGHT = 2.5;                                // 灯りが少ない業界も方角が狭くなりすぎないように
const MOVE_MS = 1400;                                      // 切り替えで灯りが移動する時間（style.css の .lantern の transition と合わせる）
const MOVE_STAGGER_MS = 30;                                // 灯りごとに少しずつずらして動かす
const FIELD_NAMES = { business: "事業の内容", policy: "経営方針", sales: "経営者による分析", risks: "事業等のリスク" };

// ---- 輪のリズム（ミリ秒） ----
// 2分の発表に合わせて、3周の全体を約6.7秒にした（もとは約15秒）。
// 全体 ≒ FIRST + 3×WAVE + Σ周（(語の数−1)×STAGGER + RISE）+ 2×PAUSE（語の数は SHOWN の 15・24・30）
//      = 300 + 2100 + (940 + 1255 + 1465) + 600 ≒ 6.7秒
const FIRST_WAVE_DELAY_MS = 300;   // 自分に触れてから最初の波紋が出るまで
const WAVE_MS = 700;               // 波紋が中心からその周の輪まで進む時間
const WORD_STAGGER_MS = 35;        // 輪が残ったあと、単語がひとつずつ浮かぶ間隔
const WORD_RISE_MS = 450;          // 単語ひとつが浮かび上がる時間
const ROUND_PAUSE_MS = 300;        // 浮かび終わってから次の周の波紋が出るまで
const SWELL_MS = 1400;             // 結果の前の「ため」（sound.js の SWELL.sec と合わせる）
const WAVE_FROM = 0.04;            // 波紋の出はじめの大きさ（その周の輪に対する比。0 に近いほど中心から）
// 応答を待つ間の波紋：結果（または輪の語）が届くまで、薄い波紋がゆっくり広がり続ける（輪が止まって見えないように）
const IDLE_WAVE_MS = 3200;         // 1つの波紋が中心から外まで広がる時間
const IDLE_WAVE_EVERY_MS = 1600;   // 次の波紋を出す間隔
const IDLE_WAVE_SIZE = [520, 312]; // 広がりきったときの楕円の半径（3周目の輪 460×276 の少し外まで）

// ---- 発表用（URL に ?pitch=1 を付けたときだけ） ----
const PITCH = new URLSearchParams(location.search).get("pitch") === "1";
if (PITCH) document.documentElement.classList.add("pitch");   // 発表では OS の「アニメーションを減らす」を無視して動かす（style.css）
const PITCH_QUESTION = "あなたは今日、何社の上場企業に<br>助けられましたか？";
const PITCH_CAPTIONS = [                                   // 輪が広がる間の字幕（1周目・2周目・3周目。PRF のときだけ）
  "有価証券報告書580社 × 自作の転置インデックス × BM25",
  "上位の会社の文章から、次の言葉を拾う（PRF）",
  "3周先の、素材・部品・物流の会社まで届く",
];
const PITCH_RAG = "LLM は根拠の文の言い換えだけ（RAG）";      // カードを開いたときに一瞬出す
const PITCH_RAG_MS = 2200;
const PITCH_END_COPY = "日常が、あなたを株主へ。";             // 締め（結果の画面で E キー）
const PITCH_END_NAME = "kabumap";
const PITCH_END_DISC = "※本アプリは特定の銘柄の売買を推奨するものではありません。投資は自己責任でお願いします。";
const PITCH_END_DISC_MS = 2000;                            // コピーが浮かんでから注意書きを出すまで

// ---- 状態 ----
const S = {
  scene: "float",
  words: [],          // 泡
  run: 0,             // 検索の回（もう一度 で古い応答を捨てる）
  round: 0,
  rippleDone: false,
  expand: null,       // /api/expand の応答
  layout: null,       // ノードの角度など
  resultP: null,      // /api/result の Promise
  result: null,
  insideOpen: false,
  insideWord: null,
  picked: null,
  demoRun: 0,         // 数字キーで泡を浮かべている途中に、もう一度押されたら前のを止める
  view: "company",    // 会社で見る／業界で見る
  pos: null,          // {company: [...], industry: [...]} 灯りの位置（会社の番号 → [x, y]）
  indSel: null,       // 業界で見る：選んだ業界の順位（0〜4）
  method: "prf",      // 連想の方法（「検索のなかみ」パネルの中で切りかえる。既定は PRF）
  autoResult: false,  // 結果の画面で方法を切りかえたとき、輪が広がり終わったら自動で結果へ
};
// 連想の方法（search/assoc.py）。パネルの切りかえボタンと、方法ごとの一言
const METHODS = [["none", "連想なし"], ["prf", "PRF"], ["pmi", "共起"], ["emb", "類似度"], ["llm", "LLM"]];
const METHOD_LINE = {
  none: "連想しない：浮かべた泡だけで検索します",
  prf: "PRF：泡で検索した上位10社の本文に共通して出る語（点＝含む社数÷10×IDF）",
  pmi: "共起：泡と同じ文に出やすい語（点＝PMI。log（いっしょに出た文の数×全文数÷両方の文の数））",
  emb: "類似度：泡と似た文脈で使われる語（点＝有報の文で作った単語ベクトルのコサイン類似度）",
  llm: "LLM連想：LLM が挙げた語のうち、有報に出てくる語だけ（点＝挙げた順）",
};
const METHOD_SCORE = { prf: "点", pmi: "PMI", emb: "cos", llm: "順" };
const explainCache = new Map();

// ---- 便利関数 ----
const $ = (s) => document.querySelector(s);
const stage = $("#stage");
const el = (tag, cls, text) => {
  const e = document.createElement(tag);
  if (cls) e.className = cls;
  if (text != null) e.textContent = text;
  return e;
};
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const rad = (a) => (a * Math.PI) / 180;
const xy = (rx, ry, a) => [CX + rx * Math.cos(rad(a)), CY + ry * Math.sin(rad(a))];
const norm = (a) => ((a % 360) + 360) % 360;
const frac = (x) => x - Math.floor(x);

async function postJSON(url, body) {
  const r = await fetch(url, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
  if (!r.ok) throw new Error(`${url} ${r.status}`);
  return r.json();
}
async function getJSON(url) {
  const r = await fetch(url);
  if (!r.ok) throw new Error(`${url} ${r.status}`);
  return r.json();
}

let toastTimer = null;
function toast(msg, ms = 2600) {
  const t = $("#toast");
  t.textContent = msg;
  t.classList.add("show");
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => t.classList.remove("show"), ms);
}

// 舞台を窓に合わせる
function fit() {
  const s = Math.min(window.innerWidth / 1280, window.innerHeight / 800);
  stage.style.setProperty("--s", s);
}
window.addEventListener("resize", fit);
fit();

function setScene(scene) {
  S.scene = scene;
  stage.dataset.scene = scene;
  const label = { float: "はじめる", input: "輪を広げる", ripple: "結果を見る", result: "あなた", dive: "あなた" }[scene];
  $("#me").setAttribute("aria-label", label);
}

function place(node, x, y) {
  node.style.left = `${x}px`;
  node.style.top = `${y}px`;
  return node;
}

function addRing(rx, ry, { dashed = false, alpha = 0.5, delay = 0, arrive = false } = {}) {
  const r = el("div", "ring" + (dashed ? " dashed" : "") + (arrive ? " arrive" : ""));
  r.style.width = `${rx * 2}px`;
  r.style.height = `${ry * 2}px`;
  if (!dashed) r.style.borderColor = `rgba(143, 211, 224, ${alpha})`;
  r.style.animationDelay = `${delay}s`;
  $("#rings").appendChild(r);
  return r;
}

// =====================================================================
// float → input
// =====================================================================
const bubbleEls = new Map();

function renderBubbles() {
  const layer = $("#bubbles");
  for (const [w, node] of bubbleEls) {
    if (!S.words.includes(w)) { node.remove(); bubbleEls.delete(w); }
  }
  S.words.forEach((w, i) => {
    let node = bubbleEls.get(w);
    if (!node) {
      node = el("div", "at");
      node.style.transition = "left .5s, top .5s, opacity 1s";
      const b = el("button", "bubble", w);
      b.type = "button";
      b.setAttribute("aria-label", `${w}を消す`);
      b.addEventListener("click", () => removeWord(w));
      node.appendChild(b);
      layer.appendChild(node);
      bubbleEls.set(w, node);
    }
    const [x, y] = xy(INPUT_RING[0], INPUT_RING[1], BUBBLE_SLOTS[i]);
    place(node, x, y);
  });
  $("#input-hint").textContent = S.words.length ? "もう一度触れると、輪が広がる" : "泡を1つ以上浮かべてください";
}

function addWord(raw) {
  const w = raw.replace(/\s+/g, " ").trim();
  if (!w) return false;
  if (S.words.includes(w)) { toast(`「${w}」はもう浮かんでいます`); return false; }
  if (S.words.length >= MAX_WORDS) { toast(`泡は${MAX_WORDS}個までです`); return false; }
  S.words.push(w);
  renderBubbles();
  Sound.play("pop");
  return true;
}
function removeWord(w) {
  S.words = S.words.filter((x) => x !== w);
  renderBubbles();
  $("#draft").focus();
}

// デモ用のセット：web/demo_sets.json の key（"1"〜"3"）。入力画面で数字キーを押すと、そのセットの泡が順に浮かぶ
const DEMO_POP_MS = 260;          // 泡がひとつずつ浮かぶ間隔
const DEMO_SETS = {};
fetch("demo_sets.json", { cache: "no-store" }).then((r) => r.json())   // セットを書きかえたら、古い控えを使わずにすぐ反映
  .then((d) => (d.sets || []).forEach((x) => { if (x.key) DEMO_SETS[x.key] = x.words; }))
  .catch(() => { /* なくても動く */ });

async function loadDemoSet(key) {
  const words = DEMO_SETS[key];
  if (!words) return;
  const run = ++S.demoRun;
  S.words = [];
  renderBubbles();
  for (const w of words.slice(0, MAX_WORDS)) {
    if (run !== S.demoRun || S.scene !== "input") return;
    addWord(w);
    await sleep(DEMO_POP_MS);
  }
}
document.addEventListener("keydown", (e) => {
  if (S.scene !== "input" || e.ctrlKey || e.metaKey || e.altKey) return;
  const key = /^(Digit|Numpad)([0-9])$/.exec(e.code)?.[2];   // 日本語入力がオンでも e.code は Digit1 など
  if (!key || !DEMO_SETS[key]) return;
  const draft = $("#draft");
  if (draft.value.trim()) return;                            // 入力欄に字があるときは、数字をふつうに打てる
  e.preventDefault();
  if (document.activeElement === draft) {                    // 日本語入力の変換が始まっていたら消す
    draft.blur();
    setTimeout(() => { draft.value = ""; draft.focus(); }, 0);
  }
  loadDemoSet(key);
});

// ?pitch=1 の近道：結果の画面で数字キー（2 など）を押すと、泡をそのセットに入れ替えて、輪を広げて結果まで自動で進む
document.addEventListener("keydown", (e) => {
  if (!PITCH || S.scene !== "result" || e.ctrlKey || e.metaKey || e.altKey) return;
  if (e.code === "KeyE") { e.preventDefault(); togglePitchEnd(); return; }
  if (S.endOn) return;            // 締めの場面のあいだは、ほかの近道を効かせない
  const key = /^(Digit|Numpad)([0-9])$/.exec(e.code)?.[2];
  if (!key || !DEMO_SETS[key]) return;
  e.preventDefault();
  S.words = DEMO_SETS[key].slice(0, MAX_WORDS);
  renderBubbles();
  Sound.play("drop");
  startRipple(S.insideOpen);
  S.autoResult = true;            // startRipple の中で closeInside が false に戻すので、呼んだあとに立てる
});

// ?pitch=1：+ / − キーで文字の大きさ（CSS の --ts）をその場で変える。会場のプロジェクターに合わせるため。
// 決めた大きさはこのブラウザに覚えておく（読み込みなおしても同じ大きさ）
const TEXT_SCALE_KEY = "kabumap.textScale";
const TEXT_SCALE_STEP = 0.05, TEXT_SCALE_MIN = 0.9, TEXT_SCALE_MAX = 1.7;
function setTextScale(v, show = true) {
  v = Math.round(Math.min(TEXT_SCALE_MAX, Math.max(TEXT_SCALE_MIN, v)) * 100) / 100;
  document.documentElement.style.setProperty("--ts", v);
  try { localStorage.setItem(TEXT_SCALE_KEY, String(v)); } catch {}
  if (show) toast(`文字の大きさ ${Math.round(v * 100)}%`, 1200);
  // 名前の札は大きさで置ける場所が変わるので、置きなおす
  if (S.scene === "result" && S.pos && S.result) { placeTagsBest(tagOrder(), S.pos[S.view]); applyFocus(); }
}
if (PITCH) {
  const saved = parseFloat((() => { try { return localStorage.getItem(TEXT_SCALE_KEY); } catch { return null; } })());
  if (saved) setTextScale(saved, false);
  document.addEventListener("keydown", (e) => {
    if (e.ctrlKey || e.metaKey || e.altKey || e.target.closest?.("input, textarea")) return;
    const cur = parseFloat(getComputedStyle(document.documentElement).getPropertyValue("--ts")) || 1.2;
    if (e.key === "+" || e.key === "=" || e.code === "NumpadAdd") { e.preventDefault(); setTextScale(cur + TEXT_SCALE_STEP); }
    else if (e.key === "-" || e.code === "NumpadSubtract") { e.preventDefault(); setTextScale(cur - TEXT_SCALE_STEP); }
  });
}

// ?pitch=1 の締め：E キーで出し入れ（リハーサルで戻せるように、もう一度 E か Esc で消える）
function togglePitchEnd(on = !S.endOn) {
  const box = $("#pitch-end");
  clearTimeout(S.endTimer);
  S.endOn = on;
  if (!on) { box.hidden = true; box.classList.remove("disc-on"); return; }
  closeCard();
  if (S.insideOpen) closeInside();
  if (!$("#ind-panel").hidden) closeIndPanel();
  box.classList.remove("disc-on");
  box.hidden = false;
  Sound.play("bell");
  S.endTimer = setTimeout(() => { if (S.endOn) box.classList.add("disc-on"); }, PITCH_END_DISC_MS);
}

function enterInput() {
  setScene("input");
  $("#rings").replaceChildren();
  addRing(INPUT_RING[0], INPUT_RING[1], { dashed: true });
  $("#bubbles").style.display = "";
  renderBubbles();
  setTimeout(() => $("#draft").focus(), 50);
}

$("#draft").addEventListener("keydown", (e) => {
  if (e.key !== "Enter" || e.isComposing || e.keyCode === 229) return; // 日本語の変換確定の Enter は無視
  e.preventDefault();
  if (addWord(e.target.value)) e.target.value = "";
});

// =====================================================================
// ripple：自分に2回目に触れた瞬間に /api/expand と /api/result を同時に呼ぶ
// =====================================================================
function layoutNodes(rounds) {
  const nodes = {};
  rounds.forEach((r) => r.forEach((n) => { nodes[n.id] = n; }));
  const angle = {};
  const shown = new Set();
  const mul = Math.min(2.5, 4 / Math.max(rounds[0].length, 1)); // 入力が少ないときは兄弟を広く並べる

  rounds.forEach((ring, ri) => {
    if (ri === 0) {
      const table = INPUT_ANGLES[ring.length] || ring.map((_, i) => 180 + (i * 360) / ring.length);
      ring.forEach((n, i) => { angle[n.id] = norm(table[i]); shown.add(n.id); });
      return;
    }
    // 親の角度のまわりに兄弟を並べる
    const byParent = {};
    ring.forEach((n) => (byParent[n.parent] ||= []).push(n));
    const want = {};
    for (const [p, kids] of Object.entries(byParent)) {
      kids.forEach((n, k) => { want[n.id] = norm(angle[p] + (k - (kids.length - 1) / 2) * SPREAD[ri] * mul); });
    }
    // 出す語：スコアの高い順に上限まで
    const pick = [...ring].sort((a, b) => (b.score ?? 0) - (a.score ?? 0)).slice(0, SHOWN[ri]);
    pick.forEach((n) => shown.add(n.id));
    // 出す語どうしが重ならないように角度を押し広げる
    const ids = pick.map((n) => n.id).sort((a, b) => want[a] - want[b]);
    const a = ids.map((id) => want[id]);
    const gap = Math.min(MIN_GAP[ri], (360 / Math.max(ids.length, 1)) * 0.95);
    for (let it = 0; it < 120 && ids.length > 1; it++) {
      for (let i = 0; i < ids.length; i++) {
        const j = (i + 1) % ids.length;
        let d = a[j] - a[i];
        if (j === 0) d += 360;
        if (d < gap) { const p = (gap - d) / 2; a[i] -= p; a[j] += p; }
      }
    }
    ring.forEach((n) => { angle[n.id] = want[n.id]; });
    ids.forEach((id, i) => { angle[id] = norm(a[i]); });
  });
  return { nodes, angle, shown };
}

const wordEls = new Map(); // node id → 要素

function drawWords(ri, nodes, animate = true) {
  const L = S.layout;
  const layer = $("#words");
  const shown = nodes.filter((n) => L.shown.has(n.id))
    .sort((a, b) => norm(L.angle[a.id] - 270) - norm(L.angle[b.id] - 270));   // 上から時計回り
  shown.forEach((n, k) => {
    const [x, y] = xy(R[ri][0], R[ri][1], L.angle[n.id]);
    const wrap = place(el("div", "at"), x, y);
    const b = el("button", `word r${ri}`, n.word);
    b.type = "button";
    b.title = ri === 0 ? "あなたが浮かべた泡" : `「${L.nodes[n.parent].word}」から（${ri}周目）`;
    if (animate) {
      b.style.animationDuration = `${WORD_RISE_MS}ms`;
      b.style.animationDelay = `${ri === 0 ? 0 : k * WORD_STAGGER_MS}ms`;
    } else b.style.animation = "none";
    b.addEventListener("click", () => {
      if (S.scene === "ripple") openInside(n.id);
      else if (S.scene === "result" && ri === 0) toggleFocus(n.id);
    });
    wrap.appendChild(b);
    layer.appendChild(wrap);
    wordEls.set(n.id, wrap);
  });
  return animate && ri > 0 ? (shown.length - 1) * WORD_STAGGER_MS + WORD_RISE_MS : 0;
}

function setRound(r, label) {
  S.round = r;
  if (PITCH) {
    const cap = $("#pitch-cap");
    const t = S.method === "prf" && r >= 1 ? PITCH_CAPTIONS[r - 1] || "" : "";
    cap.classList.toggle("on", !!t);
    if (t) cap.textContent = t;
  }
  document.querySelectorAll("#round-dots .dot").forEach((d, i) => d.classList.toggle("on", i < r));
  $("#round-label").textContent = label ?? (r ? `${r}周目` : "");
}

async function startRipple(keepInside = false) {
  const run = ++S.run;
  const words = [...S.words];
  const method = S.method;
  S.expand = S.layout = S.result = null;
  S.rippleDone = false;
  S.picked = null;
  if (S.scene === "result") { closeCard(); resetResult(); }
  wordEls.clear();
  $("#words").replaceChildren();
  $("#lanterns").replaceChildren();
  $("#rings").replaceChildren();
  $("#bubbles").style.display = "none";
  if (!keepInside) closeInside();
  setScene("ripple");
  $("#ripple-hint").textContent = "";
  if (S.insideOpen) { S.insideWord = null; renderInsideBody(`<p class="small">${esc(METHOD_LINE[method])}。輪を広げなおしています…</p>`); renderMethodMeta(); }

  // 2本を同時に投げて、輪のアニメーションの裏で待つ
  S.resultP = postJSON("/api/result", { words, method });
  S.resultP.then((d) => { if (run === S.run) { S.result = d; if (S.insideOpen) renderMethodMeta(); } }).catch(() => {});
  const expandP = postJSON("/api/expand", { words, method });
  let expandDone = false;
  expandP.finally(() => { expandDone = true; });
  sleep(FIRST_WAVE_DELAY_MS).then(() => idleWaves(run, () => expandDone));   // 輪の語が届くまで（ふだんは一瞬で終わる）

  // 入力の輪はすぐ出す
  const t0 = performance.now();
  addRing(R[0][0], R[0][1], { alpha: 0.5 });
  const tmp = words.map((w, i) => ({ id: `tmp${i}`, word: w, round: 0 }));
  S.layout = layoutNodes([tmp]);
  drawWords(0, tmp);
  setRound(0, "");

  let data;
  try {
    data = await expandP;
  } catch (e) {
    if (run !== S.run) return;
    toast("サーバーにつながりません（uvicorn は起動していますか？）", 4000);
    enterInput();
    return;
  }
  if (run !== S.run) return;
  S.expand = data;
  S.layout = layoutNodes(data.rounds);
  $("#words").replaceChildren();          // 仮の語を本当のノードに置きかえる（角度は同じ）
  wordEls.clear();
  drawWords(0, data.rounds[0], false);
  if (data.note) toast(data.note, 4000);
  if (S.insideOpen) openInside(data.rounds[0][0].id);

  const first = t0 + FIRST_WAVE_DELAY_MS - performance.now();
  if (first > 0) await sleep(first);
  for (let r = 1; r < data.rounds.length; r++) {
    if (run !== S.run) return;
    // 波紋が中心から外へ進む
    Sound.play("ring", { round: r });
    const wave = el("div", "wave");
    wave.style.width = `${R[r][0] * 2}px`;
    wave.style.height = `${R[r][1] * 2}px`;
    wave.style.setProperty("--from", WAVE_FROM);
    wave.style.animationDuration = `${WAVE_MS}ms`;
    $("#rings").appendChild(wave);
    setRound(r);
    await sleep(WAVE_MS);
    wave.remove();
    if (run !== S.run) return;
    // その周の輪の位置に届いたら輪が残り、単語がひとつずつ浮かぶ
    addRing(R[r][0], R[r][1], { alpha: 0.5 - r * 0.08, arrive: true });
    const wordsMs = drawWords(r, data.rounds[r]);
    if (S.insideOpen && S.insideWord != null) highlight(S.insideWord);
    await sleep(wordsMs);
    if (r < data.rounds.length - 1) await sleep(ROUND_PAUSE_MS);
  }
  if (run !== S.run) return;
  S.rippleDone = true;
  if (!S.result) {
    // 結果がまだなら、届くまで波紋をゆっくり広げ続ける
    idleWaves(run, () => !!S.result);
    S.resultP.then(() => { if (run === S.run && S.scene === "ripple" && $("#ripple-hint").textContent === "結果をまとめています…") $("#ripple-hint").textContent = "触れると、結果へ"; }).catch(() => {});
  }
  if (PITCH) $("#pitch-cap").classList.remove("on");
  if (data.rounds.length <= 1) setRound(0, method === "none" ? "連想なし：泡だけで検索します" : "つながる語が見つかりませんでした");
  $("#ripple-hint").textContent = S.result ? "触れると、結果へ" : "結果をまとめています…";
  if (S.autoResult) { S.autoResult = false; showResult(true); }
}

// 応答を待つ間の波紋（done() が true になるか、別の回・別の画面になったら止まる）
async function idleWaves(run, done) {
  while (run === S.run && S.scene === "ripple" && !done()) {
    const w = el("div", "wave idle");
    w.style.width = `${IDLE_WAVE_SIZE[0] * 2}px`;
    w.style.height = `${IDLE_WAVE_SIZE[1] * 2}px`;
    w.style.setProperty("--from", WAVE_FROM);
    w.style.animationDuration = `${IDLE_WAVE_MS}ms`;
    $("#rings").appendChild(w);
    setTimeout(() => w.remove(), IDLE_WAVE_MS + 100);
    await sleep(IDLE_WAVE_EVERY_MS);
  }
}

// ---- 連想の方法の切りかえ（「検索のなかみ」パネルの中だけ） ----
function setMethod(m) {
  if (m === S.method || !S.words.length) return;
  S.method = m;
  Sound.play("shift", { back: false });
  S.autoResult = S.scene === "result";     // 結果の画面からなら、広げなおしたあと灯りもつけなおす
  startRipple(true);
}
function ensurePanel() {
  const panel = $("#inside-panel");
  if (panel.querySelector(".ibody")) return panel;
  panel.innerHTML = `
    <div class="mbar" role="radiogroup" aria-label="連想の方法">${METHODS.map(([m, label]) =>
      `<button type="button" role="radio" data-method="${m}">${esc(label)}</button>`).join("")}</div>
    <p class="mline"></p>
    <p class="mmeta"></p>
    <div class="ibody"></div>`;
  panel.querySelectorAll(".mbar button").forEach((b) => b.addEventListener("click", () => setMethod(b.dataset.method)));
  return panel;
}
function renderMethodMeta() {
  const panel = ensurePanel();
  panel.querySelectorAll(".mbar button").forEach((b) => b.setAttribute("aria-checked", String(b.dataset.method === S.method)));
  panel.querySelector(".mline").textContent = METHOD_LINE[S.method];
  const m = S.result && S.result.method === S.method ? S.result.metrics : null;
  const pctx = (x) => (x == null ? "―" : `${Math.round(x * 100)}%`);
  panel.querySelector(".mmeta").innerHTML = m
    ? `<span title="親の語と子の語が、有報の同じ文に出てくるつながりの割合">根拠率 ${pctx(m.grounding.rate)}</span>` +
      `<span title="${esc(m.surprise.rule)}">意外度 ${pctx(m.surprise.rate)}</span>` +
      `<span title="灯り（上位${m.n_lanterns}社）の業種の数">業界の数 ${m.n_industries}</span>` +
      `<span>連想した語 ${m.n_words}</span>`
    : `<span>根拠率・意外度・業界の数をまとめています…</span>`;
}
function renderInsideBody(html) {
  ensurePanel().querySelector(".ibody").innerHTML = html;
}
function stepsHtml(node, kids) {
  // PRF 以外：/api/expand の steps（親ごとの候補と点数）をそのまま見せる
  const steps = (S.expand?.steps || {})[String(node.id)];
  const unit = METHOD_SCORE[S.method] || "点";
  const fmt = (c) => {
    if (S.method === "llm") return `${c.rank}番目`;
    if (S.method === "pmi") return `PMI ${c.pmi}（${c.co}文）`;
    if (S.method === "emb") return `cos ${c.cos}`;
    return `${unit} ${c.score}`;
  };
  if (S.method === "none") return `<p class="small">連想なしなので、この泡からは広げません。</p>`;
  if (!steps) return `<div class="row"><span class="k">${node.round >= 3 ? "（3周目で止める）" : "（この語からは広げていません）"}</span></div>`;
  const picked = steps.filter((c) => c.picked);
  const others = steps.filter((c) => !c.picked).slice(0, 6);
  return `
    <div class="row"><span class="k">→ 次の輪へ</span>${picked.map((c) => `<span class="chip">${esc(c.surface)} <small>${esc(fmt(c))}</small></span>`).join("") || `<span class="k">（なし）</span>`}</div>
    ${others.length ? `<div class="row"><span class="k">ほかの候補：</span>${others.map((c) => `<span class="chip plain${c.excluded ? " out" : ""}" title="${esc(c.excluded || "")}">${esc(c.surface)} <small>${esc(fmt(c))}</small></span>`).join("")}</div>` : ""}
    ${others.some((c) => c.excluded) ? `<p class="small">${others.filter((c) => c.excluded).slice(0, 3).map((c) => `${esc(c.surface)}：${esc(c.excluded)}`).join("<br>")}</p>` : ""}`;
}

// ---- 検索のなかみ ----
function highlight(id) {
  for (const [nid, w] of wordEls) w.firstChild.classList.toggle("hot", nid === id);
}
function closeInside() {
  S.insideOpen = false;
  S.autoResult = false;
  $("#inside-panel").hidden = true;
  $("#inside-btn").setAttribute("aria-pressed", "false");
  highlight(null);
}
async function openInside(id) {
  if (!S.layout || !S.layout.nodes[id] || String(id).startsWith("tmp")) {
    toast("輪が広がるまで少し待ってください");
    return;
  }
  S.insideOpen = true;
  S.insideWord = id;
  $("#inside-btn").setAttribute("aria-pressed", "true");
  highlight(id);
  const panel = ensurePanel();
  renderMethodMeta();
  const node = S.layout.nodes[id];
  panel.hidden = false;
  const path = [];
  for (let n = node; n; n = n.parent != null ? S.layout.nodes[n.parent] : null) path.unshift(n.word);
  if (S.method !== "prf") {
    const name = METHODS.find(([m]) => m === S.method)[1];
    renderInsideBody(`
      <p class="ttl">「${esc(node.word)}」が次の輪を見つけるまで（${esc(name)}）</p>
      ${stepsHtml(node)}
      <p class="small">道筋：${esc(path.join(" → "))}${S.scene === "ripple" ? "　（語を押すと切りかわる）" : ""}</p>`);
    return;
  }
  renderInsideBody(`<p class="ttl">「${esc(node.word)}」が次の輪を見つけるまで</p><p class="small">しらべています…</p>`);
  const run = S.run;
  let d = explainCache.get(node.word);
  try {
    if (!d) { d = await getJSON(`/api/explain?term=${encodeURIComponent(node.word)}`); explainCache.set(node.word, d); }
  } catch (e) {
    renderInsideBody(`<p class="ttl">「${esc(node.word)}」</p><p class="small">サーバーにつながりませんでした</p>`);
    return;
  }
  if (run !== S.run || S.insideWord !== id || !S.insideOpen || S.method !== "prf") return;

  const terms = d.terms || [];
  const dfs = terms.map((t) => (d.postings[t] || {}).df ?? 0);
  const kids = Object.values(S.layout.nodes).filter((n) => n.parent === id).map((n) => n.word);
  const next = kids.length ? kids : (d.picked || []);
  const excluded = (d.candidates || []).filter((c) => c.excluded).slice(0, 3);
  const top = (d.bm25_top || []).slice(0, 3).map((h) => h.name.replace(/^株式会社|株式会社$/g, ""));
  const sc = Object.fromEntries((d.candidates || []).map((c) => [c.surface || c.term, c.score]));

  renderInsideBody(`
    <p class="ttl">「${esc(node.word)}」が次の輪を見つけるまで</p>
    <div class="steps">
      <div class="step"><span>分かち書き</span><b>${esc(terms.map((t) => d.query_terms?.find((q) => q.term === t)?.surface || t).join("／") || "（なし）")}</b></div>
      <i class="arrow"></i>
      <div class="step"><span>転置索引</span><b>${dfs.length ? esc(dfs.join("・")) + "社" : "0社"}</b></div>
      <i class="arrow"></i>
      <div class="step"><span>BM25</span><b>上位${d.params?.K_DOCS ?? 10}社</b></div>
      <i class="arrow"></i>
      <div class="step"><span>特徴語</span><b>PRF</b></div>
    </div>
    <div class="row"><span class="k">BM25 上位：</span>${top.map((t) => `<span class="chip plain">${esc(t)}</span>`).join("") || "（該当なし）"}</div>
    <div class="row"><span class="k">→ 次の輪へ</span>${next.map((t) => `<span class="chip">${esc(t)}${sc[t] != null ? ` <small>点 ${esc(sc[t].toFixed(2))}</small>` : ""}</span>`).join("") || `<span class="k">${node.round >= 3 ? "（3周目で止める）" : "（なし）"}</span>`}</div>
    ${excluded.length ? `<div class="row"><span class="k">外した候補：</span>${excluded.map((c) => `<span class="chip plain" title="${esc(c.excluded)}">${esc(c.surface || c.term)}</span>`).join("")}</div>
    <p class="small">${excluded.map((c) => `${esc(c.surface || c.term)}：${esc(c.excluded)}`).join("<br>")}</p>` : ""}
    <p class="small">道筋：${esc(path.join(" → "))}　／　対象 ${d.N}社・k1=${d.params?.k1}・b=${d.params?.b}${S.scene === "ripple" ? "　（語を押すと切りかわる）" : ""}</p>`);
}

$("#inside-btn").addEventListener("click", () => {
  if (S.insideOpen) { closeInside(); return; }
  const first = S.expand?.rounds?.[0]?.[0]?.id;
  if (first == null) { toast("輪が広がるまで少し待ってください"); return; }
  openInside(S.insideWord != null && S.layout?.nodes[S.insideWord] ? S.insideWord : first);
});

// =====================================================================
// result
// =====================================================================
async function showResult(keepInside = false) {
  const run = S.run;
  if (S.endOn) togglePitchEnd(false);      // 締めの場面は E キーを押したときだけ。結果に入るときは必ず消す
  S.rippleDone = false;                    // 2度押し防止
  if (!S.result) {
    $("#ripple-hint").textContent = "結果をまとめています…";
    $("#me").classList.add("busy");
    try { await S.resultP; } catch (e) { /* 下で扱う */ }
    $("#me").classList.remove("busy");
    if (run !== S.run) return;
    if (!S.result) { toast("結果を受け取れませんでした。もう一度触れてください", 4000); $("#ripple-hint").textContent = "触れると、結果へ"; S.rippleDone = true; return; }
  }
  // 音がふわっと高まる「ため」
  $("#ripple-hint").textContent = "";
  Sound.play("swell");
  await sleep(SWELL_MS);
  if (run !== S.run) return;
  if (!keepInside) closeInside();
  setScene("result");
  Sound.play("bell");
  const d = S.result;
  const inputs = S.expand.rounds[0];
  const companies = d.companies.slice(0, N_LANTERNS);
  const sectorOf = (c) => {
    const k = inputs.findIndex((x) => x.word === c.path[0]);
    if (k >= 0) return k;
    const by = c.by_input || {};
    let best = 0, bv = -1;
    inputs.forEach((x, i) => { const v = by[x.word] ?? -1; if (v > bv) { bv = v; best = i; } });
    return best;
  };
  const members = inputs.map(() => []);
  companies.forEach((c, i) => members[sectorOf(c)].push(i));
  S.sector = [];
  members.forEach((list, k) => list.forEach((i) => { S.sector[i] = k; }));

  // 会社が来ている泡ごとに水面の方角を等分する（会社が0社の泡は、人形の下に並べる）
  const live = inputs.map((_, k) => k).filter((k) => members[k].length);
  const n = Math.max(live.length, 1);
  const start = n <= 2 ? 180 : 180 + 180 / n;
  const center = [];
  live.forEach((k, j) => { center[k] = norm(start + (j * 360) / n); });
  const span = 360 / n;
  const empty = inputs.map((_, k) => k).filter((k) => !members[k].length);

  // 入力の泡：連想の語は消し、泡はその方角へ動かして明るくする（押すとその泡の会社だけ明るく）
  for (const [id, w] of wordEls) {
    const k = inputs.findIndex((x) => x.id === id);
    if (k < 0) { w.classList.add("gone"); continue; }
    w.classList.add("src");
    w.style.transition = "left .9s ease, top .9s ease, opacity 1s";
    const b = w.firstChild;
    b.classList.add("srcword");
    if (members[k].length) {
      place(w, ...xy(SRC_RING[0], SRC_RING[1], center[k]));
      b.innerHTML = `${esc(inputs[k].word)}<small>${members[k].length}社</small>`;
      b.title = `${inputs[k].word}から来た会社だけを明るくする`;
    } else {
      const j = empty.indexOf(k);
      place(w, CX + (j - (empty.length - 1) / 2) * 150, 528);
      b.classList.add("none");
      b.innerHTML = `${esc(inputs[k].word)}<small>上位${companies.length}社にはなし</small>`;
      b.title = `${inputs[k].word}は、有価証券報告書に出てこないか、ほかの泡より弱い語でした`;
    }
  }

  // 方角の中で、スコアの高い順に内側の弧から外へ並べる（まん中から左右に交互）
  const pos = fillSectors(members.map((list, k) => ({ list, center: center[k], span })).filter((g) => g.list.length));

  // 業界で見る：同じ灯り＋上位5業界の「上位の会社」（業種スコアに使った会社）のうち30社に入っていない会社
  S.view = "company";
  stage.dataset.view = "company";
  const lanternIdx = companies.map((_, i) => i);
  const want = new Set(d.industries.slice(0, N_IND).flatMap((x) => x.top_secs || []));
  d.companies.forEach((c, i) => { if (i >= companies.length && want.has(c.sec_code)) lanternIdx.push(i); });
  const ind = industryLayout(lanternIdx);
  lanternIdx.forEach((i) => { if (!pos[i]) pos[i] = ind.pos[i]; });   // 足した会社は、会社で見るでは見えない
  S.pos = { company: pos, industry: ind.pos };
  S.lanternIdx = lanternIdx;

  const layer = $("#lanterns");
  layer.replaceChildren();
  lanternIdx.forEach((i, n) => {
    const c = d.companies[i];
    const [x, y] = pos[i];
    const extra = i >= companies.length;
    const r = S.indRank[i];
    const b = el("button", "lantern" + (i < N_NAMED ? " big" : "") + (extra ? " extra" : "") + (r === N_IND ? " other" : ""));
    b.type = "button";
    b.dataset.i = i;
    b.dataset.sector = S.sector[i] ?? -1;
    b.dataset.ind = r;
    b.style.setProperty("--c", r < N_IND ? IND_COLORS[r] : IND_OTHER);
    b.style.transitionDelay = `0ms, ${(n % 12) * MOVE_STAGGER_MS}ms, ${(n % 12) * MOVE_STAGGER_MS}ms`;
    b.setAttribute("aria-label", `${i + 1}位 ${shortName(c.name)}（${c.industry}）`);
    b.dataset.name = shortName(c.name);       // 名前の札がない灯りは、マウスを乗せたら社名を小さく出す（style.css）
    const dot = el("span", "dot");
    const delay = 0.3 + (i % 15) * 0.07;
    dot.style.animationDelay = `${delay}s, ${delay}s`;
    if (!extra) Sound.play("light", { delay: delay + 0.15 });
    b.appendChild(dot);
    place(b, x, y);
    b.addEventListener("click", () => openCard(i));
    layer.appendChild(b);
  });
  renderIndustry(ind);
  // 泡が動き終わってから札の場所を決める（泡とも重ならないように）
  setTimeout(() => { if (run === S.run && S.view === "company") { placeTags(tagOrder(), pos); applyFocus(); } }, 950);

  renderTop(companies);
  S.focus = null;
  S.indSel = null;
  applyFocus();
  prefetchDetails(S.lanternIdx.map((i) => d.companies[i]), run);   // 上位30社が先、業界で見るときだけの灯りがあと
  countUp($("#count"), d.n_support, 1200);
  renderNote();
  setView("company");
  if (!companies.length) toast("つながる会社が見つかりませんでした。別の泡で試してください", 4000);
}

// 札を付ける灯りの順（先に置いた札ほど場所を取れる）。
// 会社で見るで泡を押しているときは、その泡の灯り全部（上位30社のうち）だけ。
// ほかの泡の灯りは暗くなっているので札を出さず、その分の場所を押した泡の札に回す
function tagOrder() {
  const n = Math.min(S.result?.companies.length || 0, N_LANTERNS);
  if (S.view !== "company" || S.focus == null) return [...Array(Math.min(N_NAMED, n)).keys()];
  return [...Array(n).keys()].filter((i) => S.sector[i] === S.focus);
}

// 名前の札：必ず灯りの外側（水面の中心から離れる向き）に置き、細い線で灯りとつなぐ。
// ほかの札・灯り・泡と重なるときは輪に沿って横にずらし、それでも置けない札は出さない（TOP10 の一覧で見られる）
const TAG_GAP = [14, 30, 48];                              // 灯りから札までの距離（近い順に試す。外の弧の灯りを越えて置けるように）
const TAG_SLIDE = [0, 14, -14, 28, -28, 42, -42, 58, -58]; // 輪に沿って横にずらす量（px）
const TAG_GAP_FOCUS = [...TAG_GAP, 66, 84, 104, 126, 150];  // 押した泡の灯りの札は、もっと遠くも試す（細い線でつなぐ）
const TAG_SLIDE_FOCUS = [...TAG_SLIDE, 74, -74, 92, -92, 112, -112, 134, -134];
const TAG_AREA = [8, 160, 1272, 792];                      // 札を置いてよい範囲（見出しの下）
function placeTags(order, pos) {
  const layer = $("#lanterns");
  layer.querySelectorAll(".tag, .leaders").forEach((t) => t.remove());
  layer.querySelectorAll(".lantern.named").forEach((b) => b.classList.remove("named"));
  const boxes = [];
  layer.querySelectorAll(".lantern").forEach((b) => {
    if (b.classList.contains("extra") && S.view !== "industry") return;
    if (S.view === "company" && S.focus != null && S.sector[+b.dataset.i] !== S.focus) return;   // 暗くなった灯りの上には札を重ねてよい
    const x = parseFloat(b.style.left), y = parseFloat(b.style.top);
    boxes.push([x - 9, y - 9, x + 9, y + 9]);
  });
  const centered = S.view === "industry" ? "#ind-labels .ilabel" : "#words .at.src";   // 泡（業界で見るでは業界の札）
  for (const w of document.querySelectorAll(centered)) {
    const x = parseFloat(w.style.left), y = parseFloat(w.style.top), ww = w.offsetWidth, hh = w.offsetHeight;
    boxes.push([x - ww / 2 - 4, y - hh / 2 - 4, x + ww / 2 + 4, y + hh / 2 + 4]);
  }
  if (S.view === "industry") {          // 左下のランキング
    const rk = $("#ind-rank");
    boxes.push([rk.offsetLeft, rk.offsetTop, rk.offsetLeft + rk.offsetWidth, rk.offsetTop + rk.offsetHeight]);
  }
  boxes.push([590, 300, 690, 500]);      // 人形と映り込み
  const hits = (b) => boxes.some((o) => b[0] < o[2] && b[2] > o[0] && b[1] < o[3] && b[3] > o[1]);
  const [ea, eb] = LANTERN_ELLIPSE;
  const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
  svg.setAttribute("class", "leaders");
  svg.setAttribute("width", "1280");
  svg.setAttribute("height", "800");
  layer.appendChild(svg);

  const focused = S.view === "company" && S.focus != null;
  const missed = [];
  order.forEach((i) => {
    const c = S.result.companies[i];
    if (!c || !pos[i]) return;
    const mine = focused && S.sector[i] === S.focus;   // 押した泡の灯りは、少し遠くまで探して置く
    const [x, y] = pos[i];
    // 外向きの向き n（楕円の法線）と、輪に沿う向き t
    let nx = (x - CX) / (ea * ea), ny = (y - CY) / (eb * eb);
    const len = Math.hypot(nx, ny) || 1;
    nx /= len; ny /= len;
    const tx = -ny, ty = nx;
    const t = el("span", "tag", shortName(c.name));
    t.dataset.i = i;
    t.dataset.sector = S.sector[i] ?? -1;
    t.dataset.ind = S.indRank[i];
    t.style.setProperty("--c", S.indRank[i] < N_IND ? IND_COLORS[S.indRank[i]] : IND_OTHER);
    t.style.animationDelay = `${i * 0.04}s`;
    layer.appendChild(t);
    const w = t.offsetWidth, h = t.offsetHeight;
    // 札の、灯りに近い端（角）が P に来るように置く。外向きの成分を強めて、札が灯りの内側にかからないように
    // 外側に置けないとき、押した泡の灯りだけは内側（水面の中心の向き）も試す（灯りが混んだ弧でも全部に札を付けるため）
    let best = null;
    for (const s of mine ? [1, -1] : [1]) {
      const mx = nx * s, my = ny * s;
      const fx = Math.max(-1, Math.min(1, mx * 1.8)), fy = Math.max(-1, Math.min(1, my * 1.8));
      for (const gap of mine ? TAG_GAP_FOCUS : TAG_GAP) {
        for (const sl of mine ? TAG_SLIDE_FOCUS : TAG_SLIDE) {
          const px = x + mx * gap + tx * sl, py = y + my * gap + ty * sl;
          const cx = px + fx * w / 2, cy = py + fy * h / 2;
          if ((cx - x) * mx + (cy - y) * my <= 0) continue;          // 灯りをまたいで反対側には置かない
          const b = [cx - w / 2, cy - h / 2, cx + w / 2, cy + h / 2];
          if (b[0] < TAG_AREA[0] || b[2] > TAG_AREA[2] || b[1] < TAG_AREA[1] || b[3] > TAG_AREA[3]) continue;
          if (hits(b)) continue;
          best = b;
          break;
        }
        if (best) break;
      }
      if (best) break;
    }
    if (!best) { t.remove(); missed.push(i); return; }    // 置けない札は出さない
    place(t, best[0], best[1]);
    boxes.push([best[0] - 3, best[1] - 3, best[2] + 3, best[3] + 3]);
    layer.querySelector(`.lantern[data-i="${i}"]`)?.classList.add("named");
    // 灯りの縁から、札のいちばん近い点まで細い線
    const qx = Math.max(best[0], Math.min(best[2], x)), qy = Math.max(best[1], Math.min(best[3], y));
    const d = Math.hypot(qx - x, qy - y);
    if (d > 9) {
      const line = document.createElementNS("http://www.w3.org/2000/svg", "line");
      line.setAttribute("class", "leader");
      line.setAttribute("x1", x + ((qx - x) / d) * 8);
      line.setAttribute("y1", y + ((qy - y) / d) * 8);
      line.setAttribute("x2", qx);
      line.setAttribute("y2", qy);
      line.dataset.sector = t.dataset.sector;
      line.dataset.ind = t.dataset.ind;
      line.style.setProperty("--c", t.style.getPropertyValue("--c"));
      svg.appendChild(line);
    }
  });
  return missed;   // 置けなかった灯り
}

function toggleFocus(id) {
  const k = S.expand.rounds[0].findIndex((x) => x.id === id);
  if (!S.sector.includes(k)) return;          // 会社が0社の泡
  S.focus = S.focus === k ? null : k;
  applyFocus();
  retagFocus();
}
// 押した泡の灯り全部に札を付けなおす（上位15社でない灯りにも。質疑でその場の言葉を入れたとき用）。泡を離したら上位15社に戻す
// 置けない札があったら、順を変えて置きなおし（置けなかった札を先に／逆の順）、置けた札がいちばん多い置き方を残す
function placeTagsBest(order, pos) {
  let missed = placeTags(order, pos);
  if (!missed.length) return missed;
  let best = { order, n: missed.length };
  const tries = [() => [...missed, ...order.filter((i) => !missed.includes(i))], () => [...order].reverse()];
  for (const make of tries) {
    const o = make();
    const m = placeTags(o, pos);
    if (m.length < best.n) best = { order: o, n: m.length };
    if (!m.length) return m;
  }
  return placeTags(best.order, pos);
}
function retagFocus() {
  if (S.view !== "company" || !S.pos) return;
  const run = S.run, f = S.focus;
  clearTimeout(S.tagTimer);
  S.tagTimer = setTimeout(() => {
    if (run !== S.run || S.view !== "company" || S.focus !== f) return;
    placeTagsBest(tagOrder(), S.pos.company);
    applyFocus();
  }, TAG_FOCUS_MS);
}
function applyFocus() {
  const byInd = S.view === "industry";
  const f = byInd ? S.indSel : S.focus;
  document.querySelectorAll("#lanterns .lantern, #lanterns .tag, #lanterns .leader").forEach((e) => {
    const on = f != null && +(byInd ? e.dataset.ind : e.dataset.sector) === f;
    e.classList.toggle("dim", f != null && !on);
    e.classList.toggle("lit", on);
  });
  (S.expand?.rounds?.[0] || []).forEach((x, k) => {
    const w = wordEls.get(x.id);
    if (w) w.firstChild.classList.toggle("on", !byInd && S.focus === k);
  });
  document.querySelectorAll("#ind-rank .irow, #ind-labels .ilabel[data-r]").forEach((e) => {
    e.classList.toggle("on", byInd && f === +e.dataset.r);
    e.classList.toggle("dim", byInd && f != null && f !== +e.dataset.r);
  });
}

// あなたを支える会社 TOP10
function renderTop(companies) {
  const list = $("#top-list");
  list.replaceChildren();
  companies.slice(0, 10).forEach((c, i) => {
    const li = el("li");
    const b = el("button", "top-row");
    b.type = "button";
    b.innerHTML = `<span class="rank">${i + 1}</span><span class="body"><b>${esc(shortName(c.name))}</b><span class="ind">${esc(c.industry)}</span><span class="pth">${esc(c.path.join(" → "))}</span></span>`;
    b.addEventListener("click", () => openCard(i));
    li.appendChild(b);
    list.appendChild(li);
  });
}
function setTop(open) {
  S.topOpen = open;
  $("#top-panel").hidden = !open || !$("#card").hidden;
  $("#top-btn").setAttribute("aria-expanded", String(open));
  $("#top-btn").textContent = open ? "TOP10 を閉じる" : "あなたを支える会社 TOP10";
}
$("#top-btn").addEventListener("click", () => {
  if (!$("#card").hidden) { closeCard(); setTop(true); return; }
  setTop(!S.topOpen);
});

// 社名を短く：全角英数を半角に（NFKC）、「株式会社」などを取る
function shortName(name) {
  return String(name).normalize("NFKC")
    .replace(/株式会社|有限会社|\(株\)/g, "")
    .replace(/ホールディングス/g, "HD")
    .replace(/\s+/g, (m, i, str) => (/[A-Za-z0-9&]/.test(str[i - 1] || "") && /[A-Za-z0-9&]/.test(str[i + m.length] || "") ? " " : ""))
    .trim();
}

function countUp(node, to, ms) {
  const t0 = performance.now();
  const step = () => {
    const p = Math.min(1, (performance.now() - t0) / ms);
    node.textContent = Math.round(to * (1 - Math.pow(1 - p, 3)));
    if (p < 1) setTimeout(step, 30);
  };
  step();
}

function fmtOku(v) {
  if (v == null) return "—";
  if (v >= 10000) return `${(v / 10000).toFixed(1)}兆円`;
  return `${v.toLocaleString()}億円`;
}

function markWords(text, words) {
  let h = esc(text);
  const ws = [...new Set(words.filter((w) => w && w.length >= 2))].sort((a, b) => b.length - a.length);
  for (const w of ws) h = h.split(esc(w)).join(`<mark>${esc(w)}</mark>`);
  return h;
}

// ---- 会社の説明（/api/company）。結果が出たら裏で順番に作り、カードと潜る画面はできしだい差し替える ----
const DETAIL = new Map();   // "証券コード|道筋" → {promise, data}
const detailKey = (c) => `${c.sec_code}|${c.path.join(",")}`;
function fetchDetail(c) {
  const k = detailKey(c);
  let e = DETAIL.get(k);
  if (!e) {
    e = { data: null };
    e.promise = getJSON(`/api/company/${c.sec_code}?path=${encodeURIComponent(c.path.join(","))}`)
      .then((d) => { e.data = d; return d; });
    e.promise.catch(() => DETAIL.delete(k));
    DETAIL.set(k, e);
  }
  return e.promise;
}
const detailNow = (c) => DETAIL.get(detailKey(c))?.data || null;
function prefetchDetails(companies, run) {
  let next = 0;
  const worker = async () => {
    while (run === S.run && next < companies.length) {
      const c = companies[next++];
      try { await fetchDetail(c); } catch (e) { /* 失敗したら開いたときにもう一度 */ }
    }
  };
  for (let k = 0; k < PREFETCH_CONCURRENCY; k++) worker();
}

function onelineOf(d) {
  const ex = d?.explanation;
  if (!ex) return null;
  if (ex.oneline?.text) return ex.oneline.text;
  const first = ex.explanation?.[0]?.text;        // LLM を使えなかったとき：概要の文の頭
  return first ? (first.length > 40 ? first.slice(0, 38) + "…" : first) : null;
}

function openCard(i) {
  const c = S.result.companies[i];
  S.picked = i;
  document.querySelectorAll("#lanterns .lantern").forEach((b) => b.classList.toggle("sel", +b.dataset.i === i));
  $("#top-panel").hidden = true;
  $("#ind-panel").hidden = true;
  const card = $("#card");
  const ev = c.evidence;
  const quote = ev ? `<p class="quote">「${markWords(ev.snippet, c.path)}」<span class="src">${esc(FIELD_NAMES[ev.field] || ev.field)}より</span></p>` : "";
  const ns = c.net_sales || {};
  const words = (c.top_words || []).slice(0, 3).map((w) => w.word).join("・");
  card.innerHTML = `
    <div class="head">
      <p class="name">${esc(shortName(c.name))}${c.has_benefit ? '<span class="perk">株主優待あり</span>' : ""}<span class="ind">${esc(c.industry)}　·　${esc(c.sec_code)}</span></p>
      <button class="close" type="button" aria-label="閉じる">×</button>
    </div>
    <p class="path">あなた → ${esc(c.path.join(" → "))}</p>
    <div class="oneline"><span class="lbl">ひとことで言うと</span><p class="txt loading">読んでいます…</p></div>
    <div class="brands"></div>
    ${quote}
    <div class="metrics">
      <p>${esc(salesLabel(ns.label))}<br><b>${fmtOku(ns.value_oku_yen)}</b></p>
      <p>決算期<br><b>${esc(ns.period_end ? ns.period_end.slice(0, 7).replace("-", "年") + "月" : "—")}</b></p>
      <p style="grid-column: span 2">効いた単語<br><b>${esc(words || "—")}</b></p>
    </div>
    <button class="dive" type="button">潜って、くわしく見る</button>${PITCH ? `<p class="ragflash">${esc(PITCH_RAG)}</p>` : ""}`;
  card.hidden = false;
  if (PITCH) setTimeout(() => card.querySelector(".ragflash")?.classList.add("off"), PITCH_RAG_MS);
  card.style.animation = "none";
  void card.offsetWidth;
  card.style.animation = "";
  card.querySelector(".close").addEventListener("click", closeCard);
  card.querySelector(".dive").addEventListener("click", () => enterDive(i));
  const fill = (d) => {
    if (S.picked !== i || S.scene !== "result") return;
    const one = onelineOf(d);
    const t = card.querySelector(".oneline .txt");
    t.classList.remove("loading");
    t.textContent = one || "情報が足りません";
    // 引用が子会社名の並びなどのときは、説明の2文目が根拠にした文に差し替える
    const q = card.querySelector(".quote");
    const ex = d?.explanation;
    if (ex && (!ev || listy(ev.text))) {
      const no = ex.explanation?.[1]?.sources?.[0] ?? ex.explanation?.[0]?.sources?.[0];
      const src = (ex.sentences || []).find((x) => x.no === no);
      if (src) {
        const t = src.text.length > 110 ? src.text.slice(0, 108) + "…" : src.text;
        const html = `「${markWords(t, c.path)}」<span class="src">${esc(FIELD_NAMES[src.field] || src.field)}より</span>`;
        if (q) q.innerHTML = html;
        else card.querySelector(".brands").insertAdjacentHTML("afterend", `<p class="quote">${html}</p>`);
      }
    }
    const brands = d?.explanation?.brands || [];
    card.querySelector(".brands").innerHTML = brands.length
      ? `<span class="lbl">知っている店・商品</span>${brands.map((b) => `<span class="brand">${esc(b)}</span>`).join("")}` : "";
  };
  const now = detailNow(c);
  if (now) fill(now);
  else fetchDetail(c).then(fill).catch(() => {
    if (S.picked !== i) return;
    const t = card.querySelector(".oneline .txt");
    t.classList.remove("loading");
    t.textContent = "説明を読み込めませんでした";
  });
}
function closeCard() {
  $("#card").hidden = true;
  S.picked = null;
  if (S.topOpen && S.view === "company") $("#top-panel").hidden = false;
  if (S.view === "industry" && S.indSel != null) $("#ind-panel").hidden = false;
  document.querySelectorAll("#lanterns .lantern.sel").forEach((b) => b.classList.remove("sel"));
}

function listy(text) {
  return (text.match(/\(株\)|㈱|株式会社/g) || []).length >= 3 || (text.match(/、/g) || []).length >= 8;
}

function salesLabel(label) {
  return (label || "売上高").split("→").pop().replace(/（IFRS）|（US-GAAP）|（単体）/g, "").trim() || "売上高";
}

// =====================================================================
// dive：企業に潜る
// =====================================================================
function enterDive(i) {
  const c = S.result.companies[i];
  S.diveI = i;
  if (S.scene !== "dive") Sound.play("dive");
  Sound.setUnderwater(true);
  setScene("dive");
  renderDive(c, detailNow(c));
  if (!detailNow(c)) {
    fetchDetail(c).then((d) => { if (S.scene === "dive" && S.diveI === i) renderDive(c, d); })
      .catch(() => { if (S.scene === "dive" && S.diveI === i) renderDive(c, { failed: true }); });
  }
}

function surface() {
  Sound.setUnderwater(false);
  Sound.play("drop");
  setScene("result");
  const i = S.diveI;
  S.diveI = null;
  if (i != null) openCard(i);
}

function salesStory(series, label) {
  const vals = (series || []).map((v) => (v == null ? null : Math.round(v / 1e8)));
  const known = vals.map((v, k) => [v, k]).filter(([v]) => v != null);
  if (known.length < 2) return { pts: null, text: "5年分の数字がそろっていません" };
  const [first, k0] = known[0], [last, k1] = known[known.length - 1];
  const years = known.length;     // 5年分の数字なら「5年で」
  const pct = first > 0 ? Math.round((last / first - 1) * 100) : null;
  const sign = pct == null ? "" : pct > 0 ? "＋" : pct < 0 ? "−" : "±";
  const verb = pct == null ? "変わりました" : Math.abs(pct) < 3 ? "ほとんど変わっていません" : pct > 0 ? "増えました" : "減りました";
  const head = pct == null ? "" : `${years}年で${sign}${Math.abs(pct)}％。`;
  const lo = Math.min(...known.map(([v]) => v)), hi = Math.max(...known.map(([v]) => v)), span = hi - lo || 1;
  const pts = known.map(([v, k]) => [Math.round((k / (vals.length - 1)) * 270) + 3, Math.round(52 - ((v - lo) / span) * 44)]);
  return { pts, head, text: `${label}は${fmtOku(first)}から${fmtOku(last)}に${verb}` };
}

function holderHtml(d) {
  const sh = d.shareholder || {};
  let perk;
  if (sh.has_benefit) {
    const b = sh.benefit || {};
    const no = b.summary?.sources?.[0];
    perk = `<p class="perk-txt"><span class="ptag">株主優待</span>${esc(b.summary?.text || "内容を読み込めませんでした")}${
      no ? `<button class="srcno" type="button" data-bno="${no}" aria-label="根拠の文 ${no}">${no}</button>` : ""}</p><p class="srcbox bsrc" hidden></p>`;
  } else if (sh.has_benefit === false) perk = `<p class="perk-txt"><span class="ptag off">株主優待</span>なし</p>`;
  else perk = `<p class="perk-txt"><span class="ptag off">株主優待</span>記載が見つかりませんでした</p>`;
  // 1株あたり配当の5年（「－」は無配・記載なし）
  const vals = sh.dividend_per_share || [];
  const y1 = +(d.period_end || "").slice(0, 4);
  let div = `<p class="note">1株あたり配当：記載が見つかりませんでした</p>`;
  if (vals.some((v) => v != null)) {
    const hi = Math.max(...vals.filter((v) => v != null)) || 1;
    div = `<div class="divs" role="img" aria-label="1株あたり配当の推移">${vals.map((v, k) => `<div class="dv"><span class="v">${v == null ? "－" : fmtYen(v)}</span><span class="bar" style="height:${v == null ? 0 : Math.max(3, Math.round((v / hi) * 22))}px"></span><span class="y">${y1 ? y1 - (vals.length - 1 - k) : ""}</span></div>`).join("")}</div>
      <p class="note">1株配当（円）。－は配当なしか記載なし。株式分割の前後で額が変わります</p>`;
  }
  return `${perk}${div}<p class="note">${esc(sh.note || "有価証券報告書の提出時点の情報です")}</p>`;
}
function fmtYen(v) {
  return (Math.round(v * 100) / 100).toLocaleString();
}

function renderDive(c, d) {
  const box = $("#dive");
  const ex = d?.explanation;
  const loading = !d;
  const inputs = S.expand.rounds[0];
  const k = S.sector[S.diveI];
  const chain = ["あなた", ...c.path, shortName(c.name)];

  // なにをしている会社？（2文と根拠の番号）
  let what = `<p class="loading">読んでいます…</p>`;
  if (d?.failed) what = `<p>説明を読み込めませんでした</p>`;
  else if (ex) {
    what = (ex.explanation || []).map((e, n) => `<p class="sent">${esc(e.text)}${(e.sources || []).map((no) =>
      `<button class="srcno" type="button" data-no="${no}" aria-label="根拠の文 ${no}">${no}</button>`).join("")}</p>`).join("")
      + `<p class="srcbox" hidden></p>`;
  }
  // 売上の波
  const label = salesLabel(d?.series_label?.net_sales || c.net_sales?.label);
  const st = d ? salesStory(d.series?.net_sales, label) : null;
  let sales = `<p class="loading">読んでいます…</p>`;
  if (st && st.pts) {
    const pl = st.pts.map((q) => q.join(",")).join(" ");
    const end = st.pts[st.pts.length - 1];
    sales = `<svg role="img" aria-label="${esc(label)}の推移" width="276" height="58" viewBox="0 0 276 58"><polyline points="${pl}" fill="none" stroke="#F2B66D" stroke-width="2.5" stroke-linecap="round" stroke-linejoin="round"/><circle cx="${end[0]}" cy="${end[1]}" r="4.5" fill="#F2B66D"/></svg>
      <p class="big">${esc(st.head)}</p><p>${esc(st.text)}</p>`;
  } else if (st) sales = `<p>${esc(st.text)}</p>`;
  // ここで、はたらくと
  const w = d?.work || {};
  const man = w.avg_salary_yen ? `${Math.round(w.avg_salary_yen / 1e4).toLocaleString()}万円` : "—";
  const work = d ? `<div class="grid"><p>平均年収<br><b>${man}</b></p><p>平均勤続<br><b>${w.avg_tenure_years != null ? w.avg_tenure_years + "年" : "—"}</b></p><p>従業員<br><b>${w.employees_single != null ? w.employees_single.toLocaleString() + "人" : "—"}</b></p></div><p class="note">提出会社（単体）の値</p>`
    : `<p class="loading">読んでいます…</p>`;
  // 気をつけていること
  const risks = ex?.risks || [];
  const risk = ex ? (risks.length ? `<div class="chips">${risks.map((r) => `<span class="chip">${esc(r.text)}</span>`).join("")}</div><p class="note">有価証券報告書「事業等のリスク」より</p>` : `<p>見つかりませんでした</p>`)
    : `<p class="loading">読んでいます…</p>`;
  // 株主になると：優待のひとこと（RAG）と、1株あたり配当の5年
  const holder = d && !d.failed ? holderHtml(d) : `<p class="loading">読んでいます…</p>`;
  // となりの灯り：同じ泡から来たほかの会社
  const near = S.result.companies.slice(0, N_LANTERNS).map((x, j) => [x, j])
    .filter(([x, j]) => j !== S.diveI && S.sector[j] === k).slice(0, N_NEIGHBORS);

  box.innerHTML = `
    <div class="veil"></div><div class="glow"></div>
    <button id="surface" type="button">水面にもどる ↑</button>
    <ol class="chain" aria-label="あなたとのつながり">${chain.map((t, n) => `<li>${n ? '<span class="line"></span>' : ""}<span class="node ${n === 0 ? "me" : n === chain.length - 1 ? "co" : ""}"><span class="dot"></span><span class="t">${esc(t)}</span></span></li>`).join("")}</ol>
    <div class="orb-ring"></div><div class="orb-ring" style="animation-delay:2.5s"></div>
    <div class="orb"></div>
    <div class="orb-name"><p class="nm">${esc(shortName(c.name))}</p><p class="sub">${esc(c.industry)}　·　${esc(c.sec_code)}</p>
      ${onelineOf(d) ? `<p class="one">${esc(onelineOf(d))}</p>` : ""}</div>
    <section class="bub what" style="animation-delay:.15s, .15s"><p class="h">なにをしている会社？</p>${what}</section>
    <section class="bub sales" style="animation-delay:.3s, 1s"><p class="h">${esc(label)}の波（5年）</p>${sales}</section>
    <section class="bub work" style="animation-delay:.45s, .5s"><p class="h">ここで、はたらくと</p>${work}</section>
    <section class="bub risk" style="animation-delay:.6s, 1.5s"><p class="h">気をつけていること</p>${risk}</section>
    <section class="bub holder" style="animation-delay:.75s, 2s"><p class="h">株主になると</p>${holder}</section>
    <div class="neighbors">${near.length ? `<span class="lbl">となりの灯り</span>${near.map(([x, j]) => `<button type="button" class="nb" data-j="${j}"><span class="d"></span><span><b>${esc(shortName(x.name))}</b><br><small>同じ「${esc(inputs[k].word)}」から</small></span></button>`).join("")}` : ""}</div>`;

  box.querySelector("#surface").addEventListener("click", surface);
  box.querySelectorAll(".nb").forEach((b) => b.addEventListener("click", () => { Sound.play("pop"); enterDive(+b.dataset.j); }));
  const bsrc = box.querySelector(".bsrc");
  box.querySelectorAll("[data-bno]").forEach((b) => b.addEventListener("click", () => {
    const s = (d.shareholder?.benefit?.sentences || []).find((x) => x.no === +b.dataset.bno);
    if (!s) return;
    bsrc.hidden = !bsrc.hidden;
    bsrc.innerHTML = `<span class="k">[${s.no}] 有価証券報告書「株主に対する特典」より</span>${esc(s.text.length > 120 ? s.text.slice(0, 118) + "…" : s.text)}`;
  }));
  const srcbox = box.querySelector(".srcbox");
  box.querySelectorAll(".srcno").forEach((b) => b.addEventListener("click", () => {
    const no = +b.dataset.no;
    const s = (ex.sentences || []).find((x) => x.no === no);
    if (!s) return;
    const same = !srcbox.hidden && srcbox.dataset.no === String(no);
    srcbox.hidden = same;
    srcbox.dataset.no = no;
    srcbox.innerHTML = `<span class="k">[${no}] ${esc(FIELD_NAMES[s.field] || s.field)}より</span>${esc(s.text.length > 160 ? s.text.slice(0, 158) + "…" : s.text)}`;
  }));
}

// =====================================================================
// 業界で見る（再検索しない。/api/result の業種ランキングと同じ灯りを使う）
// =====================================================================
// 方角ごとに、スコアの高い順に内側の弧から外へ並べる（まん中から左右に交互）。groups: [{list: 会社の番号, center, span}]
function fillSectors(groups) {
  const [ex, ey] = LANTERN_ELLIPSE;
  const pos = [];
  groups.forEach(({ list, center, span }) => {
    const usable = Math.max(span - SECTOR_MARGIN, 10);
    let arc = 0, idx = 0;
    while (idx < list.length) {
      const f = LANTERN_ARCS.f0 + arc * LANTERN_ARCS.step;
      const rMean = ((ex + ey) / 2) * f;
      const step = (LANTERN_GAP / rMean) * (180 / Math.PI);
      const cap = Math.max(1, Math.floor(usable / step) + 1);
      const row = list.slice(idx, idx + cap);
      const shift = arc % 2 && row.length > 1 ? step / 2 : 0;   // 弧ごとに半分ずらして縦に並ばないように
      row.forEach((i, j) => {
        const off = j === 0 ? 0 : Math.ceil(j / 2) * (j % 2 ? 1 : -1);
        const [x, y] = xy(ex * f, ey * f, center + off * step + shift);
        pos[i] = [Math.max(30, Math.min(1250, x)), Math.max(182, Math.min(758, y))];
      });
      idx += cap;
      arc++;
    }
  });
  return pos;
}

// 業界ごとの方角：上位5業界とその他。方角の広さは灯りの数に比例（少ない業界も最低 IND_MIN_WEIGHT 社ぶん）
function industryLayout(lanternIdx) {
  const d = S.result;
  const inds = d.industries.slice(0, N_IND);
  const rankOf = new Map(inds.map((x, r) => [x.industry, r]));
  S.indRank = [];
  const lists = [...inds.map(() => []), []];
  lanternIdx.forEach((i) => {
    const r = rankOf.get(d.companies[i].industry) ?? N_IND;
    S.indRank[i] = r;
    lists[r].push(i);
  });
  const groups = lists.map((list, r) => ({ list, r })).filter((g) => g.list.length);
  const wsum = groups.reduce((sum, g) => sum + Math.max(g.list.length, IND_MIN_WEIGHT), 0);
  let a = IND_START;
  groups.forEach((g) => {
    g.span = (360 * Math.max(g.list.length, IND_MIN_WEIGHT)) / wsum;
    g.center = norm(a + g.span / 2);
    a += g.span;
  });
  return { inds, groups, pos: fillSectors(groups) };
}

// 見出し・業界の札・ランキングを作る（表示は style.css の data-view で切り替え）
function renderIndustry({ inds, groups }) {
  S.inds = inds;
  const top = inds[0];
  $("#ind-name").textContent = top ? top.industry : "—";
  $("#ind-name").style.color = IND_COLORS[0];

  // 業界の札：入力の泡と同じ輪の、その業界の方角に
  const labels = $("#ind-labels");
  labels.replaceChildren();
  groups.forEach((g) => {
    const other = g.r === N_IND;
    const t = el(other ? "span" : "button", "ilabel" + (other ? " other" : ""));
    if (!other) {
      t.type = "button";
      t.dataset.r = g.r;
      t.title = `${inds[g.r].industry}の灯りだけ明るくして、くわしく見る`;
      t.addEventListener("click", () => openIndPanel(g.r));
    }
    t.style.setProperty("--c", other ? IND_OTHER : IND_COLORS[g.r]);
    t.innerHTML = `<span class="d"></span>${other ? "" : `<span class="no">${g.r + 1}</span>`}${esc(other ? "その他" : inds[g.r].industry)}<small>${g.list.length}社</small>`;
    place(t, ...xy(SRC_RING[0], SRC_RING[1], g.center));
    labels.appendChild(t);
  });

  // 左下のランキング（業種スコア＝その業種の上位5社のスコアの平均）
  const hi = top ? top.score : 1;
  $("#ind-rank").innerHTML = `<p class="ttl">あなたに近い業界</p><ol>${inds.map((x, r) => `<li><button type="button" class="irow" data-r="${r}" style="--c:${IND_COLORS[r]}" aria-label="${r + 1}位 ${esc(x.industry)}（ふだんの${x.score.toFixed(2)}倍）"><span class="no">${r + 1}</span><span class="d"></span><span class="nm">${esc(x.industry)}</span><span class="bar"><span style="width:${Math.max(4, Math.round((x.score / hi) * 100))}%"></span></span></button></li>`).join("")}</ol><p class="small">業種スコア＝その業界の上位5社の平均点が、ふだん（一般的な入力のとき）の何倍か</p>`;
  $("#ind-rank").querySelectorAll(".irow").forEach((b) => b.addEventListener("click", () => openIndPanel(+b.dataset.r)));
  $("#ind-panel").hidden = true;
}

// 業界のパネル：その業界の灯りだけ明るく／どの泡のどの単語から来たか／上位の会社／はたらく（中央値）
function openIndPanel(r) {
  if (S.indSel === r && !$("#ind-panel").hidden) { closeIndPanel(); return; }
  const d = S.result;
  const x = S.inds[r];
  S.indSel = r;
  if (!$("#card").hidden) { $("#card").hidden = true; S.picked = null; document.querySelectorAll("#lanterns .lantern.sel").forEach((b) => b.classList.remove("sel")); }
  applyFocus();
  Sound.play("pop");
  const color = IND_COLORS[r];
  // 数えるのは、いま画面に出ているその業界の灯りだけ（業界の札の社数と合う）
  const cos = S.lanternIdx.filter((i) => S.indRank[i] === r).map((i) => [d.companies[i], i]);

  // どの泡のどの単語から来たか（その業界の灯りの道筋：最初の泡 → 最後の単語）
  const inputs = S.expand.rounds[0].map((n) => n.word);
  const by = new Map();
  cos.forEach(([c]) => {
    let b = c.path[0];
    if (!b) {   // 道筋がない会社は、いちばん効いた泡に入れる（会社で見るの方角の決め方と同じ）
      const sc = c.by_input || {};
      b = inputs.reduce((best, w) => ((sc[w] ?? -1) > (sc[best] ?? -1) ? w : best), inputs[0]);
    }
    const e = by.get(b) || { n: 0, words: new Map() };
    e.n++;
    const w = c.path[c.path.length - 1];
    if (w !== b) e.words.set(w, (e.words.get(w) || 0) + 1);
    by.set(b, e);
  });
  const from = [...by.entries()].sort((a, b) => b[1].n - a[1].n).map(([b, e]) => {
    const ws = [...e.words.entries()].sort((a, b) => b[1] - a[1]).slice(0, 3).map(([w]) => w);
    return `<li><span class="src">${esc(b)}</span><span class="arrow">→</span><span class="ws" title="${esc(ws.join("・"))}">${esc(ws.length ? ws.join("・") : "その単語から直接")}</span><span class="n">${e.n}社</span></li>`;
  }).join("");

  // 上位の会社（業種スコアに使った会社）
  const tops = (x.top_secs || []).map((s) => d.companies.findIndex((c) => c.sec_code === s)).filter((i) => i >= 0);
  const rows = tops.map((i, k) => {
    const c = d.companies[i];
    return `<li><button type="button" class="top-row" data-i="${i}"><span class="rank">${k + 1}</span><span class="body"><b>${esc(shortName(c.name))}</b>${c.has_benefit ? '<span class="perk">優待</span>' : ""}<span class="pth">${esc(c.path.join(" → "))}</span></span></button></li>`;
  }).join("");

  // はたらく（その業界の対象企業の中央値。提出会社単体の値）
  const w = x.work || {};
  const sal = w.median_salary_yen ? `${Math.round(w.median_salary_yen / 1e4).toLocaleString()}万円` : "—";
  const ten = w.median_tenure_years != null ? `${Math.round(w.median_tenure_years * 10) / 10}年` : "—";

  const panel = $("#ind-panel");
  panel.style.setProperty("--c", color);
  panel.innerHTML = `
    <div class="head">
      <p class="name"><span class="d"></span>${esc(x.industry)}<span class="ind" title="上位5社の平均 ${(x.mean_top ?? x.score).toFixed(2)}">${r + 1}位　·　ふだんの ${x.score.toFixed(2)} 倍</span></p>
      <button class="close" type="button" aria-label="閉じる">×</button>
    </div>
    <div><span class="lbl">どの泡の、どの単語から来たか（灯り${cos.length}社）</span><ul class="from">${from || "<li>—</li>"}</ul></div>
    <div><span class="lbl">この業界で上位の会社（押すとカード）</span><ol class="tops">${rows}</ol></div>
    <div class="work"><span class="lbl">この業界で、はたらくと（中央値）</span>
      <div class="grid"><p>平均年収<br><b>${sal}</b></p><p>平均勤続<br><b>${ten}</b></p></div>
      <p class="note">この業界の対象${w.n_companies ?? "—"}社の、提出会社（単体）の値の中央値</p></div>`;
  panel.hidden = false;
  panel.style.animation = "none";
  void panel.offsetWidth;
  panel.style.animation = "";
  panel.querySelector(".close").addEventListener("click", closeIndPanel);
  panel.querySelectorAll(".top-row").forEach((b) => b.addEventListener("click", () => openCard(+b.dataset.i)));
}
function closeIndPanel() {
  $("#ind-panel").hidden = true;
  S.indSel = null;
  applyFocus();
}

function renderNote() {
  const d = S.result;
  const n = Math.min(d.companies.length, N_LANTERNS);
  const src = "出典：EDINET 有価証券報告書。企業を知る入口で、売買をすすめるものではありません";
  $("#note").innerHTML = S.view === "industry"
    ? `色は業種スコアの上位${N_IND}業界（ほかは「その他」）。業種スコア＝上位5社の平均点が、ふだんの何倍か<br>${src}`
    : `灯りはスコア上位${n}社。「${d.n_support}社」は、${esc(d.support_rule)}の数<br>${src}`;
}

// 切り替え：灯りが「泡の方角」と「業界の方角」のあいだをゆっくり移動する
function setView(v) {
  document.querySelectorAll("#view-toggle button").forEach((b) => b.setAttribute("aria-checked", String(b.dataset.view === v)));
  if (S.view === v || !S.pos) return;
  S.view = v;
  stage.dataset.view = v;
  closeCard();
  $("#ind-panel").hidden = true;
  setTop(false);
  S.focus = null;
  S.indSel = null;
  Sound.play("shift", { back: v === "company" });
  document.querySelectorAll("#lanterns .tag, #lanterns .leaders").forEach((t) => t.remove());
  document.querySelectorAll("#lanterns .lantern.named").forEach((b) => b.classList.remove("named"));
  const pos = S.pos[v];
  document.querySelectorAll("#lanterns .lantern").forEach((b) => { const p = pos[+b.dataset.i]; if (p) place(b, p[0], p[1]); });
  applyFocus();
  renderNote();
  const run = S.run;
  clearTimeout(S.tagTimer);
  S.tagTimer = setTimeout(() => {
    if (run !== S.run || S.view !== v) return;
    placeTags(tagOrder(), pos);
    applyFocus();
  }, MOVE_MS + 12 * MOVE_STAGGER_MS);
}
document.querySelectorAll("#view-toggle button").forEach((b) => b.addEventListener("click", () => setView(b.dataset.view)));

function resetResult() {
  if (S.endOn) togglePitchEnd(false);
  $("#ind-labels").replaceChildren();
  $("#ind-panel").hidden = true;
  S.view = "company";
  S.pos = null;
  S.indSel = null;
  S.focus = null;
  stage.dataset.view = "company";
  document.querySelectorAll("#view-toggle button").forEach((b) => b.setAttribute("aria-checked", String(b.dataset.view === "company")));
  setTop(false);
}

$("#restart").addEventListener("click", () => {
  S.run++;
  if (S.endOn) togglePitchEnd(false);     // 締めの場面を残したまま戻ると、次の結果でいきなり締めが出てしまう
  closeCard();
  closeInside();
  $("#words").replaceChildren();
  $("#lanterns").replaceChildren();
  $("#ind-labels").replaceChildren();
  $("#ind-panel").hidden = true;
  S.view = "company";
  S.pos = null;
  S.indSel = null;
  stage.dataset.view = "company";
  document.querySelectorAll("#view-toggle button").forEach((b) => b.setAttribute("aria-checked", String(b.dataset.view === "company")));
  $("#rings").replaceChildren();
  wordEls.clear();
  setRound(0, "");
  setTop(false);
  setScene("float");
});

// =====================================================================
// 自分に触れる
// =====================================================================
$("#me").addEventListener("click", () => {
  if (S.scene === "float") {
    Sound.startBgm();                      // 最初に触れたときに BGM をフェードイン
    Sound.play("drop");
    enterInput();
  } else if (S.scene === "input") {
    const draft = $("#draft");
    if (draft.value.trim() && addWord(draft.value)) draft.value = "";
    if (!S.words.length) { toast("まず泡を1つ浮かべてください"); draft.focus(); return; }
    Sound.play("drop");
    startRipple();
  } else if (S.scene === "ripple") {
    if (S.rippleDone) { Sound.play("drop"); showResult(); }
  }
});

document.addEventListener("keydown", (e) => {
  if (e.key !== "Escape") return;
  if (S.endOn) togglePitchEnd(false);
  else if (S.scene === "dive") surface();
  else if (!$("#card").hidden) closeCard();
  else if (S.insideOpen) closeInside();
  else if (!$("#ind-panel").hidden) closeIndPanel();
  else if (S.focus != null) { S.focus = null; applyFocus(); retagFocus(); }
});

// 消音ボタン
function renderMute() {
  const b = $("#mute");
  b.setAttribute("aria-pressed", String(Sound.muted));
  b.setAttribute("aria-label", Sound.muted ? "音を出す" : "音を消す");
  b.title = Sound.muted ? "音を出す" : "音を消す";
  b.classList.toggle("off", Sound.muted);
}
$("#mute").addEventListener("click", () => { Sound.toggleMute(); renderMute(); });
renderMute();

// ?w=コンビニ,旅行 で泡を最初から浮かべておける（発表のデモ用）
const preset = new URLSearchParams(location.search).get("w");
if (preset) preset.split(/[,、]/).forEach((w) => { if (w.trim() && S.words.length < MAX_WORDS) S.words.push(w.trim()); });
// ?pitch=1：最初の水面に問いかけと、アプリ名・名前を出す（発表用。パワポなしでデモだけで話すため）
if (PITCH) {
  $("#pitch-q .q").innerHTML = PITCH_QUESTION;
  $("#pitch-end .copy").textContent = PITCH_END_COPY;
  $("#pitch-end .name").textContent = PITCH_END_NAME;
  $("#pitch-end .disc").textContent = PITCH_END_DISC;
  $("#pitch-q").hidden = false;
}
setScene("float");
