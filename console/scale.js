/* Pulsing · Scaling demo — a 2D field of dots seen in 3D perspective.
   - every dot = a unit of the task, scattered on a ground plane in perspective (近大远小)
   - dots breathe and twinkle; as units pass the task's test they turn sapphire (#5b4bff) with a quick flash
   - the rail under the field is the team: one tick per agent (one model stream each)
   Numbers: data/scaling-demo.json — six measured levels for each of the two tasks. */
(() => {
  "use strict";

  const $ = (s, r = document) => r.querySelector(s);
  const $$ = (s, r = document) => Array.from(r.querySelectorAll(s));
  const clamp = (v, a, b) => Math.max(a, Math.min(b, v));
  const lerp = (a, b, t) => a + (b - a) * t;
  const TAU = Math.PI * 2;

  const LEVELS = ["1", "8", "64", "256", "512", "1024"];
  const RUN_MS = 18000;
  const BUDGET_S = 900;
  const SAPPHIRE = "91,75,255";   // #5b4bff — Pulsing's blue
  const INK = "21,19,15";          // #15130f

  /* example units for the solver card: spec → code → test (specs taken from the task's specs.json) */
  const SOLVER = {
    easy: [
      { id: "m041872", spec: "f1(x): Return x plus 1.", code: "def f1(x):\n    return x + 1" },
      { id: "m041876", spec: "f4(x): Return x squared.", code: "def f4(x):\n    return x * x" },
      { id: "m041881", spec: "f6(x): Return -1 for a negative x, 0 for 0, 1 for a positive x.", code: "def f6(x):\n    return (x > 0) - (x < 0)" },
      { id: "m041902", spec: "f2(x): Return x times 2.", code: "def f2(x):\n    return x * 2" },
    ],
    hard: [
      { id: "h00002", spec: "Return the Caesar-shifted string by 3 positions (letters only, case kept, other characters unchanged).",
        code: "def f(x):\n    out = []\n    for ch in x:\n        if ch.isalpha():\n            b = 65 if ch.isupper() else 97\n            out.append(chr((ord(ch) - b + 3) % 26 + b))\n        else:\n            out.append(ch)\n    return \"\".join(out)" },
      { id: "h00021", spec: "Return x rounded to 1 decimal place with ties to even (banker's rounding): 1.25 -> 1.2, 1.35 -> 1.4.",
        code: "def f(x):\n    return round(x, 1)", retry: true },
      { id: "h00028", spec: "Given (list, k), return the maximum of every window of size k, left to right.",
        code: "def f(x):\n    a, k = x\n    return [max(a[i:i + k]) for i in range(len(a) - k + 1)]" },
    ],
  };
  const SOLVER_TASK = { easy: "简单版 · 10 个一行函数", hard: "多步推理版 · 多步模板" };

  const fmtInt = (n) => Math.round(n).toLocaleString("en-US");
  const fmtClock = (s) => {
    const v = Math.max(0, Math.min(BUDGET_S, s));
    const m = Math.floor(v / 60);
    const ss = Math.floor(v % 60);
    return `${String(m).padStart(2, "0")}:${String(ss).padStart(2, "0")}`;
  };
  const fmtLevel = (lv) => (lv === "1024" ? "1,024" : lv);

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
    auto: false,
  };

  const stageEl = $("#stageWrap");
  const canvas = $("#stageCanvas");
  const ctx = canvas.getContext("2d");
  const ladderEl = $("#ladder");

  let cw = 0, ch = 0, dpr = 1;

  /* ------------------------------------------------------------------ the perspective field of dots */
  const dots = { n: 0, x: null, y: null, r: null, ph: null, sp: null, order: null, rank: null, litAt: null, litCount: 0 };

  function buildDots() {
    if (!cw || !ch || !state.data) return;
    const vy = Math.round(ch * 0.20);             // the horizon line
    const floorBottom = ch - 56;
    const floorH = Math.max(60, floorBottom - vy);
    const vx = cw / 2;
    const W = cw * 1.02;                           // width of the plane at the near edge

    const R = Math.max(16, Math.min(36, Math.round(floorH / 12.5)));   // rows, far → near
    const C = Math.max(18, Math.round(W / 30) + 1);
    const n = R * C;

    const X = new Float32Array(n), Y = new Float32Array(n), RR = new Float32Array(n);
    const PH = new Float32Array(n), SP = new Float32Array(n);
    const rowY = [];
    for (let j = 0; j < R; j++) {
      const t = (j + 0.5) / R;                     // 0 = horizon … 1 = near edge
      rowY.push(vy + floorH * Math.pow(t, 1.55));
    }
    let k = 0;
    for (let j = 0; j < R; j++) {
      const t = (j + 0.5) / R;
      const yy = rowY[j];
      const dy = j > 0 ? yy - rowY[j - 1] : (R > 1 ? rowY[1] - rowY[0] : 12);
      const spread = W * (0.78 + 0.22 * t);        // rows are wider near the viewer
      const sp = spread / (C - 1);
      for (let i = 0; i < C; i++) {
        // jitter so the dots read as scattered (not a stamped grid)
        X[k] = vx + (i - (C - 1) / 2) * sp + (hash(k * 1.31 + 0.7) - 0.5) * sp * 0.6;
        Y[k] = yy + (hash(k * 0.73 + 2.1) - 0.5) * dy * 0.75;
        RR[k] = 0.50 + 1.45 * Math.pow(t, 1.4);
        PH[k] = hash(k * 0.91 + 3.7) * TAU;
        SP[k] = 0.00055 + 0.00095 * hash(k * 1.17 + 5.3);
        k++;
      }
    }
    dots.n = n; dots.x = X; dots.y = Y; dots.r = RR; dots.ph = PH; dots.sp = SP;

    // ignition order: scattered all over the plane, not a sweep
    const order = new Uint32Array(n);
    for (let i = 0; i < n; i++) order[i] = i;
    order.sort((a, b) => hash(a * 1.7 + 0.31) - hash(b * 1.7 + 0.31));
    const rank = new Uint32Array(n);
    for (let i = 0; i < n; i++) rank[order[i]] = i;
    dots.order = order; dots.rank = rank;
    dots.litAt = new Float64Array(n).fill(-1e9);
    dots.litCount = 0;
    setLitInstant();
  }

  function resetLit() {
    if (!dots.litAt) return;
    dots.litAt.fill(-1e9);
    dots.litCount = 0;
  }

  function setLitInstant() {
    if (!dots.n) return;
    const task = state.data.tasks[state.task];
    const v = valueAt(state.t);
    dots.litCount = Math.min(dots.n, Math.floor((v / task.units) * dots.n));
  }

  function syncLit(now) {
    const task = state.data.tasks[state.task];
    const v = valueAt(state.t);
    const target = Math.min(dots.n, Math.floor((v / task.units) * dots.n));
    if (target > dots.litCount) {
      for (let i = dots.litCount; i < target; i++) dots.litAt[dots.order[i]] = now;
    } else if (target < dots.litCount) {
      for (let i = target; i < dots.litCount; i++) dots.litAt[dots.order[i]] = -1e9;
    }
    dots.litCount = target;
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

  /* ------------------------------------------------------------------ streams rail */
  function drawRail() {
    const N = parseInt(state.level, 10);
    const wRail = Math.min(460, cw * 0.34);
    const x0 = (cw - wRail) / 2;
    const y = ch - 24;
    if (N <= 64) {
      const step = N > 1 ? wRail / (N - 1) : 0;
      ctx.fillStyle = `rgb(${SAPPHIRE})`;
      for (let i = 0; i < N; i++) {
        const x = N > 1 ? x0 + i * step : cw / 2;
        ctx.beginPath();
        ctx.arc(x, y, N > 8 ? 1.5 : 2.3, 0, TAU);
        ctx.fill();
      }
    } else {
      ctx.fillStyle = `rgba(${INK},0.45)`;
      const step = wRail / N;
      const tw = Math.max(0.5, Math.min(1.1, step * 0.62));
      for (let i = 0; i < N; i++) {
        ctx.fillRect(x0 + i * step, y - 4, tw, 8);
      }
    }
  }

  /* ------------------------------------------------------------------ render */
  function render(now) {
    ctx.setTransform(1, 0, 0, 1, 0, 0);
    ctx.clearRect(0, 0, canvas.width, canvas.height);
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);

    if (dots.n) {
      const litN = dots.litCount;
      const breathe = 0.9 + 0.1 * Math.sin(now * 0.0013);     // a slow global pulse
      for (let k = 0; k < dots.n; k++) {
        const x = dots.x[k], y = dots.y[k], r = dots.r[k];
        const tw = Math.sin(now * dots.sp[k] + dots.ph[k]);    // twinkle −1..1
        if (dots.rank[k] < litN) {
          const fl = Math.max(0, 1 - (now - dots.litAt[k]) / 650);   // ignition flash
          const a = clamp((0.70 + 0.27 * tw) * breathe + 0.33 * fl, 0.2, 1);
          const rr = r * (1 + 0.16 * tw + 0.5 * fl);
          if (fl > 0.02) {
            ctx.beginPath();
            ctx.arc(x, y, rr * 2.4, 0, TAU);
            ctx.fillStyle = `rgba(${SAPPHIRE},${(0.22 * fl).toFixed(3)})`;
            ctx.fill();
          }
          ctx.beginPath();
          ctx.arc(x, y, rr, 0, TAU);
          ctx.fillStyle = `rgba(${SAPPHIRE},${a.toFixed(3)})`;
          ctx.fill();
        } else {
          const a = 0.22 + 0.08 * tw;
          ctx.beginPath();
          ctx.arc(x, y, r, 0, TAU);
          ctx.fillStyle = `rgba(${INK},${a.toFixed(3)})`;
          ctx.fill();
        }
      }
    }
    drawRail();
  }

  /* ------------------------------------------------------------------ the unit-solver card */
  const solver = { idx: 0, t0: 0 };
  const sEls = {
    id: $("#sId"), task: $("#sTask2"), phase: $("#sPhase"), spec: $("#sSpec"),
    code: $("#sCode"), cmd: $("#sCmdid"), out: $("#sOut"), chips: $$("#sSteps span"),
  };
  let sKey = "";

  function updateSolver(now) {
    if (!sEls.id) return;
    const items = SOLVER[state.task] || [];
    if (!items.length) return;
    if (!solver.t0) solver.t0 = now;
    let it = items[solver.idx % items.length];
    const dur = it.retry ? 4600 : 3600;
    let el = now - solver.t0;
    if (el > dur) {
      solver.t0 = now;
      solver.idx = (solver.idx + 1) % items.length;
      it = items[solver.idx];
      el = 0;
    }

    let phase = "① 调模型", chip = 0, out = "";
    if (!it.retry) {
      if (el < 600) { phase = "① 调模型"; chip = 0; out = ""; }
      else if (el < 1650) { phase = "② 写文件"; chip = 1; out = ""; }
      else if (el < 2500) { phase = "③ 跑测试"; chip = 2; out = ""; }
      else if (el < 2750) { phase = "③ 跑测试"; chip = 2; out = "pass"; }
      else { phase = "④ 通过"; chip = 3; out = "pass"; }
    } else {
      if (el < 600) { phase = "① 调模型"; chip = 0; out = ""; }
      else if (el < 1650) { phase = "② 写文件"; chip = 1; out = ""; }
      else if (el < 2300) { phase = "③ 跑测试"; chip = 2; out = "fail"; }
      else if (el < 3100) { phase = "带报错重写一次"; chip = 2; out = "fail"; }
      else if (el < 4000) { phase = "③ 跑测试"; chip = 2; out = "pass"; }
      else { phase = "④ 通过"; chip = 3; out = "pass"; }
    }

    const outText = out === "pass" ? `→ ${it.id}: pass` : out === "fail" ? `→ ${it.id}: fail 2` : "";
    const key = [state.task, it.id, phase, chip, out].join("|");
    if (key === sKey) return;
    sKey = key;
    sEls.id.textContent = it.id;
    sEls.task.textContent = SOLVER_TASK[state.task] || "";
    sEls.phase.textContent = phase;
    sEls.spec.textContent = it.spec;
    sEls.code.textContent = it.code;
    sEls.cmd.textContent = it.id;
    sEls.out.textContent = outText;
    sEls.out.className = "out" + (out === "pass" ? " ok" : out === "fail" ? " bad" : "");
    sEls.chips.forEach((c) => {
      const k = Number(c.dataset.k);
      c.classList.toggle("on", k === chip);
      c.classList.toggle("done", k < chip);
    });
  }

  function frame(now) {
    if (state.running) {
      if (state.startedAt == null) state.startedAt = now;
      const el = now - state.startedAt;
      state.t = clamp(el / RUN_MS, 0, 1);
      syncLit(now);
      if (state.t >= 1) {
        state.running = false;
        onFinished();
      }
    }
    updateHud();
    render(now);
    updateSolver(now);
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
      b.addEventListener("click", () => selectLevel(lv, false));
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
    resetLit();
    stageEl.classList.remove("done");
    $("#runLabel").textContent = "运行";
    $("#runIco").textContent = "▶";
    updateHud();
  }

  function startRun() {
    state.t = 0;
    resetLit();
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
    solver.idx = 0; solver.t0 = 0; sKey = "";
    $$("#taskSeg button").forEach((b) => b.classList.toggle("on", b.dataset.task === key));
    $("#hTask").textContent = state.data.tasks[key].name;
    buildDots();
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
    if (state.data) buildDots();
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
    state.auto = q.get("auto") === "1";   // only auto-run when asked (e.g. arriving from configure)

    $$("#taskSeg button").forEach((b) => {
      b.classList.toggle("on", b.dataset.task === state.task);
      b.addEventListener("click", () => selectTask(b.dataset.task, false));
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
      resetLit();
      setLitInstant();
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
