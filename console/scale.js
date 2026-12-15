/* Pulsing · Scaling demo — flat dot lattice (light, minimal)
   - every dot on the plane is a unit of the task; dots turn orange as units pass the task's test (sweep left → right)
   - the rail under the lattice is the team: one tick per agent (one model stream each)
   - the numbers come from data/scaling-demo.json: six measured levels for each of the two tasks */
(() => {
  "use strict";

  const $ = (s, r = document) => r.querySelector(s);
  const $$ = (s, r = document) => Array.from(r.querySelectorAll(s));
  const clamp = (v, a, b) => Math.max(a, Math.min(b, v));
  const lerp = (a, b, t) => a + (b - a) * t;
  const TAU = Math.PI * 2;

  const LEVELS = ["1", "8", "64", "256", "512", "1024"];
  const RUN_MS = 18000;        // 15 minutes of wall-clock, compressed
  const BUDGET_S = 900;
  const ACCENT = "#db3504";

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

  const stageEl = $("#stageWrap");
  const canvas = $("#stageCanvas");
  const ctx = canvas.getContext("2d");
  const ladderEl = $("#ladder");

  let cw = 0, ch = 0, dpr = 1;

  /* ------------------------------------------------------------------ the dot lattice */
  const mos = { n: 0, base: null, lit: null, litCtx: null, litCount: 0, order: null, px: null, py: null, r: 1.2 };

  function buildMosaic() {
    if (!cw || !ch || !state.data) return;
    const spacing = cw < 700 ? 8 : cw < 1100 ? 9 : 10;
    const pad = spacing;
    // the field sits between two quiet bands that carry the HUD (no dots under the text)
    const topBand = 66, botBand = 58;
    const fieldH = Math.max(40, ch - topBand - botBand);
    const cols = Math.max(6, Math.floor((cw - 2 * pad) / spacing) + 1);
    const rows = Math.max(3, Math.floor((fieldH - 2 * pad) / spacing) + 1);
    const ox = (cw - (cols - 1) * spacing) / 2;
    const oy = topBand + (fieldH - (rows - 1) * spacing) / 2;
    const n = cols * rows;

    const px = new Float32Array(n), py = new Float32Array(n);
    const score = new Float32Array(n);
    const order = new Uint32Array(n);
    for (let j = 0; j < rows; j++) {
      for (let i = 0; i < cols; i++) {
        const k = j * cols + i;
        px[k] = ox + i * spacing;
        py[k] = oy + j * spacing;
        // sweep: left → right, with a slight diagonal lean and a ragged edge
        score[k] = i + (j / Math.max(1, rows - 1)) * 1.5 + (hash(k + 0.37) - 0.5) * 3.4;
        order[k] = k;
      }
    }
    order.sort((a, b) => score[a] - score[b]);

    mos.n = n; mos.px = px; mos.py = py; mos.order = order;
    mos.r = Math.max(1.15, spacing * 0.135);

    // base: every dot, quiet grey
    mos.base = document.createElement("canvas");
    mos.base.width = canvas.width; mos.base.height = canvas.height;
    const b = mos.base.getContext("2d");
    b.setTransform(dpr, 0, 0, dpr, 0, 0);
    b.fillStyle = "rgba(27,25,22,0.20)";
    for (let k = 0; k < n; k++) {
      b.beginPath();
      b.arc(px[k], py[k], mos.r, 0, TAU);
      b.fill();
    }

    // lit: starts empty, dots are added as the run passes units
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
    const { order, n, px, py, r } = mos;
    c.fillStyle = ACCENT;
    for (let i = 0; i < count && mos.litCount < n; i++) {
      const k = order[mos.litCount++];
      const rr = r * (1.02 + 0.22 * hash(k + 1.3));
      c.beginPath();
      c.arc(px[k], py[k], rr, 0, TAU);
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

  /* ------------------------------------------------------------------ streams rail (one tick / dot per agent) */
  function drawRail() {
    const N = parseInt(state.level, 10);
    const wRail = Math.min(460, cw * 0.34);
    const x0 = (cw - wRail) / 2;
    const y = ch - 24;
    if (N <= 64) {
      const step = N > 1 ? wRail / (N - 1) : 0;
      ctx.fillStyle = ACCENT;
      for (let i = 0; i < N; i++) {
        const x = N > 1 ? x0 + i * step : cw / 2;
        ctx.beginPath();
        ctx.arc(x, y, N > 8 ? 1.5 : 2.3, 0, TAU);
        ctx.fill();
      }
    } else {
      ctx.fillStyle = "rgba(27,25,22,0.45)";
      const step = wRail / N;
      const tw = Math.max(0.5, Math.min(1.1, step * 0.62));
      for (let i = 0; i < N; i++) {
        ctx.fillRect(x0 + i * step, y - 4, tw, 8);
      }
    }
  }

  /* ------------------------------------------------------------------ render loop */
  function render() {
    ctx.setTransform(1, 0, 0, 1, 0, 0);
    ctx.clearRect(0, 0, canvas.width, canvas.height);
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    if (mos.base) ctx.drawImage(mos.base, 0, 0, cw, ch);
    if (mos.lit) ctx.drawImage(mos.lit, 0, 0, cw, ch);
    drawRail();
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
    render();
    state.raf = requestAnimationFrame(frame);
  }

  /* ------------------------------------------------------------------ HUD + ladder */
  function updateHud() {
    const task = state.data.tasks[state.task];
    const v = valueAt(state.t);
    const passed = Math.round(v);
    $("#hPassed").textContent = fmtInt(passed);
    $("#hUnits").textContent = "/ " + fmtInt(task.units);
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
      b.className = "lvl" + (lv === state.level ? " on" : "");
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

  function setLevelLabels(lv) {
    $("#hAgents").textContent = fmtLevel(lv);
    $("#hStreams").textContent = fmtLevel(lv);
  }

  /* ------------------------------------------------------------------ run control */
  function resetRun() {
    state.t = 0;
    state.running = false;
    clearLit();
    stageEl.classList.remove("done");
    $("#runLabel").textContent = "运行";
    $("#runIco").textContent = "▶";
    updateHud();
  }

  function startRun() {
    state.t = 0;
    clearLit();
    stageEl.classList.remove("done");
    state.startedAt = null;
    state.running = true;
    $("#runLabel").textContent = "运行中";
    $("#runIco").textContent = "◉";
    updateHud();
  }

  function onFinished() {
    stageEl.classList.add("done");
    $("#runLabel").textContent = "重播";
    $("#runIco").textContent = "↻";
  }

  function selectLevel(lv, run) {
    state.level = lv;
    $$(".lvl").forEach((el) => el.classList.toggle("on", el.dataset.level === lv));
    setLevelLabels(lv);
    resetRun();
    if (run) startRun();
  }

  function selectTask(key, run) {
    if (!state.data.tasks[key]) return;
    state.task = key;
    $$("#taskSeg button").forEach((b) => b.classList.toggle("on", b.dataset.task === key));
    $("#hTask").textContent = state.data.tasks[key].name;
    buildMosaic();
    buildLadder();
    setLevelLabels(state.level);
    resetRun();
    if (run) startRun();
  }

  /* ------------------------------------------------------------------ resize */
  function resize() {
    const r = stageEl.getBoundingClientRect();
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
    $("#hTask").textContent = data.tasks[state.task].name;
    setLevelLabels(state.level);
    buildLadder();
    resetRun();

    if ("ResizeObserver" in window) new ResizeObserver(() => resize()).observe(stageEl);
    else window.addEventListener("resize", resize);

    const tParam = q.get("t");
    if (tParam !== null && tParam !== "" && !isNaN(parseFloat(tParam))) {
      state.auto = false;
      state.t = clamp(parseFloat(tParam), 0, 1);
      syncLit();
      updateHud();
      if (state.t >= 1) onFinished();
    }
    state.raf = requestAnimationFrame(frame);
    if (state.auto) setTimeout(() => startRun(), 450);
  }

  boot().catch((err) => {
    console.error(err);
    $("#hPct").textContent = "加载失败";
    $("#hPct").style.fontSize = "20px";
  });
})();
