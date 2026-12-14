(() => {
  "use strict";

  const stage = document.querySelector("#trialStage");
  const canvas = document.querySelector("#trialCanvas");
  const root = document.querySelector("#trialNodes");
  if (!stage || !canvas || !root) return;

  const reduceMotion = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
  const NODES = [
    { id: "task", x: 50, y: 13, face: "460", label: "frozen task set", kind: "task" },
    { id: "teamA", x: 16, y: 38, face: "A", label: "codex · board", kind: "team" },
    { id: "a1", x: 7, y: 58, face: "w1", kind: "agent" },
    { id: "a2", x: 23, y: 57, face: "w2", kind: "agent" },
    { id: "a3", x: 12, y: 77, face: "w3", kind: "agent" },
    { id: "a4", x: 31, y: 76, face: "w4", kind: "agent" },
    { id: "teamB", x: 84, y: 38, face: "B", label: "claude · draft", kind: "team", dim: true },
    { id: "b1", x: 93, y: 58, face: "w1", kind: "agent", dim: true },
    { id: "b2", x: 76, y: 57, face: "w2", kind: "agent", dim: true },
    { id: "eval", x: 50, y: 80, face: "EV", label: "shared evaluator", kind: "eval" },
  ];

  const made = [];
  NODES.forEach((def) => {
    const node = document.createElement("div");
    node.className = `tr-live-node${def.dim ? " dim" : ""}`;
    node.dataset.kind = def.kind;
    node.style.left = `${def.x}%`;
    node.style.top = `${def.y}%`;
    const orb = document.createElement("span");
    orb.className = "tr-live-orb";
    orb.textContent = def.face;
    node.appendChild(orb);
    if (def.label) {
      const label = document.createElement("span");
      label.className = "tr-live-label";
      label.textContent = def.label;
      node.appendChild(label);
    }
    root.appendChild(node);
    made.push({ def, node });
  });

  const ctx = canvas.getContext("2d");
  if (!ctx) return;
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
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  }

  const at = (def) => ({ x: (def.x / 100) * width, y: (def.y / 100) * height });

  function curve(a, b, bend, t) {
    const mx = (a.x + b.x) / 2 - (b.y - a.y) * bend;
    const my = (a.y + b.y) / 2 + (b.x - a.x) * bend;
    const u = 1 - t;
    return {
      x: u * u * a.x + 2 * u * t * mx + t * t * b.x,
      y: u * u * a.y + 2 * u * t * my + t * t * b.y,
    };
  }

  function link(a, b, bend, alpha) {
    const mid = curve(a, b, bend, 0.5);
    ctx.beginPath();
    ctx.moveTo(a.x, a.y);
    ctx.quadraticCurveTo(mid.x, mid.y, b.x, b.y);
    ctx.strokeStyle = `rgba(139,156,255,${alpha})`;
    ctx.lineWidth = 1;
    ctx.stroke();
  }

  function draw(time) {
    ctx.clearRect(0, 0, width, height);
    const map = Object.fromEntries(NODES.map((n) => [n.id, at(n)]));
    const core = map.eval;

    // evaluator halo
    ctx.save();
    [0.24, 0.36, 0.5].forEach((r, i) => {
      ctx.beginPath();
      ctx.ellipse(core.x, core.y, width * r * 0.62, height * r * 0.4, 0, 0, Math.PI * 2);
      ctx.strokeStyle = `rgba(139,156,255,${0.1 - i * 0.02})`;
      ctx.setLineDash([2, 7]);
      ctx.stroke();
    });
    ctx.restore();

    // task to teams
    link(map.task, map.teamA, -0.06, 0.17);
    link(map.task, map.teamB, 0.06, 0.08);

    // teams to evaluator
    link(map.teamA, core, 0.04, 0.28);
    link(map.teamB, core, -0.04, 0.1);

    // agents to their team
    ["a1", "a2", "a3", "a4"].forEach((id) => link(map[id], map.teamA, 0.02, 0.11));
    ["b1", "b2"].forEach((id) => link(map[id], map.teamB, -0.02, 0.055));

    if (reduceMotion) return;

    // active letters
    const activeSources = ["a1", "a2", "a3", "a4", "teamA", "a1", "a2", "a3", "a4"];
    activeSources.forEach((id, i) => {
      const p = (time * (0.000055 + i * 0.000004) + i / activeSources.length) % 1;
      const from = map[id];
      const point = curve(from, core, i % 2 === 0 ? 0.035 : -0.025, p);
      const tail = curve(from, core, i % 2 === 0 ? 0.035 : -0.025, Math.max(0, p - 0.045));
      const fade = p < 0.08 ? p / 0.08 : p > 0.92 ? (1 - p) / 0.08 : 1;

      ctx.beginPath();
      ctx.moveTo(tail.x, tail.y);
      ctx.lineTo(point.x, point.y);
      ctx.strokeStyle = `rgba(139,156,255,${0.24 * fade})`;
      ctx.lineWidth = 1;
      ctx.stroke();

      ctx.beginPath();
      ctx.arc(point.x, point.y, 1.9, 0, Math.PI * 2);
      ctx.fillStyle = `rgba(${i % 3 === 0 ? "196,167,255" : "139,156,255"},${0.9 * fade})`;
      ctx.shadowColor = "rgba(139,156,255,.9)";
      ctx.shadowBlur = 9;
      ctx.fill();
      ctx.shadowBlur = 0;
    });

    // draft team: a thin, slower stream
    ["teamB", "b1", "b2"].forEach((id, i) => {
      const p = (time * 0.000025 + i / 3) % 1;
      const point = curve(map[id], core, -0.03, p);
      const fade = Math.sin(Math.PI * p);
      ctx.beginPath();
      ctx.arc(point.x, point.y, 1.3, 0, Math.PI * 2);
      ctx.fillStyle = `rgba(139,156,255,${0.28 * fade})`;
      ctx.fill();
    });

    // evaluator ripple
    const ripple = (time * 0.00028) % 1;
    ctx.beginPath();
    ctx.arc(core.x, core.y, 26 + ripple * 40, 0, Math.PI * 2);
    ctx.strokeStyle = `rgba(139,156,255,${0.18 * (1 - ripple)})`;
    ctx.lineWidth = 1;
    ctx.stroke();
  }

  resize();
  if ("ResizeObserver" in window) new ResizeObserver(() => { resize(); draw(0); }).observe(stage);
  else window.addEventListener("resize", () => { resize(); draw(0); });

  if (reduceMotion) {
    draw(0);
  } else {
    const started = performance.now();
    setInterval(() => draw(performance.now() - started), 58);

    let hot = 0;
    const agents = made.filter((n) => n.def.kind === "agent" && !n.def.dim);
    if (agents.length) {
      setInterval(() => {
        agents.forEach((n) => n.node.classList.remove("hot"));
        agents[hot % agents.length].node.classList.add("hot");
        agents[(hot + 2) % agents.length].node.classList.add("hot");
        hot += 1;
      }, 1500);
    }
  }

  // readout step-activity strip
  const traceBars = document.querySelector("#trTraceBars");
  if (traceBars) {
    const heights = [32, 54, 38, 72, 46, 88, 61, 40, 76, 52, 96, 44, 68, 34, 82, 58, 48, 90, 64, 42];
    heights.forEach((h) => {
      const bar = document.createElement("i");
      bar.style.setProperty("--h", `${h}%`);
      traceBars.appendChild(bar);
    });
  }

  // section reveals
  if (!reduceMotion) {
    const groups = [
      ".tr-protocol-lead",
      ".tr-proto",
      ".tr-dossier-copy",
      ".tr-readout",
      ".tr-lineup .tr-section-head",
      ".tr-team",
      ".tr-plan",
      ".tr-rule-grid article",
      ".tr-final",
    ];
    const targets = [...document.querySelectorAll(groups.join(","))];
    const io = "IntersectionObserver" in window
      ? new IntersectionObserver((entries) => {
        entries.forEach((entry) => {
          if (!entry.isIntersecting) return;
          entry.target.classList.add("is-in");
          io.unobserve(entry.target);
        });
      }, { threshold: 0.12, rootMargin: "0px 0px -6% 0px" })
      : null;

    targets.forEach((el, i) => {
      el.classList.add("tr-reveal");
      el.style.setProperty("--rd", `${(i % 4) * 55}ms`);
      if (io) io.observe(el);
      else el.classList.add("is-in");
    });

    // never leave content hidden if the observer is interrupted
    if (io) setTimeout(() => targets.forEach((el) => el.classList.add("is-in")), 6000);
  }

  // ambient trial field behind the hero copy
  const fieldEl = document.querySelector("#trialField");
  const heroEl = document.querySelector(".tr-hero");
  if (fieldEl && heroEl) {
    const fctx = fieldEl.getContext("2d");
    if (!fctx) return;

    let fw = 0;
    let fh = 0;
    const fieldFit = () => {
      const rect = fieldEl.getBoundingClientRect();
      const ratio = Math.min(window.devicePixelRatio || 1, 1.75);
      fw = Math.max(1, rect.width);
      fh = Math.max(1, rect.height);
      fieldEl.width = Math.round(fw * ratio);
      fieldEl.height = Math.round(fh * ratio);
      fctx.setTransform(ratio, 0, 0, ratio, 0, 0);
    };

    const OFFS = [
      [-.078, .02], [-.048, -.062], [-.006, -.09], [.055, -.052], [.086, .022], [.042, .082], [-.036, .088],
    ];
    const HUBS = [
      { x: .2, y: .55, alpha: 1, label: "A" },
      { x: .8, y: .55, alpha: .48, label: "B" },
    ];

    function fieldFrame(time) {
      fctx.clearRect(0, 0, fw, fh);
      const u = Math.min(fw, fh);
      const core = { x: fw * 0.5, y: fh * 0.84 };

      // evaluator glow + orbit rings
      const glow = fctx.createRadialGradient(core.x, core.y, 0, core.x, core.y, u * 0.22);
      glow.addColorStop(0, "rgba(49,87,255,.105)");
      glow.addColorStop(1, "rgba(49,87,255,0)");
      fctx.fillStyle = glow;
      fctx.beginPath();
      fctx.arc(core.x, core.y, u * 0.22, 0, Math.PI * 2);
      fctx.fill();

      fctx.save();
      fctx.setLineDash([2, 7]);
      [[.17, .11, .11], [.28, .18, .055]].forEach(([rx, ry, a]) => {
        fctx.beginPath();
        fctx.ellipse(core.x, core.y, u * rx, u * ry, 0, 0, Math.PI * 2);
        fctx.strokeStyle = `rgba(49,87,255,${a})`;
        fctx.lineWidth = 1;
        fctx.stroke();
      });
      fctx.restore();

      const hubs = HUBS.map((h) => ({ ...h, px: fw * h.x, py: fh * h.y }));
      const teams = hubs.map((hub, hi) => {
        const count = hi === 0 ? 5 : 4;
        return OFFS.slice(0, count).map((o) => ({
          x: hub.px + o[0] * u * 1.18,
          y: hub.py + o[1] * u,
        }));
      });

      hubs.forEach((hub, hi) => {
        const a = hub.alpha;
        const agents = teams[hi];

        // agents feed the team hub
        agents.forEach((p) => {
          fctx.beginPath();
          fctx.moveTo(p.x, p.y);
          fctx.lineTo(hub.px, hub.py);
          fctx.strokeStyle = `rgba(49,87,255,${0.09 * a})`;
          fctx.lineWidth = 1;
          fctx.stroke();

          fctx.beginPath();
          fctx.arc(p.x, p.y, 1.7, 0, Math.PI * 2);
          fctx.fillStyle = `rgba(49,87,255,${0.46 * a})`;
          fctx.fill();
        });

        // team hub to the shared evaluator
        const bend = hi === 0 ? -0.08 : 0.08;
        const midX = (hub.px + core.x) / 2 + fw * bend;
        const midY = (hub.py + core.y) / 2;
        fctx.beginPath();
        fctx.moveTo(hub.px, hub.py);
        fctx.quadraticCurveTo(midX, midY, core.x, core.y);
        fctx.strokeStyle = `rgba(49,87,255,${0.19 * a})`;
        fctx.lineWidth = 1;
        fctx.stroke();

        // hub ring + core
        fctx.beginPath();
        fctx.arc(hub.px, hub.py, 10, 0, Math.PI * 2);
        fctx.strokeStyle = `rgba(49,87,255,${0.2 * a})`;
        fctx.lineWidth = 1;
        fctx.stroke();
        fctx.beginPath();
        fctx.arc(hub.px, hub.py, 3.2, 0, Math.PI * 2);
        fctx.fillStyle = `rgba(49,87,255,${0.6 * a})`;
        fctx.fill();

        fctx.font = "500 7px 'JetBrains Mono', monospace";
        fctx.fillStyle = `rgba(49,87,255,${0.42 * a})`;
        fctx.textAlign = "center";
        fctx.fillText(hub.label, hub.px, hub.py - 19);
      });

      // the evaluator itself
      fctx.beginPath();
      fctx.arc(core.x, core.y, 5, 0, Math.PI * 2);
      fctx.fillStyle = "rgba(49,87,255,.68)";
      fctx.fill();
      fctx.beginPath();
      fctx.arc(core.x, core.y, 13, 0, Math.PI * 2);
      fctx.strokeStyle = "rgba(123,92,255,.24)";
      fctx.lineWidth = 1;
      fctx.stroke();
      fctx.font = "500 7px 'JetBrains Mono', monospace";
      fctx.fillStyle = "rgba(49,87,255,.45)";
      fctx.textAlign = "center";
      fctx.fillText("EV", core.x, core.y - 23);

      if (reduceMotion) return;

      // letters travelling to the shared evaluator
      hubs.forEach((hub, hi) => {
        const a = hub.alpha;
        const bend = hi === 0 ? -0.08 : 0.08;
        const midX = (hub.px + core.x) / 2 + fw * bend;
        const midY = (hub.py + core.y) / 2;
        const streams = hi === 0 ? 4 : 2;
        for (let i = 0; i < streams; i += 1) {
          const p = (time * (hi === 0 ? 0.000075 : 0.000038) + i / streams + hi * 0.18) % 1;
          const mt = 1 - p;
          const x = mt * mt * hub.px + 2 * mt * p * midX + p * p * core.x;
          const y = mt * mt * hub.py + 2 * mt * p * midY + p * p * core.y;
          const fade = Math.sin(Math.PI * p);
          fctx.beginPath();
          fctx.arc(x, y, 1.9, 0, Math.PI * 2);
          fctx.fillStyle = `rgba(49,87,255,${0.7 * fade * a})`;
          fctx.shadowColor = "rgba(49,87,255,.65)";
          fctx.shadowBlur = 8;
          fctx.fill();
          fctx.shadowBlur = 0;
        }
      });

      // evaluator ripple
      const ripple = (time * 0.00032) % 1;
      fctx.beginPath();
      fctx.arc(core.x, core.y, 14 + ripple * 34, 0, Math.PI * 2);
      fctx.strokeStyle = `rgba(123,92,255,${0.18 * (1 - ripple)})`;
      fctx.lineWidth = 1;
      fctx.stroke();
    }

    fieldFit();
    if (reduceMotion) fieldFrame(0);
    else {
      const fieldStart = performance.now();
      setInterval(() => fieldFrame(performance.now() - fieldStart), 44);
    }

    if ("ResizeObserver" in window) new ResizeObserver(() => { fieldFit(); fieldFrame(0); }).observe(heroEl);
    else window.addEventListener("resize", () => { fieldFit(); fieldFrame(0); });
  }
})();
