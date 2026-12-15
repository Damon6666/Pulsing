/* Pulsing · Scaling demo
   A real-numbers replay of the 1 → 1,024 agent runs:
   - the starfield is the task (one dot per unit); dots light up as units pass the task's test, from the centre outward
   - the reactor is the model service; each agent is one stream (a filament) with pulses travelling along it
   Numbers come from data/scaling-demo.json (six measured levels for each of the two tasks). */
(() => {
  "use strict";

  const $ = (s, r = document) => r.querySelector(s);
  const $$ = (s, r = document) => Array.from(r.querySelectorAll(s));
  const clamp = (v, a, b) => Math.max(a, Math.min(b, v));
  const lerp = (a, b, t) => a + (b - a) * t;
  const TAU = Math.PI * 2;

  const LEVELS = ["1", "8", "64", "256", "512", "1024"];
  const RUN_MS = 18000;             // 15 minutes of wall-clock, compressed
  const BUDGET_S = 900;
  const PAL = ["93,242,194", "111,141,255", "185,140,255", "255,196,107"];
  const LIT_COLORS = ["93,242,194", "93,242,194", "93,242,194", "93,242,194", "93,242,194", "93,242,194", "111,141,255", "185,140,255", "255,196,107", "255,112,145"];

  const fmtInt = (n) => Math.round(n).toLocaleString("en-US");
  const fmtClock = (s) => {
    const v = Math.max(0, Math.min(BUDGET_S, s));
    const m = Math.floor(v / 60);
    const ss = Math.floor(v % 60);
    return `${String(m).padStart(2, "0")}:${String(ss).padStart(2, "0")}`;
  };
  const fmtLevel = (lv) => (lv === "1024" ? "1,024" : lv);

  function mulberry32(seed) {
    let a = seed >>> 0;
    return () => {
      a |= 0; a = (a + 0x6D2B79F5) | 0;
      let t = Math.imul(a ^ (a >>> 15), 1 | a);
      t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
      return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
    };
  }
  // stable hash of an index (no expensiveness, deterministic per dot)
  const hash = (k) => {
    const x = Math.sin(k * 12.9898 + 78.233) * 43758.5453;
    return x - Math.floor(x);
  };

  const state = {
    data: null,
    task: "easy",
    level: "1024",
    t: 0,
    running: false,
    startedAt: 0,
    raf: 0,
    auto: true,
  };

  const wrap = $("#stageWrap");
  const canvas = $("#stageCanvas");
  const ctx = canvas.getContext("2d");
  const ladderEl = $("#ladder");
  const stampEl = $("#stamp");

  let cw = 0, ch = 0, dpr = 1;

  /* ------------------------------------------------------------------ mosaic: the task's units as a starfield */
  const mos = { n: 0, base: null, lit: null, litCtx: null, litCount: 0, order: null, px: null, py: null, radius: 1.0, task: "" };

  function buildMosaic() {
    if (!cw || !ch || !state.data) return;
    const taskKey = state.task;
    const units = state.data.tasks[taskKey].units;
    const cell = Math.sqrt((cw * ch) / units) * 1.02;
    const cols = Math.max(8, Math.floor(cw / cell));
    const rows = Math.max(8, Math.floor(ch / cell));
    const n = cols * rows;
    const rnd = mulberry32(taskKey === "easy" ? 20261215 : 20261216);

    const px = new Float32Array(n), py = new Float32Array(n);
    const xStep = cw / cols, yStep = ch / rows;
    for (let j = 0; j < rows; j++) {
      for (let i = 0; i < cols; i++) {
        const k = j * cols + i;
        px[k] = (i + 0.5 + (rnd() - 0.5) * 0.72) * xStep;
        py[k] = (j + 0.5 + (rnd() - 0.5) * 0.72) * yStep;
      }
    }

    // bloom order: distance from the centre, with noise → the light spreads like a wave
    const cx = cw / 2, cy = ch / 2;
    const maxD = Math.hypot(cx, cy);
    const score = new Float32Array(n);
    for (let k = 0; k < n; k++) {
      const d = Math.hypot(px[k] - cx, py[k] - cy) / maxD;
      score[k] = d * (0.76 + 0.46 * rnd()) + (rnd() - 0.5) * 0.035;
    }
    const order = new Uint32Array(n);
    for (let i = 0; i < n; i++) order[i] = i;
    order.sort((a, b) => score[a] - score[b]);

    mos.n = n; mos.px = px; mos.py = py; mos.order = order;
    mos.radius = Math.max(0.85, Math.min(1.55, cell * 0.34));
    mos.task = taskKey;

    // base layer: every dot, dim
    mos.base = document.createElement("canvas");
    mos.base.width = canvas.width; mos.base.height = canvas.height;
    const bctx = mos.base.getContext("2d");
    bctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    for (let k = 0; k < n; k++) {
      const h = hash(k + 0.13);
      const a = 0.10 + 0.16 * h * h;
      bctx.beginPath();
      bctx.arc(px[k], py[k], mos.radius, 0, TAU);
      bctx.fillStyle = `rgba(146,166,214,${a.toFixed(3)})`;
      bctx.fill();
    }

    // lit layer: starts empty; dots are added as the run passes units
    mos.lit = document.createElement("canvas");
    mos.lit.width = canvas.width; mos.lit.height = canvas.height;
    mos.litCtx = mos.lit.getContext("2d");
    mos.litCtx.setTransform(dpr, 0, 0, dpr, 0, 0);
    mos.litCount = 0;
    syncLit();
  }

  function clearLit() {
    if (!mos.litCtx) return;
    mos.litCtx.save();
    mos.litCtx.setTransform(1, 0, 0, 1, 0, 0);
    mos.litCtx.clearRect(0, 0, mos.lit.width, mos.lit.height);
    mos.litCtx.restore();
    mos.litCount = 0;
  }

  function lightMore(count) {
    const c = mos.litCtx;
    const { order, n, px, py, radius } = mos;
    for (let i = 0; i < count && mos.litCount < n; i++) {
      const k = order[mos.litCount++];
      const h1 = hash(k + 1.7), h2 = hash(k + 9.1);
      const col = LIT_COLORS[(h1 * LIT_COLORS.length) | 0];
      const alpha = 0.5 + 0.5 * h2;
      // halo then core
      c.beginPath();
      c.arc(px[k], py[k], radius * 2.5, 0, TAU);
      c.fillStyle = `rgba(${col},${(0.11 * alpha).toFixed(3)})`;
      c.fill();
      c.beginPath();
      c.arc(px[k], py[k], radius * (0.86 + 0.5 * h1), 0, TAU);
      c.fillStyle = `rgba(${col},${(0.9 * alpha).toFixed(3)})`;
      c.fill();
    }
  }

  function syncLit() {
    if (!mos.n || !state.data) return;
    const task = state.data.tasks[state.task];
    const v = valueAt(state.t);
    const target = Math.min(mos.n, Math.floor((v / task.units) * mos.n));
    if (target < mos.litCount) clearLit();
    if (target > mos.litCount) lightMore(target - mos.litCount);
  }

  /* ------------------------------------------------------------------ value over time */
  function valueAt(t) {
    const task = state.data.tasks[state.task];
    const lv = task.levels[state.level];
    const x = clamp(t, 0, 1) * BUDGET_S;
    const T = lv.tn, C = lv.cum;
    if (x <= 0) return 0;
    if (x >= T[T.length - 1]) return C[C.length - 1];
    let i = 0;
    while (i < T.length - 2 && T[i + 1] < x) i++;
    const span = T[i + 1] - T[i];
    const f = span > 0 ? (x - T[i]) / span : 0;
    return lerp(C[i], C[i + 1], clamp(f, 0, 1));
  }

  /* ------------------------------------------------------------------ stars */
  const STARS = (() => {
    const rnd = mulberry32(4242);
    const a = [];
    for (let i = 0; i < 110; i++) {
      a.push({ x: rnd(), y: rnd(), r: 0.4 + rnd() * 1.0, p: rnd() * TAU, s: 0.3 + rnd() * 0.8, a: 0.12 + rnd() * 0.3 });
    }
    return a;
  })();

  function drawStars(now) {
    for (const s of STARS) {
      const tw = 0.65 + 0.35 * Math.sin(now * 0.0009 * s.s + s.p);
      ctx.beginPath();
      ctx.arc(s.x * cw, s.y * ch, s.r, 0, TAU);
      ctx.fillStyle = `rgba(190,214,255,${(s.a * tw).toFixed(3)})`;
      ctx.fill();
    }
  }

  /* ------------------------------------------------------------------ reactor: the model service + N streams */
  function agentPos(i, N, rot, cx, cy, R) {
    if (N <= 64) {
      const a = (i / N) * TAU - Math.PI / 2 + rot;
      return [cx + Math.cos(a) * R, cy + Math.sin(a) * R];
    }
    const a = i * 2.399963229728653 + rot;          // golden angle
    const rr = Math.sqrt((i + 0.5) / N);
    const rad = R * (0.34 + 0.66 * rr);
    return [cx + Math.cos(a) * rad, cy + Math.sin(a) * rad];
  }

  function drawReactor(now, time) {
    const cx = cw / 2, cy = ch / 2;
    const R = Math.min(cw, ch) * 0.355;
    const N = parseInt(state.level, 10);
    const rot = time * 0.000016;

    // soft dark halo so the reactor reads over the starfield
    const halo = ctx.createRadialGradient(cx, cy, 0, cx, cy, R * 1.45);
    halo.addColorStop(0, "rgba(4,6,11,0.70)");
    halo.addColorStop(0.55, "rgba(4,6,11,0.28)");
    halo.addColorStop(1, "rgba(4,6,11,0)");
    ctx.fillStyle = halo;
    ctx.fillRect(cx - R * 1.45, cy - R * 1.45, R * 2.9, R * 2.9);

    // breathing shell
    const breath = (time * 0.00019) % 1;
    ctx.beginPath();
    ctx.arc(cx, cy, R * (0.97 + 0.15 * breath), 0, TAU);
    ctx.strokeStyle = `rgba(93,242,194,${(0.12 * (1 - breath)).toFixed(3)})`;
    ctx.lineWidth = 1;
    ctx.stroke();

    // the seven replicas (3 P800 + 4 Huawei) as small satellites around the core
    for (let i = 0; i < 7; i++) {
      const a = (i / 7) * TAU + rot * 2.2 + 0.3;
      const r = R * 0.235;
      const x = cx + Math.cos(a) * r, y = cy + Math.sin(a) * r;
      const big = i < 3;
      ctx.beginPath();
      ctx.arc(x, y, big ? 2.6 : 1.9, 0, TAU);
      ctx.fillStyle = big ? "rgba(255,196,107,.85)" : "rgba(154,169,199,.7)";
      ctx.fill();
    }

    ctx.save();
    ctx.globalCompositeOperation = "lighter";

    // filaments: one per agent
    const lineAlpha = N <= 8 ? 0.20 : N <= 64 ? 0.14 : N <= 256 ? 0.075 : 0.045;
    const lineW = N <= 8 ? 1.3 : 0.7;
    for (let i = 0; i < N; i++) {
      const [x, y] = agentPos(i, N, rot, cx, cy, R);
      const col = PAL[(i * 7 + 3) % PAL.length];
      ctx.beginPath();
      ctx.moveTo(cx, cy);
      ctx.lineTo(x, y);
      ctx.strokeStyle = `rgba(${col},${(lineAlpha * (0.7 + 0.3 * hash(i + 3.3))).toFixed(3)})`;
      ctx.lineWidth = lineW;
      ctx.stroke();
    }

    // agents: points on the ring (≤64) or a sunflower swarm (≥256)
    const dotR = N <= 8 ? 4.0 : N <= 64 ? 2.3 : N <= 256 ? 1.55 : 1.1;
    for (let i = 0; i < N; i++) {
      const [x, y] = agentPos(i, N, rot, cx, cy, R);
      const col = PAL[(i * 5 + 1) % PAL.length];
      if (N <= 64) {
        ctx.beginPath();
        ctx.arc(x, y, dotR * 3.6, 0, TAU);
        ctx.fillStyle = `rgba(${col},0.07)`;
        ctx.fill();
      }
      ctx.beginPath();
      ctx.arc(x, y, dotR, 0, TAU);
      ctx.fillStyle = `rgba(${col},0.92)`;
      ctx.fill();
    }

    // pulses: request/response beads running from each agent into the core
    const pulseCount = N <= 128 ? N : 128;
    const speed = 0.00052;
    for (let k = 0; k < pulseCount; k++) {
      const i = N <= 128 ? k : Math.floor((k * N) / pulseCount);
      const [x, y] = agentPos(i, N, rot, cx, cy, R);
      const ph = (time * speed + i * 0.6180339887) % 1;
      const p = ph;
      const hx = lerp(x, cx, p), hy = lerp(y, cy, p);
      const tp = Math.max(0, p - 0.10);
      const tx = lerp(x, cx, tp), ty = lerp(y, cy, tp);
      const col = PAL[(i * 3 + 2) % PAL.length];
      const fade = (1 - p * 0.55) * (p < 0.06 ? p / 0.06 : 1);
      ctx.beginPath();
      ctx.moveTo(tx, ty);
      ctx.lineTo(hx, hy);
      ctx.strokeStyle = `rgba(${col},${(0.5 * fade).toFixed(3)})`;
      ctx.lineWidth = 1.3;
      ctx.stroke();
      ctx.beginPath();
      ctx.arc(hx, hy, 2.0, 0, TAU);
      ctx.fillStyle = `rgba(${col},${(0.95 * fade).toFixed(3)})`;
      ctx.fill();
      ctx.beginPath();
      ctx.arc(hx, hy, 5.0, 0, TAU);
      ctx.fillStyle = `rgba(${col},${(0.15 * fade).toFixed(3)})`;
      ctx.fill();
    }

    // core: the pooled model service
    const coreR = R * (0.24 + 0.012 * Math.sin(time * 0.0022));
    const g = ctx.createRadialGradient(cx, cy, 0, cx, cy, coreR * 2.4);
    g.addColorStop(0, "rgba(240,255,250,0.95)");
    g.addColorStop(0.08, "rgba(93,242,194,0.9)");
    g.addColorStop(0.30, "rgba(93,242,194,0.30)");
    g.addColorStop(0.66, "rgba(111,141,255,0.10)");
    g.addColorStop(1, "rgba(111,141,255,0)");
    ctx.beginPath();
    ctx.arc(cx, cy, coreR * 2.4, 0, TAU);
    ctx.fillStyle = g;
    ctx.fill();

    ctx.restore();
  }

  /* ------------------------------------------------------------------ render loop */
  function render(now) {
    ctx.setTransform(1, 0, 0, 1, 0, 0);
    ctx.clearRect(0, 0, canvas.width, canvas.height);
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);

    if (mos.base) ctx.drawImage(mos.base, 0, 0, cw, ch);
    if (mos.lit) ctx.drawImage(mos.lit, 0, 0, cw, ch);
    drawStars(now);
    drawReactor(now, now);
  }

  function frame(now) {
    if (state.running) {
      if (state.startedAt == null) state.startedAt = now;
      const el = now - state.startedAt;
      state.t = clamp(el / RUN_MS, 0, 1);
      syncLit();
      if (state.t >= 1) {
        state.running = false;
        onFinished();
      }
    }
    updateHud();
    render(now);
    state.raf = requestAnimationFrame(frame);
  }

  /* ------------------------------------------------------------------ HUD + ladder */
  function updateHud() {
    const task = state.data.tasks[state.task];
    const v = valueAt(state.t);
    const passed = Math.round(v);
    $("#hPassed").textContent = fmtInt(passed);
    $("#hPct").textContent = ((100 * v) / task.units).toFixed(1) + "%";
    $("#hTime").textContent = fmtClock(state.t * BUDGET_S);
    const base = task.levels["1"].passed;
    const ratio = base > 0 ? v / base : 0;
    $("#hRatio").textContent = v <= 0 ? "—" : (ratio >= 10 ? Math.round(ratio) + "×" : ratio.toFixed(1) + "×");
    const sel = ladderEl.querySelector(".lvl.on .bar");
    if (sel) sel.style.width = clamp((100 * v) / task.units, 0, 100).toFixed(2) + "%";
  }

  function buildLadder() {
    const task = state.data.tasks[state.task];
    ladderEl.innerHTML = "";
    LEVELS.forEach((lv) => {
      const d = task.levels[lv];
      const b = document.createElement("button");
      b.type = "button";
      b.className = "lvl" + (lv === state.level ? " on" : "") + (lv === "1024" ? " max" : "");
      b.dataset.level = lv;
      const sub = `${fmtInt(d.passed)} / ${fmtInt(task.units)}` + (lv === "1" ? "" : ` · ${Math.round(d.ratio)}×`);
      b.innerHTML =
        `<span class="n"><b>${fmtLevel(lv)}</b> 个 agent</span>` +
        `<span class="p">${d.pct.toFixed(1)}%</span>` +
        `<span class="s">${sub}</span><i class="bar"></i>`;
      b.addEventListener("click", () => selectLevel(lv, true));
      ladderEl.appendChild(b);
    });
  }

  /* ------------------------------------------------------------------ run control */
  function resetRun() {
    state.t = 0;
    state.running = false;
    clearLit();
    stampEl.classList.remove("on");
    $("#runLabel").textContent = "运行";
    $("#runIco").textContent = "▶";
    updateHud();
  }

  function startRun() {
    state.t = 0;
    clearLit();
    stampEl.classList.remove("on");
    state.startedAt = null;
    state.running = true;
    $("#runLabel").textContent = "运行中";
    $("#runIco").textContent = "◉";
    updateHud();
  }

  function onFinished() {
    const task = state.data.tasks[state.task];
    const lv = task.levels[state.level];
    const pct = ((100 * lv.passed) / task.units).toFixed(1);
    $("#stampMain").textContent = `${pct}%  ·  ${fmtInt(lv.passed)} / ${fmtInt(task.units)}`;
    $("#stampSub").textContent =
      `${Math.round(lv.ratio)}× 单 agent · 15 分钟 · ${fmtLevel(state.level)} 个 agent`;
    stampEl.classList.add("on");
    $("#runLabel").textContent = "重播";
    $("#runIco").textContent = "↻";
  }

  function selectLevel(lv, run) {
    state.level = lv;
    $$(".lvl").forEach((el) => el.classList.toggle("on", el.dataset.level === lv));
    $("#hAgents").textContent = fmtLevel(lv);
    resetRun();
    if (run) startRun();
  }

  function selectTask(key, run) {
    if (!state.data.tasks[key]) return;
    state.task = key;
    $$("#taskSeg button").forEach((b) => b.classList.toggle("on", b.dataset.task === key));
    const task = state.data.tasks[key];
    $("#hTask").textContent = task.name;
    $("#hModel").textContent = "30B · 7 个副本 · 每个 agent 一条模型流 · 池化模式";
    buildMosaic();
    buildLadder();
    $("#hAgents").textContent = fmtLevel(state.level);
    resetRun();
    if (run) startRun();
  }

  /* ------------------------------------------------------------------ resize */
  function resize() {
    const r = wrap.getBoundingClientRect();
    const w = Math.round(r.width), h = Math.round(r.height);
    if (!w || !h) return;
    if (w === cw && h === ch) return;
    cw = w; ch = h;
    dpr = Math.min(window.devicePixelRatio || 1, 2);
    canvas.width = Math.round(cw * dpr);
    canvas.height = Math.round(ch * dpr);
    if (state.data) buildMosaic();
  }

  /* ------------------------------------------------------------------ boot */
  async function boot() {
    const res = await fetch("data/scaling-demo.json", { cache: "no-store" });
    const data = await res.json();
    // normalise the time axis of every level to the 900 s budget
    Object.keys(data.tasks).forEach((tk) => {
      const t = data.tasks[tk];
      LEVELS.forEach((lv) => {
        const d = t.levels[lv];
        const T = d.times, last = T[T.length - 1] || BUDGET_S;
        d.tn = T.map((x) => (x / last) * BUDGET_S);
      });
    });
    state.data = data;

    const q = new URLSearchParams(location.search);
    if (q.get("task") && data.tasks[q.get("task")]) state.task = q.get("task");
    if (q.get("level") && LEVELS.includes(q.get("level"))) state.level = q.get("level");
    if (q.get("auto") === "0") state.auto = false;

    $$("#taskSeg button").forEach((b) => {
      b.classList.toggle("on", b.dataset.task === state.task);
      b.addEventListener("click", () => selectTask(b.dataset.task, true));
    });
    $("#btnRun").addEventListener("click", () => startRun());

    resize();
    const task = data.tasks[state.task];
    $("#hTask").textContent = task.name;
    $("#hAgents").textContent = fmtLevel(state.level);
    buildLadder();
    resetRun();

    if ("ResizeObserver" in window) new ResizeObserver(() => resize()).observe(wrap);
    else window.addEventListener("resize", resize);

    const tParam = q.get("t");
    if (tParam !== null && tParam !== "" && !isNaN(parseFloat(tParam))) {
      state.auto = false;
      state.t = clamp(parseFloat(tParam), 0, 1);
      syncLit();
      if (state.t >= 1) onFinished();
    }
    state.raf = requestAnimationFrame(frame);
    if (state.auto) setTimeout(() => startRun(), 450);
  }

  boot().catch((err) => {
    console.error(err);
    $("#stampMain").textContent = "加载失败";
    $("#stampSub").textContent = String(err && err.message ? err.message : err);
    stampEl.classList.add("on");
  });
})();
