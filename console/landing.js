(() => {
  "use strict";

  document.documentElement.classList.add("js");

  const $ = (sel, root = document) => root.querySelector(sel);
  const $$ = (sel, root = document) => Array.from(root.querySelectorAll(sel));
  const reduceMotion = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
  const API_KEY = "pulsing-doris-api";

  /* ---- navigation ------------------------------------------------------- */

  const nav = $("#lpNav");
  if (nav) {
    const onScroll = () => nav.classList.toggle("is-scrolled", window.scrollY > 10);
    onScroll();
    window.addEventListener("scroll", onScroll, { passive: true });
  }

  /* ---- scroll reveal ---------------------------------------------------- */

  if ("IntersectionObserver" in window && !reduceMotion) {
    const observer = new IntersectionObserver(
      (entries) => {
        entries.forEach((entry) => {
          if (!entry.isIntersecting) return;
          entry.target.classList.add("in");
          observer.unobserve(entry.target);
        });
      },
      { threshold: 0.1, rootMargin: "0px 0px -7% 0px" }
    );
    $$(".lp-reveal").forEach((el) => observer.observe(el));
  } else {
    $$(".lp-reveal").forEach((el) => el.classList.add("in"));
  }

  /* ---- sticky product story -------------------------------------------- */

  function setupStory() {
    const story = $(".lp-story");
    if (!story) return;
    const steps = $$(".lp-story-step", story);
    const cards = $$(".lp-story-card", story);
    const dots = $$(".lp-story-dots b", story);
    const count = $(".lp-story-count b", story);
    const bar = $(".lp-story-bar i", story);
    if (!steps.length || !cards.length) return;

    let current = -1;

    function update() {
      const rect = story.getBoundingClientRect();
      const travel = Math.max(1, story.offsetHeight - window.innerHeight);
      const progress = Math.min(1, Math.max(0, -rect.top / travel));
      const index = Math.min(steps.length - 1, Math.floor(progress * steps.length));

      if (bar) bar.style.width = `${Math.round(progress * 100)}%`;
      if (index === current) return;
      current = index;
      steps.forEach((step, i) => step.classList.toggle("is-active", i === index));
      cards.forEach((card, i) => card.classList.toggle("is-active", i === index));
      dots.forEach((dot, i) => dot.classList.toggle("is-active", i === index));
      if (count) count.textContent = String(index + 1).padStart(2, "0");
    }

    window.addEventListener("scroll", update, { passive: true });
    window.addEventListener("resize", update);
    update();
  }

  setupStory();

  /* ---- hero perspective field ------------------------------------------ */

  function setupField() {
    const canvas = $("#lpField");
    if (!canvas) return null;
    const ctx = canvas.getContext("2d");
    if (!ctx) return null;
    let width = 0;
    let height = 0;
    let dpr = 1;

    function resize() {
      const rect = canvas.getBoundingClientRect();
      dpr = Math.min(window.devicePixelRatio || 1, 2);
      width = Math.max(1, rect.width);
      height = Math.max(1, rect.height);
      canvas.width = Math.round(width * dpr);
      canvas.height = Math.round(height * dpr);
      ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    }

    function draw(time) {
      ctx.clearRect(0, 0, width, height);
      const horizon = height * 0.07;
      const cx = width / 2;
      const rows = Math.max(16, Math.min(30, Math.round(height / 24)));
      const cols = 52;

      for (let r = 0; r < rows; r++) {
        const t = r / (rows - 1);
        const y = horizon + Math.pow(t, 1.72) * (height - horizon);
        const spread = 0.56 + Math.pow(t, 1.28) * 2.35;
        const depth = 0.035 + Math.pow(t, 1.15) * 0.16;

        for (let c = 0; c < cols; c++) {
          const xn = c / (cols - 1) * 2 - 1;
          const drift = Math.sin(time * 0.00012 + t * 2.1) * (3 + t * 10);
          const x = cx + xn * width * 0.52 * spread + drift;
          if (x < -20 || x > width + 20) continue;

          const wave =
            Math.sin(xn * 3.4 + t * 8.4 - time * 0.00145) * 0.65 +
            Math.sin(t * 15.0 + time * 0.00092 + xn * 2.1) * 0.35;
          const lift = wave * (1.6 + t * 11);
          const core = Math.exp(
            -Math.pow(xn / 0.2, 2) - Math.pow((t - 0.62) / 0.24, 2)
          );
          const sparkle = Math.pow(Math.max(0, wave), 7);
          const twinkle = 0.72 + 0.28 * Math.sin(time * 0.0017 + r * 0.9 + c * 0.55);
          const alpha = depth * (0.45 + core * 1.9 + sparkle * 0.5) * twinkle;
          const radius = 0.62 + t * 1.05 + core * 1.35;

          const colour = core > 0.45 ? "255,107,74" : "91,75,255";
          ctx.beginPath();
          ctx.arc(x, y + lift, radius, 0, Math.PI * 2);
          ctx.fillStyle = `rgba(${colour},${Math.min(0.55, alpha)})`;
          ctx.fill();
        }
      }

      // Letters drifting through the field.
      if (!reduceMotion) {
        const pulseCount = 7;
        for (let i = 0; i < pulseCount; i++) {
          const phase = (time * (0.000034 + i * 0.000004) + i / pulseCount) % 1;
          const edge = Math.sin(Math.PI * phase);
          if (edge < 0.03) continue;
          const point = (at) => {
            const x = width * (0.06 + at * 0.88);
            const y = height * (0.42 + at * 0.3) + Math.sin(at * 7.4 + i * 1.9) * height * 0.055;
            return { x, y };
          };
          const at = point(phase);
          const tail = point(Math.max(0, phase - 0.045));
          const colour = i % 3 === 0 ? "255,107,74" : i % 3 === 1 ? "91,75,255" : "22,184,148";
          const alpha = edge * 0.7;

          ctx.beginPath();
          ctx.moveTo(tail.x, tail.y);
          ctx.lineTo(at.x, at.y);
          ctx.strokeStyle = `rgba(${colour},${alpha * 0.35})`;
          ctx.lineWidth = 1;
          ctx.stroke();

          ctx.beginPath();
          ctx.arc(at.x, at.y, 1.9, 0, Math.PI * 2);
          ctx.fillStyle = `rgba(${colour},${alpha})`;
          ctx.shadowColor = `rgba(${colour},.85)`;
          ctx.shadowBlur = 9;
          ctx.fill();
          ctx.shadowBlur = 0;
        }
      }

      // A thin horizon of light, like a stage edge.
      const grad = ctx.createLinearGradient(0, 0, width, 0);
      grad.addColorStop(0, "rgba(91,75,255,0)");
      grad.addColorStop(0.5, "rgba(91,75,255,.12)");
      grad.addColorStop(1, "rgba(91,75,255,0)");
      ctx.fillStyle = grad;
      ctx.fillRect(0, horizon - 0.5, width, 1);
    }

    resize();
    if ("ResizeObserver" in window) new ResizeObserver(() => { resize(); draw(0); }).observe(canvas);
    else window.addEventListener("resize", () => { resize(); draw(0); });

    if (reduceMotion) {
      draw(0);
      return null;
    }
    const started = performance.now();
    return { draw, started };
  }

  const field = setupField();
  let fieldTimer = 0;
  if (field) {
    fieldTimer = setInterval(() => field.draw(performance.now() - field.started), 62);
    document.addEventListener("visibilitychange", () => {
      if (document.hidden) {
        clearInterval(fieldTimer);
      } else {
        clearInterval(fieldTimer);
        fieldTimer = setInterval(() => field.draw(performance.now() - field.started), 62);
      }
    });
  }

  /* ---- product window topology ----------------------------------------- */

  const STAGE_NODES = [
    { id: "board", x: 50, y: 47, face: "BOARD", label: "work list", kind: "core" },
    { id: "w1", x: 18, y: 27, face: "W1", label: "lexer", kind: "worker" },
    { id: "w2", x: 46, y: 13, face: "W2", label: "parser", kind: "worker" },
    { id: "w3", x: 78, y: 26, face: "W3", label: "pipeline", kind: "worker" },
    { id: "r1", x: 90, y: 49, face: "R1", label: "review", kind: "reviewer" },
    { id: "w4", x: 78, y: 75, face: "W4", label: "filters", kind: "worker" },
    { id: "r2", x: 51, y: 87, face: "R2", label: "review", kind: "reviewer" },
    { id: "claim", x: 21, y: 76, face: "CLM", label: "claim", kind: "reviewer" },
    { id: "lease", x: 9, y: 50, face: "LSE", label: "lease", kind: "reviewer" },
  ];
  const STAGE_PALETTE = ["93,242,194", "111,141,255", "185,140,255", "255,196,107"];

  function buildStageNodes() {
    const root = $("#lpStageNodes");
    if (!root) return [];
    const made = [];
    STAGE_NODES.forEach((def) => {
      const node = document.createElement("div");
      node.className = "lp-node";
      node.dataset.kind = def.kind;
      node.style.left = `${def.x}%`;
      node.style.top = `${def.y}%`;
      const orb = document.createElement("span");
      orb.className = "lp-node-orb";
      orb.textContent = def.face;
      const label = document.createElement("span");
      label.className = "lp-node-label";
      label.textContent = def.label;
      node.append(orb, label);
      root.appendChild(node);
      made.push({ def, node });
    });
    return made;
  }

  const stageNodes = buildStageNodes();
  const stageWorkers = stageNodes.filter((n) => n.def.kind !== "core");

  function setupStage() {
    const stage = $("#lpStage");
    const canvas = $("#lpStageCanvas");
    if (!stage || !canvas) return null;
    const ctx = canvas.getContext("2d");
    if (!ctx) return null;
    let width = 0;
    let height = 0;
    let dpr = 1;

    function resize() {
      const rect = stage.getBoundingClientRect();
      dpr = Math.min(window.devicePixelRatio || 1, 2);
      width = Math.max(1, rect.width);
      height = Math.max(1, rect.height);
      canvas.width = Math.round(width * dpr);
      canvas.height = Math.round(height * dpr);
      canvas.style.width = `${width}px`;
      canvas.style.height = `${height}px`;
      ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    }

    function quad(a, b, bend, t) {
      const mx = (a.x + b.x) / 2 - (b.y - a.y) * bend;
      const my = (a.y + b.y) / 2 + (b.x - a.x) * bend;
      const u = 1 - t;
      return {
        x: u * u * a.x + 2 * u * t * mx + t * t * b.x,
        y: u * u * a.y + 2 * u * t * my + t * t * b.y,
      };
    }

    function draw(time) {
      ctx.clearRect(0, 0, width, height);
      const core = { x: width * 0.5, y: height * 0.47 };
      const points = STAGE_NODES.filter((n) => n.kind !== "core").map((n) => ({
        x: (n.x / 100) * width,
        y: (n.y / 100) * height,
      }));

      ctx.save();
      [0.2, 0.31, 0.43].forEach((r, i) => {
        ctx.beginPath();
        ctx.ellipse(core.x, core.y, width * r * 0.72, height * r * 0.9, 0, 0, Math.PI * 2);
        ctx.strokeStyle = `rgba(255,255,255,${0.045 - i * 0.01})`;
        ctx.setLineDash([2, 8]);
        ctx.stroke();
      });
      ctx.restore();

      points.forEach((p, i) => {
        const bend = (i % 2 === 0 ? 1 : -1) * 0.055;
        const mid = quad(core, p, bend, 0.5);
        const grad = ctx.createLinearGradient(core.x, core.y, p.x, p.y);
        grad.addColorStop(0, "rgba(93,242,194,.18)");
        grad.addColorStop(0.6, i % 3 === 0 ? "rgba(111,141,255,.12)" : "rgba(255,255,255,.07)");
        grad.addColorStop(1, "rgba(255,255,255,.035)");
        ctx.beginPath();
        ctx.moveTo(core.x, core.y);
        ctx.quadraticCurveTo(mid.x, mid.y, p.x, p.y);
        ctx.strokeStyle = grad;
        ctx.lineWidth = 1;
        ctx.stroke();
      });

      if (reduceMotion) return;

      const count = 12;
      for (let i = 0; i < count; i++) {
        const edge = i % points.length;
        const p = points[edge];
        const bend = (edge % 2 === 0 ? 1 : -1) * 0.055;
        const t = (time * (0.00006 + (i % 4) * 0.000013) + i / count) % 1;
        const at = quad(core, p, bend, t);
        const color = STAGE_PALETTE[i % STAGE_PALETTE.length];
        const fade = t < 0.08 ? t / 0.08 : t > 0.92 ? (1 - t) / 0.08 : 1;

        const tail = quad(core, p, bend, Math.max(0, t - 0.04));
        ctx.beginPath();
        ctx.moveTo(tail.x, tail.y);
        ctx.lineTo(at.x, at.y);
        ctx.strokeStyle = `rgba(${color},${0.18 * fade})`;
        ctx.lineWidth = 1;
        ctx.stroke();

        ctx.beginPath();
        ctx.arc(at.x, at.y, 2, 0, Math.PI * 2);
        ctx.fillStyle = `rgba(${color},${0.85 * fade})`;
        ctx.shadowColor = `rgba(${color},.9)`;
        ctx.shadowBlur = 9;
        ctx.fill();
        ctx.shadowBlur = 0;
      }
    }

    resize();
    if ("ResizeObserver" in window) new ResizeObserver(() => { resize(); draw(0); }).observe(stage);
    else window.addEventListener("resize", () => { resize(); draw(0); });

    return { draw, started: performance.now() };
  }

  const stage = setupStage();
  if (stage) {
    if (reduceMotion) {
      stage.draw(0);
    } else {
      setInterval(() => stage.draw(performance.now() - stage.started), 58);
    }
  }

  let hotIndex = 0;
  if (stageWorkers.length && !reduceMotion) {
    setInterval(() => {
      stageWorkers.forEach((item) => item.node.classList.remove("hot"));
      const first = stageWorkers[hotIndex % stageWorkers.length];
      const second = stageWorkers[(hotIndex + 4) % stageWorkers.length];
      first.node.classList.add("hot");
      if (second !== first) second.node.classList.add("hot");
      hotIndex += 1;
    }, 1600);
  }

  /* ---- Doris / snapshot stats ------------------------------------------ */

  function readApiBase() {
    try {
      const raw = localStorage.getItem(API_KEY);
      if (!raw) return "";
      return new URL(raw).toString().replace(/\/+$/, "");
    } catch {
      return "";
    }
  }

  function normalizeRuns(payload) {
    const runs = Array.isArray(payload) ? payload : payload && payload.runs;
    return Array.isArray(runs) ? runs : [];
  }

  function sum(runs, key) {
    return runs.reduce((total, run) => total + (Number(run[key]) || 0), 0);
  }

  function formatWall(seconds) {
    const value = Number(seconds) || 0;
    if (value >= 3600) {
      return `${Math.floor(value / 3600)}h ${Math.round((value % 3600) / 60)}m`;
    }
    if (value >= 60) return `${Math.round(value / 60)}m`;
    return `${Math.round(value)}s`;
  }

  function latestRun(runs) {
    return [...runs].sort((a, b) =>
      String(b.updated_at || "").localeCompare(String(a.updated_at || ""))
    )[0] || null;
  }

  function setAll(selector, value) {
    $$(selector).forEach((el) => { el.textContent = String(value); });
  }

  function renderStats(runs) {
    if (!runs.length) return;
    const agents = sum(runs, "agent_count");
    const steps = sum(runs, "step_count");
    const letters = sum(runs, "letter_count");

    setAll('[data-stat="runs"]', runs.length);
    setAll('[data-stat="agents"]', agents);
    setAll('[data-stat="steps"]', steps);
    setAll('[data-stat="letters"]', letters);
    const foot = $(".lp-trace-foot > span");
    if (foot) foot.textContent = `${runs.length} runs · ${steps} steps · ${letters} letters`;

    const run = latestRun(runs);
    if (!run) return;
    setAll("[data-run]", run.run_id);
    setAll("[data-run-task]", run.task);
    setAll("[data-run-score]", `${run.score_passed ?? "—"}/${run.score_total ?? "—"}`);
    setAll("[data-run-agents]", `${run.agent_count ?? 0} agents`);
    setAll("[data-run-steps]", `${run.step_count ?? 0} steps`);

    $$("[data-run-verdict]").forEach((el) => {
      const clean = String(run.verdict || "").toLowerCase() === "clean";
      el.textContent = run.verdict || "unknown";
      el.classList.toggle("clean", clean);
    });
    $$("[data-run-link]").forEach((el) => {
      el.href = `trajectory.html?run=${encodeURIComponent(run.run_id)}`;
    });
  }

  async function loadStats() {
    const api = readApiBase();
    if (api) {
      try {
        const controller = new AbortController();
        const timer = setTimeout(() => controller.abort(), 3200);
        const res = await fetch(`${api}/api/runs`, { signal: controller.signal });
        clearTimeout(timer);
        if (res.ok) {
          const runs = normalizeRuns(await res.json());
          if (runs.length) {
            renderStats(runs);
            return;
          }
        }
      } catch {
        /* fall through to snapshot */
      }
    }
    try {
      const summary = await fetch("data/trajectory-summary.json", { cache: "no-store" });
      if (summary.ok) {
        const runs = normalizeRuns(await summary.json());
        if (runs.length) {
          renderStats(runs);
          return;
        }
      }
    } catch {
      /* fall back to the full snapshot */
    }
    try {
      const res = await fetch("data/trajectory-snapshot.json", { cache: "no-store" });
      if (!res.ok) return;
      const payload = await res.json();
      renderStats(normalizeRuns(payload));
    } catch {
      /* static fallbacks stay in place */
    }
  }

  loadStats();
})();
