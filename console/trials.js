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
})();
