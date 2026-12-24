/* Pulsing Console — a self-contained prototype.
   Simulated telemetry, rendered from the same primitives a live bridge would emit:
   { t, ev, from, to, tag, task, state, lease }.
   No external dependencies. */

(() => {
  "use strict";

  const $ = (sel, root = document) => root.querySelector(sel);
  const $$ = (sel, root = document) => Array.from(root.querySelectorAll(sel));
  const clamp = (v, a, b) => Math.max(a, Math.min(b, v));
  const lerp = (a, b, t) => a + (b - a) * t;
  const ease = (t) => (t < 0.5 ? 2 * t * t : 1 - Math.pow(-2 * t + 2, 2) / 2);
  const fmtTime = (s) => {
    const m = Math.floor(s / 60);
    const sec = (s % 60).toFixed(1).padStart(4, "0");
    return `${String(m).padStart(2, "0")}:${sec}`;
  };
  const fmtWall = (s) => {
    const m = Math.floor(s / 60);
    const sec = Math.floor(s % 60);
    return `${String(m).padStart(2, "0")}:${String(sec).padStart(2, "0")}`;
  };
  const fmtTokens = (n) => {
    if (n == null) return "—";
    if (n >= 1e6) return (n / 1e6).toFixed(2) + "M";
    if (n >= 1e3) return (n / 1e3).toFixed(1) + "K";
    return String(Math.round(n));
  };
  const hexA = (hex, a) => {
    const h = hex.replace("#", "");
    const r = parseInt(h.slice(0, 2), 16);
    const g = parseInt(h.slice(2, 4), 16);
    const b = parseInt(h.slice(4, 6), 16);
    return `rgba(${r},${g},${b},${a})`;
  };

  const C = {
    mint: "#5df2c2", mintRgb: "93,242,194",
    blue: "#6f8dff", blueRgb: "111,141,255",
    violet: "#b98cff", violetRgb: "185,140,255",
    amber: "#ffc46b", amberRgb: "255,196,107",
    rose: "#ff7091", roseRgb: "255,112,145",
    steel: "#9aa9c7", steelRgb: "154,169,199",
  };

  const REVIEW_NAMES = ["api", "deps", "edge", "logic", "regression", "relevance", "scope", "tests"];
  const REVIEW_FACES = ["API", "DEP", "EDG", "LOG", "REG", "REL", "SCP", "TST"];
  const UNIT_NAMES = ["lexer", "parser", "engine", "codegen", "cli", "errors", "tokens", "runtime", "stdlib", "ffi", "linker", "debug"];

  const S = {
    strategy: "board",
    harness: "codex",
    workers: 8,
    budget: "6h",
    selected: "director",
    time: 0,
    duration: 26,
    running: true,
    speed: 1,
    loopAt: 0,
    phase: "FORMING",
    round: 1,
    letters: 0,
    leases: 0,
    nodes: [],
    nodeMap: {},
    nodeEls: {},
    edges: [],
    edgeMap: new Map(),
    messages: [],
    msgSeq: 0,
    bursts: [],
    events: [],
    eventIndex: 0,
    feed: [],
    feedCount: 0,
    tasks: [],
    taskEls: {},
    taskMap: {},
    segments: {},
    lanes: [],
    markers: [],
    timelineAgents: [],
    score: "—",
    scoreTotal: 463,
    verdict: "running",
    boardVisible: false,
    planVisible: false,
    stageW: 0,
    stageH: 0,
    lastTs: 0,
    autoLoop: true,
    started: false,
    toastTimer: null,
    probeTimer: null,
    pulseTimers: {},
    caption: "",
    runId: "em-172106",
    taskPath: "commit0 / sqlparse",
  };

  const stage = $("#stage");
  const canvas = $("#wires");
  const ctx = canvas.getContext("2d");
  const nodesRoot = $("#nodes");
  const boardEl = $("#board");
  const boardArea = $("#boardArea");
  const planCard = $("#planCard");
  const planLines = $("#planLines");
  const feedEl = $("#feed");
  const laneLabels = $("#laneLabels");
  const laneTracks = $("#laneTracks");
  const markersEl = $("#markers");
  const playhead = $("#playhead");
  const toastEl = $("#toast");
  const liveBadge = $("#liveBadge");

  /* ------------------------------------------------------------------ */
  /* scenario builders                                                   */
  /* ------------------------------------------------------------------ */

  function node(id, opts = {}) {
    return {
      id,
      role: opts.role || id.toUpperCase(),
      name: opts.name || id,
      kind: opts.kind || "worker",
      face: opts.face || id.slice(0, 3),
      size: opts.size || 50,
      accent: opts.accent || C.mint,
      accentRgb: opts.accentRgb || C.mintRgb,
      nx: opts.nx ?? 0.5,
      ny: opts.ny ?? 0.5,
      state: opts.state || "idle",
      progress: opts.progress ?? 0,
      tokens: opts.tokens ?? Math.round(18000 + Math.random() * 140000),
      letters: opts.letters ?? 0,
      task: opts.task || "",
      tag: opts.tag || "",
      case: opts.case || "",
      sizeLabel: opts.sizeLabel || "",
    };
  }

  function workerNode(i, n, nx, ny, size = 48) {
    const accents = [C.mint, C.blue, C.violet, C.mint, C.blue, C.violet, C.mint, C.blue, C.violet, C.mint, C.blue, C.violet];
    const acc = accents[i % accents.length];
    const rgb = acc === C.mint ? C.mintRgb : acc === C.blue ? C.blueRgb : C.violetRgb;
    return node(`w${i + 1}`, {
      role: "WORKER",
      name: `w${i + 1}`,
      kind: "worker",
      face: `w${i + 1}`,
      size,
      accent: acc,
      accentRgb: rgb,
      nx,
      ny,
      tokens: Math.round(220000 + Math.random() * 900000),
      state: "idle",
    });
  }

  function ringPositions(centerX, centerY, rx, ry, count, startDeg = 0) {
    const out = [];
    for (let i = 0; i < count; i++) {
      const a = ((startDeg + (360 / count) * i) * Math.PI) / 180;
      out.push([centerX + rx * Math.cos(a), centerY + ry * Math.sin(a)]);
    }
    return out;
  }

  function at(events, t, fn) {
    events.push({ t, fn });
  }

  function buildOrchestrated() {
    const W = S.workers;
    const R = clamp(W, 2, 8);
    const reviewers = REVIEW_NAMES.slice(0, R);
    const nodes = [];
    const events = [];
    const edges = [];
    const cx = 0.5, cy = 0.47;

    nodes.push(node("director", {
      role: "DIRECTOR", name: "orchestrator", kind: "core", face: "D",
      size: 84, accent: C.mint, accentRgb: C.mintRgb, nx: cx, ny: cy,
      state: "routing", tokens: 1240000, task: "route round 1", tag: "round 1",
    }));
    nodes.push(node("writer", {
      role: "WRITER", name: "writer", kind: "worker", face: "W",
      size: 58, accent: C.blue, accentRgb: C.blueRgb, nx: cx, ny: 0.18,
      state: "idle", tokens: 468000, task: "await round 1",
    }));

    const angles = [15, 60, 120, 165, 195, 240, 300, 345];
    const pos = ringPositions(cx, cy, 0.37, 0.34, R, 0);
    // use fixed angular positions where possible so the composition stays balanced
    for (let i = 0; i < R; i++) {
      const a = (angles[i % angles.length] * Math.PI) / 180;
      const nx = cx + 0.37 * Math.cos(a);
      const ny = cy + 0.34 * Math.sin(a);
      nodes.push(node(`review_${reviewers[i]}`, {
        role: reviewers[i].toUpperCase(), name: reviewers[i], kind: "reviewer",
        face: REVIEW_FACES[i], size: 36, accent: C.violet, accentRgb: C.violetRgb,
        nx, ny, state: "idle", tokens: Math.round(40000 + Math.random() * 90000),
      }));
      edges.push({ a: "director", b: `review_${reviewers[i]}`, color: C.violet });
    }
    edges.push({ a: "director", b: "writer", color: C.mint });

    const reviewerIds = reviewers.map((r) => `review_${r}`);
    const verdicts = ["CLEAN", "CLEAN", "NEEDS_FIX", "CLEAN", "NEEDS_FIX", "CLEAN", "NEEDS_FIX", "CLEAN"].slice(0, R);

    at(events, 0.0, () => {
      setPhase("FORMING", 1);
      addFeed({ from: "system", to: "director", text: "run accepted · isolated process started", tag: "SYS", kind: "sys" });
      setNode("director", { state: "routing", task: "route round 1", progress: 8 });
    });
    at(events, 0.7, () => {
      addFeed({ from: "director", to: "team", text: `team formed · 1 writer · ${R} review checks`, tag: "TEAM" });
      setNode("writer", { state: "idle", task: "round 1 letter inbound", progress: 0 });
    });
    at(events, 1.0, () => {
      setPhase("ROUND 1", 1);
      send("director", "writer", "round 1 · implement", C.mint, {
        feed: true, tag: "LETTER", delay: 0.05,
        onArrive: () => {
          setNode("writer", { state: "writing", task: "write round 1 · sqlparse", progress: 16 });
          activity("writer", "work");
        },
      });
    });
    at(events, 2.4, () => setNode("writer", { progress: 42, task: "edit sqlparse/engine.py" }));
    at(events, 3.9, () => setNode("writer", { progress: 68, task: "run local checks" }));
    at(events, 5.2, () => {
      send("writer", "director", "patch ready · 23 files", C.blue, {
        feed: true, tag: "PATCH",
        onArrive: () => {
          setNode("writer", { state: "idle", progress: 100, task: "awaiting review" });
          activity("writer", "done");
          setNode("director", { state: "routing", task: "fan-out review round 1", progress: 42 });
          setPhase("REVIEW 1", 1);
        },
      });
    });
    at(events, 5.8, () => {
      reviewerIds.forEach((id) => {
        send("director", id, "review · round 1", C.violet, {
          quiet: true, delay: 0.04 + Math.random() * 0.18,
          onArrive: () => {
            setNode(id, { state: "reviewing", task: "review round 1", progress: 30 });
            activity(id, "review");
          },
        });
      });
    });

    reviewerIds.forEach((id, i) => {
      const verdict = verdicts[i];
      const t = 7.4 + i * 0.42;
      at(events, t, () => {
        const color = verdict === "CLEAN" ? C.mint : C.rose;
        send(id, "director", verdict, color, {
          feed: true, tag: verdict, kind: verdict === "NEEDS_FIX" ? "fix" : "",
          onArrive: () => {
            setNode(id, { state: "done", progress: 100, task: verdict });
            activity(id, verdict === "CLEAN" ? "done" : "stall");
          },
        });
      });
    });

    at(events, 11.8, () => {
      setPhase("SEND-BACK", 1);
      addFeed({ from: "director", to: "writer", text: "3 × NEEDS_FIX · sending the round back", tag: "FIX", kind: "fix" });
      send("director", "writer", "fix · review round 1", C.rose, {
        feed: false, big: true,
        onArrive: () => {
          setNode("writer", { state: "writing", task: "repair round 1 findings", progress: 12 });
          activity("writer", "work");
        },
      });
      reviewerIds.forEach((id) => {
        if (S.nodeMap[id].state === "reviewing") {
          setNode(id, { state: "idle", progress: 100, task: "round closed" });
          activity(id, "wait");
        }
      });
    });
    at(events, 13.2, () => setNode("writer", { progress: 40, task: "repair · scope + edge" }));
    at(events, 15.0, () => setNode("writer", { progress: 74, task: "rerun visible checks" }));
    at(events, 16.2, () => {
      send("writer", "director", "patch v2 · 27 files", C.blue, {
        feed: true, tag: "PATCH",
        onArrive: () => {
          setNode("writer", { state: "idle", progress: 100, task: "awaiting re-review" });
          activity("writer", "done");
          setPhase("REVIEW 2", 2);
          setNode("director", { task: "fan-out review round 2", progress: 60 });
        },
      });
    });
    at(events, 16.8, () => {
      reviewerIds.forEach((id, i) => {
        send("director", id, "review · round 2", C.violet, {
          quiet: true, delay: 0.04 + i * 0.03,
          onArrive: () => {
            setNode(id, { state: "reviewing", progress: 35, task: "re-review" });
            activity(id, "review");
          },
        });
      });
    });
    reviewerIds.forEach((id, i) => {
      at(events, 18.0 + i * 0.28, () => {
        send(id, "director", "CLEAN", C.mint, {
          feed: i < 4, tag: "CLEAN",
          onArrive: () => {
            setNode(id, { state: "done", progress: 100, task: "CLEAN" });
            activity(id, "done");
          },
        });
      });
    });
    at(events, 20.6, () => {
      setPhase("ACCEPTANCE", 2);
      addFeed({ from: "director", to: "acceptance", text: "running hidden test suite · 463 tests", tag: "CHECK", kind: "sys" });
      setNode("director", { state: "routing", task: "acceptance · 463 tests", progress: 78 });
      activity("writer", "wait");
    });
    at(events, 22.4, () => {
      setNode("director", { progress: 92 });
      addFeed({ from: "acceptance", to: "director", text: "408 passed · 55 failed · 0 errors", tag: "408/463" });
    });
    at(events, 23.4, () => {
      setPhase("CLEAN", 2);
      setScore(408, 463);
      updateTopWall("40:18");
      $("#topAgent").textContent = "02:58";
      setVerdict("clean");
      setNode("director", { state: "done", progress: 100, task: "verdict clean" });
      setNode("writer", { state: "done", progress: 100, task: "clean" });
      reviewerIds.forEach((id) => setNode(id, { state: "done", progress: 100 }));
      addFeed({ from: "system", to: "run", text: "verdict clean · wall 40:18 · agent-seconds 2h58m", tag: "CLEAN" });
      activity("writer", "done");
    });

    return {
      name: "orchestrated",
      duration: 24,
      caption: `1 writer · ${R} review checks · ${S.budget} budget`,
      board: false,
      plan: false,
      nodes,
      edges,
      timelineAgents: ["writer", ...reviewerIds],
      markers: [{ t: 1, label: "R1" }, { t: 16.2, label: "R2" }, { t: 20.6, label: "ACCEPT" }],
      events,
    };
  }

/* The board scenario's item names, evidence and acceptance line follow the dataset a run was
   launched from (configure.html stores it with the run config). The choreography — claims, one lost
   lease, a takeover, acceptance — is the same for every dataset, and every number is scripted. */
const BOARD_SCRIPTS = {
  default: {
    open: (n) => `skeleton opened · contract + ${n - 2} units + integrate`,
    items: [
      ["contract", "CONTRACT.md"],
      ["unit:lexer", "lexer.py · 41 tests"],
      ["unit:parser", "parser.py · 63 tests"],
      ["unit:engine", "engine.py · 57 tests"],
      ["unit:codegen", "codegen.py · 28 tests"],
      ["integrate", "build + check · exit 0"],
    ],
    checks: [408, 463], result: "408 passed · 55 failed · 0 errors",
    allDone: "10/10 board tasks complete · running acceptance",
    verdict: "verdict clean · wall 40:18 · board 10/10",
    caption: "acceptance 408/463", title: "unit delivery",
  },
  // ResearchClawBench: one workspace per task, a report per task, a rubric checklist per report
  rcbench: {
    open: (n) => `40 task workspaces listed · survey + ${n - 2} task reports + review`,
    items: [
      ["survey", "task list · 40 statements read"],
      ["task:Math_003", "report.md · rubric checklist"],
      ["task:Physics_002", "report.md · rubric checklist"],
      ["task:Earth_001", "report.md · rubric checklist"],
      ["task:Chemistry_000", "report.md · rubric checklist"],
      ["review", "cross-task review · 4 reports"],
    ],
    checks: [4, 4], result: "4 reports delivered · judge not run here",
    allDone: "6/6 board items complete · bundling reports",
    verdict: "verdict clean · wall 40:18 · board 6/6",
    caption: "RC Bench board · simulated", title: "task reports",
  },
  // goldbach.tech: lemma claims, one Lean file each, the CI build is the gate
  goldbach: {
    open: (n) => `desk · lemmas open for claim · setup + ${n - 2} lemma proofs + submit`,
    items: [
      ["setup", "goldbach-cli · lake build · ok"],
      ["lemma:even_sum", "EvenSum.lean · builds · no sorry"],
      ["lemma:weak_gc", "WeakGoldbach.lean · builds · no sorry"],
      ["lemma:exception_set", "ExceptionSet.lean · builds · no sorry"],
      ["lemma:density", "Density.lean · builds · no sorry"],
      ["submit", "PR · CI build · exit 0"],
    ],
    checks: [4, 4], result: "4 Lean files build · CI · no sorry",
    allDone: "6/6 board items complete · opening the PR",
    verdict: "verdict clean · wall 40:18 · board 6/6",
    caption: "Goldbach desk board · simulated", title: "lemma proofs",
  },
};
function boardScript() {
  const dataset = (readConfig() || {}).dataset;
  return BOARD_SCRIPTS[dataset] || BOARD_SCRIPTS.default;
}

  function buildBoard() {
    const W = S.workers;
    const nodes = [];
    const events = [];
    const edges = [];
    const workers = Array.from({ length: W }, (_, i) => `w${i + 1}`);
    const center = { x: 0.5, y: 0.5 };

    const pos = ringPositions(center.x, center.y, 0.49, 0.44, W, 0);
    workers.forEach((id, i) => {
      nodes.push(workerNode(i, W, pos[i][0], pos[i][1], W > 9 ? 42 : 48));
      edges.push({ a: id, b: "board", color: i % 3 === 0 ? C.blue : C.mint });
    });

    nodes.push(node("board", {
      role: "BOARD", name: "team board", kind: "board", face: "",
      size: 0, accent: C.mint, accentRgb: C.mintRgb, nx: 0.5, ny: 0.5, state: "open",
    }));
    nodes.push(node("director", {
      role: "DIRECTOR", name: "opened skeleton", kind: "core", face: "D",
      size: 42, accent: C.mint, accentRgb: C.mintRgb, nx: 0.055, ny: 0.93,
      state: "done", tokens: 182000, task: "skeleton opened", progress: 100,
    }));
    edges.push({ a: "director", b: "board", color: C.violet });

    const script = boardScript();
    const [contract, lexer, parser, engine, codegen, integrate] = script.items.map(([id]) => id);
    const evidence = Object.fromEntries(script.items);
    const tasks = script.items.map(([id]) => ({ id, name: id }));

    const contractWorker = workers[0];
    const lexerWorker = workers[Math.min(1, W - 1)];
    const parserWorker = workers[Math.min(2, W - 1)];
    const stallWorker = workers[W > 6 ? 7 : W - 1];
    const codegenWorker = workers[Math.min(3, W - 1)];
    const integrateWorker = workers[Math.min(4, W - 1)];
    const stallIndex = workers.indexOf(stallWorker);
    let takeoverWorker = workers[(stallIndex + 2) % W];
    if (takeoverWorker === stallWorker) takeoverWorker = workers[(stallIndex + 1) % W];

    at(events, 0.0, () => {
      setPhase("OPEN", 1);
      setBoardVisible(true);
      addFeed({ from: "director", to: "board", text: script.open(tasks.length), tag: "OPEN", kind: "sys" });
      setNode("director", { state: "done", task: "skeleton opened", progress: 100 });
      workers.forEach((id) => activity(id, "wait"));
    });
    at(events, 0.8, () => setPhase("CLAIMING", 1));

    const claimPlan = [
      { task: contract, worker: contractWorker, t: 1.0 },
      { task: lexer, worker: lexerWorker, t: 1.2 },
      { task: parser, worker: parserWorker, t: 1.4 },
      { task: engine, worker: stallWorker, t: 1.6 },
      { task: codegen, worker: codegenWorker, t: 1.8 },
    ];
    claimPlan.forEach(({ task, worker, t }) => {
      at(events, t, () => {
        if (!S.nodeMap[worker]) return;
        const ok = claimTask(task, worker, { leaseSecs: task === engine ? 10.6 : 18 });
        if (ok) {
          addFeed({ from: worker, to: "board", text: `claimed ${task}`, tag: "CLAIM" });
        }
      });
    });

    const finishes = [
      { task: contract, worker: contractWorker, t: 3.4, evidence: evidence[contract] },
      { task: lexer, worker: lexerWorker, t: 4.6, evidence: evidence[lexer] },
      { task: parser, worker: parserWorker, t: 5.6, evidence: evidence[parser] },
      { task: codegen, worker: codegenWorker, t: 6.6, evidence: evidence[codegen] },
    ];
    finishes.forEach(({ task, worker, t, evidence }) => {
      at(events, t, () => {
        if (!S.nodeMap[worker]) return;
        finishTask(task, worker, evidence);
        addFeed({ from: worker, to: "board", text: `finished ${task} · ${evidence}`, tag: "DONE" });
      });
    });

    at(events, 7.2, () => {
      if (!S.nodeMap[stallWorker]) return;
      setNode(stallWorker, { state: "stalled", task: `heartbeat lost · ${engine}`, progress: 64 });
      activity(stallWorker, "stall");
      selectNode(stallWorker);
      addFeed({ from: stallWorker, to: "board", text: `heartbeat lost · lease draining on ${engine}`, tag: "LEASE", kind: "lease" });
    });
    at(events, 11.0, () => {
      setPhase("LEASE", 1);
      addFeed({ from: "board", to: "run", text: `${engine} lease expires in 1.2s · item returns to open`, tag: "LEASE", kind: "lease" });
    });
    at(events, 12.2, () => {
      expireTask(engine);
      addFeed({ from: "board", to: "open", text: `lease expired · ${engine} returned to open`, tag: "LEASE", kind: "lease" });
      showToast("lease expired", `${engine} returned to the open list`);
    });
    at(events, 12.9, () => {
      if (!S.nodeMap[takeoverWorker]) return;
      const ok = claimTask(engine, takeoverWorker, { leaseSecs: 18, takeover: true });
      if (ok) {
        selectNode(takeoverWorker);
        addFeed({ from: takeoverWorker, to: "board", text: `attempt 2 · took over ${engine} from ${stallWorker}`, tag: "TAKEOVER", kind: "sys" });
        showToast("takeover complete", `${takeoverWorker} · attempt 2 · ${engine}`, true);
      }
    });
    at(events, 15.8, () => {
      if (!S.nodeMap[takeoverWorker]) return;
      finishTask(engine, takeoverWorker, evidence[engine]);
      addFeed({ from: takeoverWorker, to: "board", text: `finished ${engine} · ${evidence[engine]}`, tag: "DONE" });
    });
    at(events, 16.8, () => {
      if (S.taskMap[integrate] && S.taskMap[integrate].state === "open") {
        claimTask(integrate, integrateWorker, { leaseSecs: 18 });
        addFeed({ from: integrateWorker, to: "board", text: `claimed ${integrate} · all items complete`, tag: "CLAIM" });
      }
    });
    at(events, 20.2, () => {
      finishTask(integrate, integrateWorker, evidence[integrate]);
      addFeed({ from: integrateWorker, to: "board", text: `finished ${integrate} · ${evidence[integrate]}`, tag: "DONE" });
      setPhase("ACCEPTANCE", 2);
      addFeed({ from: "board", to: "acceptance", text: script.allDone, tag: "CHECK", kind: "sys" });
    });
    at(events, 22.6, () => {
      addFeed({ from: "acceptance", to: "board", text: script.result, tag: `${script.checks[0]}/${script.checks[1]}` });
    });
    at(events, 23.8, () => {
      setPhase("CLEAN", 2);
      setScore(script.checks[0], script.checks[1]);
      updateTopWall("40:18");
      $("#topAgent").textContent = "02:58";
      setVerdict("clean");
      workers.forEach((id) => setNode(id, { state: "done", progress: 100 }));
      addFeed({ from: "system", to: "run", text: script.verdict, tag: "CLEAN" });
    });

    return {
      name: "board",
      duration: 25,
      caption: `${W} writers · board lease 600s · ${script.caption}`,
      board: true,
      plan: false,
      nodes,
      edges,
      timelineAgents: workers,
      markers: [{ t: 1, label: "CLAIM" }, { t: 7.2, label: "LEASE" }, { t: 12.9, label: "TAKEOVER" }, { t: 20.2, label: "ACCEPT" }],
      events,
      tasks,
    };
  }

  function buildPlanner() {
    const W = S.workers;
    const nodes = [];
    const events = [];
    const edges = [];
    const workers = Array.from({ length: W }, (_, i) => `w${i + 1}`);
    const R = clamp(Math.min(4, Math.ceil(W / 2)), 2, 4);
    const center = { x: 0.59, y: 0.5 };

    nodes.push(node("planner", {
      role: "PLANNER", name: "plan session", kind: "worker", face: "P",
      size: 60, accent: C.violet, accentRgb: C.violetRgb, nx: 0.13, ny: 0.2,
      state: "planning", tokens: 286000, task: "write plan.md", tag: "plan",
    }));
    nodes.push(node("director", {
      role: "DIRECTOR", name: "orchestrator", kind: "core", face: "D",
      size: 78, accent: C.mint, accentRgb: C.mintRgb, nx: center.x, ny: center.y,
      state: "waiting", tokens: 940000, task: "await plan", tag: "plan",
    }));
    edges.push({ a: "planner", b: "director", color: C.violet });

    const pos = ringPositions(center.x, center.y, 0.26, 0.35, W, 20);
    workers.forEach((id, i) => {
      nodes.push(workerNode(i, W, pos[i][0], pos[i][1], W > 9 ? 40 : 46));
      edges.push({ a: "director", b: id, color: i % 2 ? C.blue : C.mint });
    });

    const reviewPos = [[0.86, 0.14], [0.93, 0.38], [0.92, 0.68], [0.8, 0.88]];
    for (let i = 0; i < R; i++) {
      nodes.push(node(`review_${REVIEW_NAMES[i]}`, {
        role: REVIEW_NAMES[i].toUpperCase(), name: REVIEW_NAMES[i], kind: "reviewer", face: REVIEW_FACES[i],
        size: 34, accent: C.violet, accentRgb: C.violetRgb,
        nx: reviewPos[i][0], ny: reviewPos[i][1], state: "idle",
        tokens: Math.round(30000 + Math.random() * 70000),
      }));
      edges.push({ a: "director", b: `review_${REVIEW_NAMES[i]}`, color: C.violet });
    }

    at(events, 0.0, () => {
      setPhase("PLANNING", 1);
      setPlanVisible(true);
      addFeed({ from: "planner", to: "repo", text: "reading repository · locating module boundaries", tag: "PLAN", kind: "sys" });
      setNode("planner", { state: "planning", task: "write plan.md", progress: 8 });
    });

    const lines = [1.0, 1.8, 2.6, 3.4, 4.2, 5.0];
    lines.forEach((t, i) => {
      at(events, t, () => {
        addPlanLine(i, i === 2 || i === 4);
        setNode("planner", { progress: 12 + i * 14, task: ["read TASK.md", "map modules", "define interfaces", "split units", "estimate work", "write plan.md"][i] });
      });
    });
    at(events, 3.0, () => setPlanFoot("scanning imports · 214 files"));
    at(events, 4.4, () => setPlanFoot("8 items · 8 units · 4 review checks"));
    at(events, 5.6, () => {
      setPlanFoot("plan accepted · 8 units");
      setPlanSha("sha 9f2c");
      addFeed({ from: "planner", to: "director", text: "plan.md written · 8 items · 8 units · sha 9f2c", tag: "PLAN", kind: "sys" });
      send("planner", "director", "plan · 9f2c", C.violet, {
        feed: false, big: true,
        onArrive: () => {
          setNode("planner", { state: "done", progress: 100, task: "plan.md accepted" });
          setNode("director", { state: "routing", task: "dispatch 8 units", progress: 18 });
          setPhase("DISPATCH", 1);
        },
      });
    });
    at(events, 6.2, () => {
      planCard.classList.add("collapsing");
      selectNode("director");
      addFeed({ from: "director", to: "team", text: "dispatching units from plan · 8 letters", tag: "FANOUT" });
    });
    at(events, 6.7, () => planCard.classList.add("hidden"));

    workers.forEach((id, i) => {
      at(events, 6.5 + i * 0.12, () => {
        const unit = UNIT_NAMES[i % UNIT_NAMES.length];
        send("director", id, `unit:${unit}`, C.mint, {
          quiet: true,
          onArrive: () => {
            setNode(id, { state: "writing", task: `unit:${unit}`, progress: 14 });
            activity(id, "work");
          },
        });
      });
    });
    at(events, 8.4, () => {
      addFeed({ from: "system", to: "run", text: "8 writers started from plan · no shared task list", tag: "RUN", kind: "sys" });
    });
    workers.forEach((id, i) => {
      at(events, 11.8 + i * 0.22, () => {
        setNode(id, { progress: 78, task: `unit:${UNIT_NAMES[i % UNIT_NAMES.length]} · tests` });
      });
      at(events, 13.0 + i * 0.2, () => {
        send(id, "director", "unit done", C.blue, {
          quiet: true,
          onArrive: () => {
            setNode(id, { state: "done", progress: 100 });
            activity(id, "done");
          },
        });
      });
    });
    at(events, 14.0, () => {
      setPhase("REVIEW", 2);
      setNode("director", { task: "fan-out review", progress: 58 });
      for (let i = 0; i < R; i++) {
        const id = `review_${REVIEW_NAMES[i]}`;
        send("director", id, "review · plan units", C.violet, {
          quiet: true, delay: i * 0.06,
          onArrive: () => {
            setNode(id, { state: "reviewing", progress: 40, task: "review" });
          },
        });
      }
    });
    for (let i = 0; i < R; i++) {
      at(events, 15.4 + i * 0.32, () => {
        const id = `review_${REVIEW_NAMES[i]}`;
        send(id, "director", i === 1 ? "NEEDS_FIX" : "CLEAN", i === 1 ? C.rose : C.mint, {
          feed: true, tag: i === 1 ? "NEEDS_FIX" : "CLEAN", kind: i === 1 ? "fix" : "",
          onArrive: () => setNode(id, { state: "done", progress: 100 }),
        });
      });
    }
    at(events, 18.4, () => {
      setPhase("ACCEPTANCE", 3);
      setNode("director", { state: "routing", task: "acceptance · 463 tests", progress: 80 });
      addFeed({ from: "director", to: "acceptance", text: "running hidden test suite · 463 tests", tag: "CHECK", kind: "sys" });
    });
    at(events, 20.2, () => {
      addFeed({ from: "acceptance", to: "director", text: "408 passed · 55 failed · 0 errors", tag: "408/463" });
    });
    at(events, 21.2, () => {
      setPhase("CLEAN", 3);
      setScore(408, 463);
      updateTopWall("40:18");
      $("#topAgent").textContent = "02:58";
      setVerdict("clean");
      setNode("director", { state: "done", progress: 100, task: "verdict clean" });
      workers.forEach((id) => setNode(id, { state: "done", progress: 100 }));
      addFeed({ from: "system", to: "run", text: "verdict clean · planner decomposition · wall 38:42", tag: "CLEAN" });
    });

    return {
      name: "planner",
      duration: 23,
      caption: `planner decomposition · ${W} units · ${R} review checks`,
      board: false,
      plan: true,
      nodes,
      edges,
      timelineAgents: workers,
      markers: [{ t: 0.8, label: "PLAN" }, { t: 6.5, label: "FANOUT" }, { t: 14, label: "REVIEW" }, { t: 18.4, label: "ACCEPT" }],
      events,
    };
  }

  /* ------------------------------------------------------------------ */
  /* runtime: scenario lifecycle                                        */
  /* ------------------------------------------------------------------ */

  /* A real director run, replayed from the site's replay_d4.json (letter metadata
     only: time, sender, recipient, size, verdict class). Long waits are compressed
     to one second each, the way the landing page's replay does. */
  function buildRecordedReplay(data) {
    const reviewers = (data.reviewers || []).slice(0, 8);
    const nodes = [];
    const edges = [];
    const events = [];
    const angles = [15, 60, 120, 165, 195, 240, 300, 345];
    const cx = 0.5, cy = 0.47;
    const mapId = (id) => (id === "judge" ? "director" : id);
    const shortTask = (data.task || "run").replace(/^pylint-dev__/, "").replace(/^commit0__/, "");

    nodes.push(node("director", {
      role: "DIRECTOR", name: "judge", kind: "core", face: "D",
      size: 84, accent: C.mint, accentRgb: C.mintRgb, nx: cx, ny: cy,
      state: "routing", tokens: 1240000, task: `replay · ${shortTask}`, tag: "replay",
    }));
    nodes.push(node("writer", {
      role: "WRITER", name: "writer", kind: "worker", face: "W",
      size: 58, accent: C.blue, accentRgb: C.blueRgb, nx: cx, ny: 0.18,
      state: "idle", tokens: 468000, task: "await round 1",
    }));

    reviewers.forEach((r, i) => {
      const a = (angles[i % angles.length] * Math.PI) / 180;
      nodes.push(node(r, {
        role: r.replace("review_", "").toUpperCase(), name: r, kind: "reviewer",
        face: REVIEW_FACES[i % REVIEW_FACES.length], size: 36,
        accent: C.violet, accentRgb: C.violetRgb,
        nx: cx + 0.37 * Math.cos(a), ny: cy + 0.34 * Math.sin(a),
        state: "idle", tokens: Math.round(40000 + Math.random() * 90000),
      }));
      edges.push({ a: "director", b: r, color: C.violet });
    });
    edges.push({ a: "director", b: "writer", color: C.mint });

    const steps = data.steps || [];
    let prev = steps.length ? steps[0].t : 0;
    let display = 0;
    const times = steps.map((s, i) => {
      if (i) display += Math.min(s.t - prev, 1.0);
      prev = s.t;
      return display;
    });
    const duration = display + 3;
    const markers = [];
    const seenReply = new Set();

    steps.forEach((s, i) => {
      const t = times[i] + 0.4;
      const from = mapId(s.from);
      const to = mapId(s.to);

      if (s.op === "team") {
        at(events, t, () => {
          setPhase("ROUND 1", 1);
          setNode("director", { state: "routing", task: `replay · ${shortTask}`, progress: 10 });
          addFeed({ from: "system", to: "run", text: `replay · ${shortTask} · ${s.n} workers`, tag: "REPLAY", kind: "sys" });
        });
      } else if (s.op === "fanout") {
        markers.push({ t, label: `R${s.round}` });
        at(events, t, () => {
          setPhase("REVIEW " + s.round, s.round);
          setNode("director", { state: "routing", task: `fan-out review round ${s.round}`, progress: 50 });
          addFeed({ from: "director", to: "team", text: `round ${s.round} · patch sent to ${reviewers.length} reviewers`, tag: "FANOUT" });
        });
      } else if (s.op === "sendback") {
        at(events, t, () => {
          setPhase("SEND-BACK", s.round);
          setNode("writer", { state: "writing", task: `repair round ${s.round} findings`, progress: 12 });
          activity("writer", "work");
          addFeed({ from: "director", to: "writer", text: `round ${s.round} · reviews sent back as written`, tag: "FIX", kind: "fix" });
        });
      } else if (s.op === "end") {
        at(events, t, () => {
          setPhase("CLEAN", s.rounds || data.rounds.length);
          const passed = data.audit_pass ?? 0;
          const total = passed + (data.audit_fail ?? 0);
          setScore(passed, total);
          updateTopWall(fmtWall(data.span));
          $("#topAgent").textContent = "—";
          setVerdict("clean");
          ["writer", ...reviewers].forEach((id) => setNode(id, { state: "done", progress: 100 }));
          addFeed({ from: "system", to: "run", text: `replay complete · ${data.letters} letters · ${data.rounds.length} rounds`, tag: "CLEAN" });
        });
      } else if (s.op === "mail") {
        if (to === "writer") {
          at(events, t, () => {
            send("director", "writer", "round letter", C.mint, {
              feed: true, tag: "LETTER",
              onArrive: () => {
                setNode("writer", { state: "writing", task: "write the round", progress: 20 });
                activity("writer", "work");
              },
            });
          });
        } else if (to.startsWith("review_")) {
          at(events, t, () => {
            send("director", to, "review", C.violet, {
              quiet: true,
              onArrive: () => {
                setNode(to, { state: "reviewing", progress: 40, task: "review" });
                activity(to, "review");
              },
            });
          });
        }
      } else if (s.op === "inbound") {
        const v = s.v || "CLEAN";
        if (from === "writer") {
          at(events, t, () => {
            send("writer", "director", "patch ready", C.blue, {
              feed: true, tag: "PATCH",
              onArrive: () => {
                setNode("writer", { state: "idle", progress: 100, task: "awaiting review" });
                activity("writer", "done");
              },
            });
          });
        } else if (from.startsWith("review_")) {
          const color = v === "NEEDS_FIX" ? C.rose : C.mint;
          const feed = v === "NEEDS_FIX" || !seenReply.has(from);
          if (!seenReply.has(from)) seenReply.add(from);
          at(events, t, () => {
            send(from, "director", v, color, {
              feed, tag: v, kind: v === "NEEDS_FIX" ? "fix" : "",
              onArrive: () => {
                setNode(from, { state: "done", progress: 100, task: v });
                activity(from, v === "CLEAN" ? "done" : "stall");
              },
            });
          });
        }
      }
    });

    return {
      name: "replay",
      duration,
      caption: `replay · ${shortTask} · ${data.letters} letters · ${data.rounds.length} rounds`,
      board: false,
      plan: false,
      replay: true,
      nodes,
      edges,
      timelineAgents: ["writer", ...reviewers],
      markers,
      events,
      total: (data.audit_pass || 0) + (data.audit_fail || 0),
    };
  }

  function scenarioFor(strategy) {
    if (S.replayData) return buildRecordedReplay(S.replayData);
    if (strategy === "orchestrated") return buildOrchestrated();
    if (strategy === "planner") return buildPlanner();
    return buildBoard();
  }

  function startScenario(scenarioOverride) {
    clearTimeouts();
    stage.classList.remove("fading");
    S.started = true;
    S.time = 0;
    S.running = true;
    S.phase = "FORMING";
    S.round = 1;
    S.letters = 0;
    S.leases = 0;
    S.messages = [];
    S.msgSeq = 0;
    S.bursts = [];
    S.feed = [];
    S.feedCount = 0;
    S.tasks = [];
    S.taskMap = {};
    S.taskEls = {};
    S.segments = {};
    S.lanes = [];
    S.timelineAgents = [];
    S.markers = [];
    S.eventIndex = 0;
    S.verdict = "running";
    S.score = "—";
    S.scoreTotal = 463;
    S.nodeEls = {};
    S.nodeMap = {};
    S.nodes = [];
    S.edges = [];
    S.edgeMap.clear();
    S.selected = S.replayData ? "director" : S.strategy === "board" ? "w2" : S.strategy === "planner" ? "planner" : "director";
    nodesRoot.innerHTML = "";
    feedEl.innerHTML = "";
    boardArea.innerHTML = "";
    planLines.innerHTML = "";
    planCard.classList.add("hidden");
    planCard.classList.remove("collapsing");
    boardEl.classList.add("hidden");
    $("#boardMini").classList.add("hidden");
    resetHud();
    const scenario = scenarioOverride || scenarioFor(S.strategy);
    $$(".strategy").forEach((b) => b.classList.toggle("active", !scenario.replay && b.dataset.strategy === S.strategy));
    const replayBtn = $("#btnRecorded");
    if (replayBtn) replayBtn.classList.toggle("active", !!scenario.replay);
    if (scenario.replay) {
      setScore("—", scenario.total || 31);
      updateTopWall("—");
      $("#topAgent").textContent = "—";
    } else {
      setScore(408, 463);
      updateTopWall("40:18");
      $("#topAgent").textContent = "02:58";
    }
    setVerdict("running");
    S.duration = scenario.duration;
    S.loopAt = scenario.duration + 8;
    S.caption = scenario.caption;
    S.nodes = scenario.nodes;
    S.edges = scenario.edges.map((e, i) => ({ ...e, index: i, glowAt: -10 }));
    S.events = scenario.events.slice().sort((a, b) => a.t - b.t);
    S.timelineAgents = scenario.timelineAgents;
    S.markers = scenario.markers || [];
    S.boardVisible = !!scenario.board;
    S.planVisible = !!scenario.plan;
    if (scenario.tasks) setupBoard(scenario.tasks);
    if (scenario.board) {
      setBoardVisible(true);
      renderBoard();
    }
    if (scenario.plan) {
      setPlanVisible(true);
      setPlanFoot("reading repository…");
      setPlanSha("sha —");
    }
    S.nodes.forEach((n) => { S.nodeMap[n.id] = n; });
    S.edges.forEach((e) => {
      S.edgeMap.set(`${e.a}|${e.b}`, e);
      S.edgeMap.set(`${e.b}|${e.a}`, e);
    });
    buildNodeDom();
    if (S.nodeEls[S.selected]) selectNode(S.selected);
    buildTimeline();
    layout();
    updateHud();
    updateInspector();
    updateRunIdentity();
    $("#stageCaption").textContent = scenario.caption;
    $("#captionModel").textContent = $("#modelName").value || "Not configured";
    setPhase("FORMING", 1);
    setPaused(false);
    S.lastTs = performance.now();
    S.loopAt = scenario.duration + 8;
    S.autoLoop = true;
  }

  function clearTimeouts() {
    if (S.toastTimer) clearTimeout(S.toastTimer);
    Object.values(S.pulseTimers).forEach((t) => clearTimeout(t));
    S.pulseTimers = {};
  }

  function setPaused(paused) {
    S.running = !paused;
    if (!paused) {
      S.autoLoop = true;
      S.lastTs = performance.now();
    }
    liveBadge.classList.toggle("paused", paused);
    liveBadge.innerHTML = paused ? "<i></i>PAUSED" : "<i></i>LIVE";
    const btn = $("#btnPause");
    btn.innerHTML = paused
      ? '<svg viewBox="0 0 16 16" aria-hidden="true"><path d="M5 3.2v9.6L12 8z"/></svg>'
      : '<svg viewBox="0 0 16 16" aria-hidden="true"><path d="M4 3h2.2v10H4zM9.8 3H12v10H9.8z"/></svg>';
  }

  function updateRunIdentity() {
    if (S.replayData) {
      const d = S.replayData;
      const shortTask = (d.task || "run").replace(/^pylint-dev__/, "").replace(/^commit0__/, "");
      S.runId = d.run || "replay";
      $("#runId").textContent = S.runId;
      $("#runPath").innerHTML = `${shortTask} <span>/</span> replay`;
      $("#demoBadge").textContent = "REPLAY";
      return;
    }
    const ids = { orchestrated: "dir-172106", board: "em-172106", planner: "pln-172106" };
    S.runId = ids[S.strategy] || "em-172106";
    $("#runId").textContent = S.runId;
    const task = S.taskPath || "commit0 / sqlparse";
    const parts = task.split("/").map((part) => part.trim()).filter(Boolean);
    $("#runPath").innerHTML = parts.length > 1
      ? `${parts[0]} <span>/</span> ${parts.slice(1).join("/")}`
      : task;
    $("#demoBadge").textContent = "SIM";
  }

  /* ------------------------------------------------------------------ */
  /* runtime: nodes                                                     */
  /* ------------------------------------------------------------------ */

  function buildNodeDom() {
    nodesRoot.innerHTML = "";
    S.nodes.forEach((n, i) => {
      if (n.kind === "board") return;
      const el = document.createElement("div");
      el.className = "node";
      el.dataset.id = n.id;
      el.dataset.kind = n.kind;
      el.dataset.state = n.state;
      el.style.setProperty("--accent", n.accent);
      el.style.setProperty("--accent-rgb", n.accentRgb);
      el.style.setProperty("--s", `${n.size}px`);
      el.style.setProperty("--p", n.progress);
      el.style.animationDelay = `${i * 0.035}s`;
      el.innerHTML = `
        <div class="node-orb"><span class="node-face">${n.face}</span></div>
        <div class="node-label"><b>${n.role}</b><span>${n.name}</span></div>
        <div class="node-state"><i></i><span>${n.state}</span></div>
      `;
      el.addEventListener("click", () => selectNode(n.id));
      nodesRoot.appendChild(el);
      S.nodeEls[n.id] = el;
    });
  }

  function selectNode(id) {
    if (!S.nodeMap[id]) return;
    S.selected = id;
    Object.values(S.nodeEls).forEach((el) => el.classList.remove("selected"));
    if (S.nodeEls[id]) S.nodeEls[id].classList.add("selected");
    updateInspector();
  }

  function setNode(id, patch) {
    const n = S.nodeMap[id];
    if (!n) return;
    Object.assign(n, patch);
    const el = S.nodeEls[id];
    if (el) {
      if (patch.state) el.dataset.state = patch.state;
      if (patch.progress != null) el.style.setProperty("--p", patch.progress);
      const st = $(".node-state span", el);
      if (st) st.textContent = n.state;
      if (patch.task) el.title = `${n.name} · ${patch.task}`;
    }
    if (id === S.selected) updateInspector();
    updateHud();
  }

  function pulseNode(id) {
    const el = S.nodeEls[id];
    if (!el) return;
    el.classList.remove("pulse");
    void el.offsetWidth;
    el.classList.add("pulse");
    clearTimeout(S.pulseTimers[id]);
    S.pulseTimers[id] = setTimeout(() => el.classList.remove("pulse"), 650);
  }

  function activity(agentId, type) {
    if (!agentId || agentId === "board") return;
    const list = S.segments[agentId] || (S.segments[agentId] = []);
    const open = list.find((s) => s.end == null);
    if (open && open.type === type) return;
    if (open) open.end = S.time;
    if (type) list.push({ type, start: S.time, end: null });
    updateTimeline();
  }

  /* ------------------------------------------------------------------ */
  /* runtime: board                                                     */
  /* ------------------------------------------------------------------ */

  function setupBoard(tasks) {
    S.tasks = tasks.map((t) => ({ ...t, state: "open", owner: null, leaseEnd: null, leaseTotal: 0, takeover: false }));
    S.taskMap = {};
    S.taskEls = {};
    boardArea.innerHTML = "";
    S.tasks.forEach((t) => {
      S.taskMap[t.id] = t;
      const el = document.createElement("div");
      el.className = "task";
      el.dataset.state = "open";
      el.dataset.task = t.id;
      el.innerHTML = `
        <div class="task-line"><span class="task-name">${t.name}</span><span class="task-state">open</span></div>
        <div class="task-line"><span class="task-owner">—</span><span class="task-lease"><i></i></span></div>
        <span class="takeover-badge">TAKEOVER</span>
      `;
      el.addEventListener("click", () => {
        const task = S.taskMap[t.id];
        if (task && task.owner) selectNode(task.owner);
      });
      boardArea.appendChild(el);
      S.taskEls[t.id] = el;
    });
  }

  function claimTask(taskId, worker, opts = {}) {
    const t = S.taskMap[taskId];
    if (!t || t.state !== "open" || !S.nodeMap[worker]) return false;
    // a worker holds one claim at a time
    if (S.tasks.some((x) => x.state === "claimed" && x.owner === worker)) return false;
    t.state = "claimed";
    t.owner = worker;
    t.takeover = !!opts.takeover;
    t.leaseTotal = opts.leaseSecs || 18;
    t.leaseEnd = S.time + t.leaseTotal;
    t.claimedAt = S.time;
    renderBoard();
    pulseNode(worker);
    setNode(worker, { state: "writing", task: taskId, progress: 18, leaseEnd: t.leaseEnd });
    activity(worker, "work");
    send(worker, "board", `claim ${taskId}`, C.amber, { quiet: true, dur: 0.55 });
    if (opts.takeover) {
      const el = S.taskEls[taskId];
      if (el) {
        el.classList.remove("takeover");
        void el.offsetWidth;
        el.classList.add("takeover");
      }
    }
    updateHud();
    return true;
  }

  function finishTask(taskId, worker, evidence) {
    const t = S.taskMap[taskId];
    if (!t) return;
    t.state = "done";
    t.owner = worker;
    t.leaseEnd = null;
    renderBoard();
    pulseNode(worker);
    setNode(worker, { state: "done", task: `${taskId} · done`, progress: 100, leaseEnd: null });
    activity(worker, "done");
    send(worker, "board", `evidence · ${evidence || "done"}`, C.mint, { quiet: true, dur: 0.65 });
    updateHud();
  }

  function expireTask(taskId) {
    const t = S.taskMap[taskId];
    if (!t || t.state !== "claimed") return;
    const owner = t.owner;
    t.state = "open";
    t.owner = null;
    t.leaseEnd = null;
    t.takeover = false;
    renderBoard();
    const el = S.taskEls[taskId];
    if (el) {
      el.classList.remove("flash");
      void el.offsetWidth;
      el.classList.add("flash");
    }
    if (owner) {
      setNode(owner, { state: "lost", task: `${taskId} · lease lost`, progress: 0, leaseEnd: null });
      activity(owner, "stall");
    }
    S.leases += 1;
    updateHud();
  }

  function renderBoard() {
    if (!S.tasks.length) return;
    let done = 0, claimed = 0;
    S.tasks.forEach((t) => {
      const el = S.taskEls[t.id];
      if (!el) return;
      el.dataset.state = t.state;
      el.querySelector(".task-state").textContent = t.state;
      el.querySelector(".task-owner").textContent = t.owner || "—";
      if (t.state === "claimed" && t.leaseEnd) {
        const remain = clamp(t.leaseEnd - S.time, 0, t.leaseTotal);
        const pct = t.leaseTotal ? (remain / t.leaseTotal) * 100 : 0;
        el.querySelector(".task-lease i").style.width = `${pct}%`;
      } else {
        el.querySelector(".task-lease i").style.width = t.state === "done" ? "100%" : "0%";
      }
      if (t.state === "done") done++;
      if (t.state === "claimed") claimed++;
    });
    positionTasks();
    const summary = $("#boardSummary");
    if (summary) summary.textContent = `${S.tasks.length} tasks · ${claimed} claimed · ${done} done`;
    const counts = $("#boardCounts");
    if (counts) counts.textContent = `${S.tasks.length} tasks`;
    renderMiniTasks();
  }

  function positionTasks() {
    if (!S.tasks.length || !boardArea) return;
    const w = boardArea.clientWidth || 480;
    const gap = 6;
    const colW = (w - 16) / 3;
    const cardW = Math.max(100, colW - 8);
    const cardH = 36;
    const cols = { open: 0, claimed: 1, done: 2 };
    const counts = { open: 0, claimed: 0, done: 0 };
    S.tasks.forEach((t) => {
      const el = S.taskEls[t.id];
      if (!el) return;
      const col = cols[t.state] ?? 0;
      const row = counts[t.state] || 0;
      counts[t.state] = row + 1;
      el.style.width = `${cardW}px`;
      el.style.height = `${cardH}px`;
      el.style.left = `${col * (colW + 8) + 4}px`;
      el.style.top = `${row * (cardH + gap) + 2}px`;
    });
  }

  function renderMiniTasks() {
    const root = $("#miniTasks");
    if (!root) return;
    root.innerHTML = S.tasks.slice(0, 6).map((t) => `
      <div class="mini-task ${t.state}">
        <i></i><b>${t.name}</b><span>${t.owner || t.state}</span>
      </div>
    `).join("");
  }

  function updateBoardLeases() {
    if (!S.tasks.length) return;
    S.tasks.forEach((t) => {
      if (t.state !== "claimed" || !t.leaseEnd) return;
      const el = S.taskEls[t.id];
      if (!el) return;
      const remain = clamp(t.leaseEnd - S.time, 0, t.leaseTotal);
      const pct = t.leaseTotal ? (remain / t.leaseTotal) * 100 : 0;
      el.querySelector(".task-lease i").style.width = `${pct}%`;
    });
  }

  function setBoardVisible(visible) {
    S.boardVisible = visible;
    boardEl.classList.toggle("hidden", !visible);
    $("#boardMini").classList.toggle("hidden", !visible);
    if (visible) {
      requestAnimationFrame(positionTasks);
    }
  }

  /* ------------------------------------------------------------------ */
  /* runtime: plan                                                      */
  /* ------------------------------------------------------------------ */

  function setPlanVisible(visible) {
    S.planVisible = visible;
    planCard.classList.toggle("hidden", !visible);
    planCard.classList.remove("collapsing");
  }

  function addPlanLine(i, hot) {
    const div = document.createElement("div");
    div.className = `plan-line w${(i % 6) + 1}${hot ? " hot" : ""}`;
    planLines.appendChild(div);
  }

  function setPlanFoot(text) {
    const el = $("#planFoot");
    if (el) el.textContent = text;
  }

  function setPlanSha(text) {
    const el = $("#planSha");
    if (el) el.textContent = text;
  }

  /* ------------------------------------------------------------------ */
  /* runtime: messages and canvas                                       */
  /* ------------------------------------------------------------------ */

  function send(from, to, label, color, opts = {}) {
    const edge = S.edgeMap.get(`${from}|${to}`) || S.edgeMap.get(`${to}|${from}`);
    if (!edge) return null;
    if (!S.nodeMap[from] || !S.nodeMap[to]) return null;
    edge.glowAt = S.time;
    S.letters += 1;
    const fromNode = S.nodeMap[from];
    if (fromNode) fromNode.letters = (fromNode.letters || 0) + 1;
    const msg = {
      id: ++S.msgSeq,
      from, to, label, color,
      start: S.time + (opts.delay || 0),
      dur: opts.dur || 0.95,
      big: !!opts.big,
      quiet: !!opts.quiet,
      feed: !!opts.feed,
      tag: opts.tag || "",
      kind: opts.kind || "",
      onArrive: opts.onArrive,
      arrived: false,
    };
    S.messages.push(msg);
    updateHud();
    return msg;
  }

  function arrive(msg) {
    if (msg.arrived) return;
    msg.arrived = true;
    const n = S.nodeMap[msg.to];
    if (n && n.kind !== "board") burst(n.x, n.y, msg.color);
    pulseNode(msg.to);
    if (msg.feed && !msg.quiet) {
      addFeed({
        from: msg.from, to: msg.to, text: msg.label,
        tag: msg.tag, kind: msg.kind,
      });
    }
    if (typeof msg.onArrive === "function") msg.onArrive();
  }

  function burst(x, y, color) {
    S.bursts.push({ x, y, color, start: S.time, dur: 0.65 });
  }

  function quadPoint(edge, t) {
    const a = S.nodeMap[edge.a], b = S.nodeMap[edge.b];
    if (!a || !b) return { x: 0, y: 0 };
    const ar = a.kind === "board" ? 0 : a.size / 2 + 2;
    const br = b.kind === "board" ? 0 : b.size / 2 + 2;
    const dx = b.x - a.x, dy = b.y - a.y;
    const len = Math.hypot(dx, dy) || 1;
    const ux = dx / len, uy = dy / len;
    const x1 = a.x + ux * ar, y1 = a.y + uy * ar;
    const x2 = b.x - ux * br, y2 = b.y - uy * br;
    const mx = (x1 + x2) / 2, my = (y1 + y2) / 2;
    const sign = edge.index % 2 === 0 ? 1 : -1;
    const bend = Math.min(52, len * 0.14) * sign;
    const cx = mx - uy * bend, cy = my + ux * bend;
    const it = 1 - t;
    return {
      x: it * it * x1 + 2 * it * t * cx + t * t * x2,
      y: it * it * y1 + 2 * it * t * cy + t * t * y2,
      x1, y1, x2, y2, cx, cy,
    };
  }

  function resizeCanvas() {
    const rect = stage.getBoundingClientRect();
    const dpr = Math.min(window.devicePixelRatio || 1, 2);
    S.stageW = rect.width;
    S.stageH = rect.height;
    canvas.width = Math.round(rect.width * dpr);
    canvas.height = Math.round(rect.height * dpr);
    canvas.style.width = `${rect.width}px`;
    canvas.style.height = `${rect.height}px`;
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  }

  function layout() {
    const rect = stage.getBoundingClientRect();
    S.stageW = rect.width;
    S.stageH = rect.height;
    const padX = 44, padY = 42;
    S.nodes.forEach((n) => {
      if (n.kind === "board") {
        n.x = rect.width / 2;
        n.y = rect.height / 2;
        n.size = 0;
      } else {
        n.x = padX + n.nx * (rect.width - padX * 2);
        n.y = padY + n.ny * (rect.height - padY * 2);
      }
      const el = S.nodeEls[n.id];
      if (el) {
        el.style.left = `${n.x}px`;
        el.style.top = `${n.y}px`;
      }
    });
    resizeCanvas();
    positionTasks();
    draw();
  }

  function draw() {
    if (!ctx || !S.stageW) return;
    ctx.clearRect(0, 0, S.stageW, S.stageH);

    // a quiet drifting starfield behind the graph
    if (!S.stars) {
      let seed = 41;
      const rnd = () => {
        seed = (seed * 1664525 + 1013904223) >>> 0;
        return seed / 4294967296;
      };
      S.stars = Array.from({ length: 86 }, () => ({
        nx: rnd(), ny: rnd(), r: 0.35 + rnd() * 0.95,
        p: rnd() * Math.PI * 2, warm: rnd() > 0.72,
      }));
    }
    ctx.save();
    ctx.globalCompositeOperation = "lighter";
    S.stars.forEach((s) => {
      const tw = 0.5 + 0.5 * Math.sin(S.time * 0.65 + s.p);
      ctx.globalAlpha = 0.025 + tw * 0.075;
      ctx.fillStyle = s.warm ? "#ffd9a6" : "#a9ffe8";
      ctx.beginPath();
      ctx.arc(s.nx * S.stageW, s.ny * S.stageH, s.r, 0, Math.PI * 2);
      ctx.fill();
    });
    ctx.restore();

    // static + recently active edges
    S.edges.forEach((edge) => {
      const a = S.nodeMap[edge.a], b = S.nodeMap[edge.b];
      if (!a || !b) return;
      const p = quadPoint(edge, 0);
      ctx.beginPath();
      ctx.moveTo(p.x1, p.y1);
      ctx.quadraticCurveTo(p.cx, p.cy, p.x2, p.y2);
      ctx.strokeStyle = "rgba(255,255,255,0.052)";
      ctx.lineWidth = 1;
      ctx.setLineDash(a.kind === "board" || b.kind === "board" ? [2, 6] : []);
      ctx.stroke();
      ctx.setLineDash([]);

      const age = S.time - (edge.glowAt || -10);
      if (age >= 0 && age < 1.8) {
        const alpha = (1 - age / 1.8) * 0.55;
        const grad = ctx.createLinearGradient(p.x1, p.y1, p.x2, p.y2);
        grad.addColorStop(0, hexA(edge.color || C.mint, alpha * 0.2));
        grad.addColorStop(0.5, hexA(edge.color || C.mint, alpha));
        grad.addColorStop(1, hexA(edge.color || C.mint, alpha * 0.15));
        ctx.beginPath();
        ctx.moveTo(p.x1, p.y1);
        ctx.quadraticCurveTo(p.cx, p.cy, p.x2, p.y2);
        ctx.strokeStyle = grad;
        ctx.lineWidth = 1.2;
        ctx.stroke();
      }
    });

    // particles
    ctx.save();
    ctx.globalCompositeOperation = "lighter";
    S.messages.forEach((m) => {
      if (m.arrived) return;
      const t = (S.time - m.start) / m.dur;
      if (t < 0 || t > 1) return;
      const edge = S.edgeMap.get(`${m.from}|${m.to}`) || S.edgeMap.get(`${m.to}|${m.from}`);
      if (!edge) return;
      const e = ease(t);
      const head = quadPoint(edge, e);
      for (let j = 1; j <= 11; j++) {
        const tt = e - j * 0.016;
        if (tt < 0) break;
        const p1 = quadPoint(edge, tt);
        const p2 = quadPoint(edge, Math.max(0, tt + 0.008));
        ctx.beginPath();
        ctx.moveTo(p1.x, p1.y);
        ctx.lineTo(p2.x, p2.y);
        ctx.strokeStyle = hexA(m.color, (1 - j / 12) * 0.62);
        ctx.lineWidth = Math.max(0.6, 2.4 - j * 0.14);
        ctx.stroke();
      }
      ctx.shadowColor = m.color;
      ctx.shadowBlur = 20;
      ctx.beginPath();
      ctx.arc(head.x, head.y, m.big ? 3.5 : 2.8, 0, Math.PI * 2);
      ctx.fillStyle = m.color;
      ctx.fill();
      ctx.shadowBlur = 0;
      ctx.beginPath();
      ctx.arc(head.x, head.y, 0.9, 0, Math.PI * 2);
      ctx.fillStyle = "rgba(255,255,255,.9)";
      ctx.fill();
      ctx.beginPath();
      ctx.arc(head.x, head.y, m.big ? 7 : 4.6, 0, Math.PI * 2);
      ctx.strokeStyle = hexA(m.color, 0.28);
      ctx.lineWidth = 0.8;
      ctx.stroke();

      if (m.big) {
        ctx.font = "500 7px 'JetBrains Mono', monospace";
        ctx.fillStyle = hexA(m.color, 0.85);
        ctx.textAlign = "center";
        ctx.fillText(m.label, head.x, head.y - 11);
      }
    });

    // arrival bursts
    S.bursts.forEach((b) => {
      const p = (S.time - b.start) / b.dur;
      if (p < 0 || p > 1) return;
      const alpha = 1 - p;
      ctx.strokeStyle = hexA(b.color, alpha * 0.6);
      ctx.lineWidth = 1;
      for (let i = 0; i < 8; i++) {
        const a = (i / 8) * Math.PI * 2;
        const r1 = 3 + p * 7;
        const r2 = 7 + p * 18;
        ctx.beginPath();
        ctx.moveTo(b.x + Math.cos(a) * r1, b.y + Math.sin(a) * r1);
        ctx.lineTo(b.x + Math.cos(a) * r2, b.y + Math.sin(a) * r2);
        ctx.stroke();
      }
    });
    ctx.restore();
  }

  /* ------------------------------------------------------------------ */
  /* runtime: timeline                                                  */
  /* ------------------------------------------------------------------ */

  function buildTimeline() {
    laneLabels.innerHTML = "";
    laneTracks.innerHTML = "";
    markersEl.innerHTML = "";
    S.lanes = S.timelineAgents.map((id) => {
      const label = document.createElement("div");
      label.className = "lane-label";
      const n = S.nodeMap[id];
      label.textContent = n ? (n.kind === "reviewer" ? `review:${n.name}` : n.name) : id;
      laneLabels.appendChild(label);
      const track = document.createElement("div");
      track.className = "lane-track";
      laneTracks.appendChild(track);
      return { id, labelEl: label, trackEl: track, segEls: [] };
    });
    S.markers.forEach((m) => {
      const el = document.createElement("div");
      el.className = "marker";
      el.style.left = `${clamp((m.t / S.duration) * 100, 0, 100)}%`;
      el.innerHTML = `<span>${m.label}</span>`;
      markersEl.appendChild(el);
    });
    updateTimeline();
  }

  function updateTimeline() {
    if (!S.lanes.length) return;
    const dur = S.duration || 1;
    S.lanes.forEach((lane) => {
      const segs = S.segments[lane.id] || [];
      // rebuild only if the segment count changed
      if (lane.segEls.length !== segs.length) {
        lane.trackEl.innerHTML = "";
        lane.segEls = segs.map((s) => {
          const el = document.createElement("i");
          el.className = `seg ${s.type}`;
          lane.trackEl.appendChild(el);
          return el;
        });
      }
      segs.forEach((s, i) => {
        const el = lane.segEls[i];
        if (!el) return;
        el.className = `seg ${s.type}`;
        const end = s.end == null ? S.time : s.end;
        const left = clamp((s.start / dur) * 100, 0, 100);
        const width = clamp(((end - s.start) / dur) * 100, 0.35, 100 - left);
        el.style.left = `${left}%`;
        el.style.width = `${width}%`;
      });
      const n = S.nodeMap[lane.id];
      const hot = n && ["writing", "reviewing", "planning", "routing"].includes(n.state);
      lane.labelEl.classList.toggle("hot", !!hot);
    });
    const pct = clamp((S.time / dur) * 100, 0, 100);
    playhead.style.left = `${pct}%`;
    const progress = $("#stageProgress");
    if (progress) progress.style.width = `${pct}%`;
    $("#elapsed").textContent = fmtTime(S.time);
  }

  /* ------------------------------------------------------------------ */
  /* runtime: hud, feed, inspector                                      */
  /* ------------------------------------------------------------------ */

  function setPhase(name, round) {
    S.phase = name;
    S.round = round;
    $("#phase").textContent = name;
    $("#round").textContent = round ? `ROUND ${round} / 3` : "ROUND —";
  }

  function setScore(passed, total) {
    S.score = passed;
    S.scoreTotal = total;
    const html = passed === "—" ? `—<em>/${total}</em>` : `${passed}<em>/${total}</em>`;
    $("#topScore").innerHTML = html;
    $("#footScore").textContent = passed === "—" ? `— / ${total}` : `${passed} / ${total}`;
  }

  function setVerdict(v) {
    S.verdict = v;
    $("#footVerdict").textContent = `verdict · ${v}`;
    $("#footVerdict").style.color = v === "clean" ? "var(--mint)" : "var(--faint)";
  }

  function updateTopWall(value) {
    $("#topWall").textContent = value;
  }

  function resetHud() {
    $("#phase").textContent = "FORMING";
    $("#round").textContent = "ROUND 1 / 3";
    $("#hudLetters").textContent = "0";
    $("#hudActive").textContent = "0";
    $("#hudLeases").textContent = "0";
    $("#topAgent").textContent = "—";
    $("#feedCount").textContent = "0 events";
  }

  function updateHud() {
    $("#hudLetters").textContent = String(S.letters);
    const active = S.nodes.filter((n) => ["writing", "reviewing", "planning", "routing"].includes(n.state)).length;
    $("#hudActive").textContent = String(active);
    $("#hudLeases").textContent = String(S.leases);
    $("#feedCount").textContent = `${S.feedCount} events`;
  }

  function addFeed({ from, to, text, tag = "", kind = "" }) {
    S.feedCount += 1;
    S.feed.unshift({ from, to, text, tag, kind, t: S.time });
    S.feed = S.feed.slice(0, 8);
    renderFeed();
    updateHud();
  }

  function renderFeed() {
    feedEl.innerHTML = S.feed.map((f) => `
      <div class="feed-item ${f.kind || ""}">
        <div class="feed-meta"><b>${f.from}</b><span class="arrow">→</span><span>${f.to}</span><span style="margin-left:auto">${fmtTime(f.t)}</span></div>
        <div class="feed-text">${f.text}</div>
        ${f.tag ? `<span class="feed-tag ${f.kind || ""}">${f.tag}</span>` : ""}
      </div>
    `).join("");
  }

  function updateInspector() {
    const n = S.nodeMap[S.selected] || S.nodes.find((x) => x.kind !== "board");
    if (!n) return;
    $("#agentRole").textContent = n.role;
    $("#agentName").textContent = n.name;
    const stateEl = $("#agentState");
    stateEl.textContent = n.state;
    stateEl.className = `state-pill ${n.state}`;
    $("#agentOrb").querySelector("span").textContent = n.face || "·";
    $("#agentOrb").style.borderColor = hexA(n.accent, 0.34);
    $("#agentOrb").style.background = `radial-gradient(circle at 32% 28%, ${hexA(n.accent, 0.32)}, rgba(7,10,13,.92) 66%)`;
    $("#agentOrb").style.boxShadow = `0 0 24px ${hexA(n.accent, 0.13)}, inset 0 0 18px ${hexA(n.accent, 0.06)}`;
    $("#agentModel").textContent = $("#modelName").value || "model";
    $("#mTokens").textContent = fmtTokens(n.tokens);
    $("#mLetters").textContent = String(n.letters || 0);
    $("#mLease").textContent = n.leaseEnd ? `${Math.max(0, Math.ceil(n.leaseEnd - S.time))}s` : "—";
    $("#mProgress").textContent = `${Math.round(n.progress || 0)}%`;
    $("#currentTitle").textContent = n.task || `${n.role.toLowerCase()} · ${n.name}`;
    $("#currentTag").textContent = n.tag || S.phase.toLowerCase();
    $("#currentBar").style.width = `${clamp(n.progress || 0, 0, 100)}%`;
    $("#currentBar").style.background = `linear-gradient(90deg, ${n.accent}, ${C.blue})`;
  }

  function showToast(title, sub, mint = false) {
    const el = toastEl;
    $("#toastTitle").textContent = title;
    $("#toastSub").textContent = sub;
    $("#toastIco").textContent = mint ? "✓" : "↻";
    el.classList.toggle("mint", mint);
    el.classList.add("show");
    if (S.toastTimer) clearTimeout(S.toastTimer);
    S.toastTimer = setTimeout(() => el.classList.remove("show"), 3000);
  }

  /* ------------------------------------------------------------------ */
  /* main loop                                                          */
  /* ------------------------------------------------------------------ */

  function tick(now) {
    // Throttled webviews may only give us a tick every few hundred ms; catch up
    // instead of playing the whole run at a fraction of real time.
    const dtRaw = Math.min(0.6, (now - (S.lastTs || now)) / 1000);
    S.lastTs = now;
    if (S.running) {
      S.time += dtRaw * S.speed;
      while (S.eventIndex < S.events.length && S.events[S.eventIndex].t <= S.time) {
        const ev = S.events[S.eventIndex++];
        try { ev.fn(); } catch (err) { console.error("scenario event failed", err); }
      }
      // deliver messages
      S.messages.forEach((m) => {
        if (!m.arrived && S.time >= m.start + m.dur) arrive(m);
      });
      // leases
      updateBoardLeases();
      updateTimeline();
      if (S.selected) updateInspector();
      if (S.time > S.loopAt && S.autoLoop) {
        S.autoLoop = false;
        stage.classList.add("fading");
        setTimeout(() => {
          startScenario();
          stage.classList.remove("fading");
        }, 520);
      }
    }
    draw();
  }

  /* ------------------------------------------------------------------ */
  /* UI wiring                                                          */
  /* ------------------------------------------------------------------ */

  function setHarness(h) {
    S.harness = h;
    $$("#harness button").forEach((b) => b.classList.toggle("active", b.dataset.harness === h));
    const codex = h === "codex";
    $("#harnessHint").textContent = codex
      ? "codex exec --json · mailbox + board as MCP servers"
      : "claude --print --output-format stream-json · MCP via --mcp-config";
    $("#wirePill").textContent = codex ? "/responses" : "/v1/messages";
    $("#modelHint").textContent = codex
      ? "Key stays server-side · per-run codex-home config"
      : "Anthropic-compatible · ANTHROPIC_BASE_URL per run";
    $("#harnessNote").textContent = codex ? "MCP injected" : "adapter";
  }

  function setStrategy(s) {
    S.replayData = null;
    S.strategy = s;
    $$(".strategy").forEach((b) => b.classList.toggle("active", b.dataset.strategy === s));
    startScenario();
  }

  function updateSliderFill() {
    const input = $("#workers");
    const min = Number(input.min), max = Number(input.max), v = Number(input.value);
    const pct = ((v - min) / (max - min)) * 100;
    input.style.setProperty("--fill", `${pct}%`);
    $("#workersVal").textContent = String(v);
  }

  function probeGateway() {
    const url = $("#modelUrl").value.trim();
    const probe = $("#probe");
    if (!url) {
      probe.className = "probe down";
      probe.innerHTML = "<i></i>not set";
      return;
    }
    probe.className = "probe";
    probe.innerHTML = "<i></i>checking…";
    if (S.probeTimer) clearTimeout(S.probeTimer);
    S.probeTimer = setTimeout(() => {
      probe.className = "probe";
      probe.innerHTML = `<i></i>${16 + Math.floor(Math.random() * 14)}ms`;
    }, 650);
  }

  function bind() {
    $$("#harness button").forEach((b) => b.addEventListener("click", () => setHarness(b.dataset.harness)));
    $$(".strategy").forEach((b) => b.addEventListener("click", () => setStrategy(b.dataset.strategy)));
    $$("#budget button").forEach((b) => b.addEventListener("click", () => {
      S.budget = b.dataset.budget;
      $$("#budget button").forEach((x) => x.classList.toggle("active", x === b));
      $("#stageCaption").textContent = scenarioCaption();
    }));
    $("#workers").addEventListener("input", updateSliderFill);
    $("#workers").addEventListener("change", () => {
      S.replayData = null;
      S.workers = Number($("#workers").value);
      startScenario();
    });
    $("#modelUrl").addEventListener("change", () => { probeGateway(); $("#captionModel").textContent = $("#modelName").value || "Not configured"; });
    $("#modelName").addEventListener("input", () => { $("#captionModel").textContent = $("#modelName").value || "Not configured"; updateInspector(); });
    $("#btnStart").addEventListener("click", () => {
      S.replayData = null;
      const btn = $("#btnStart");
      btn.classList.add("running");
      btn.querySelector(".start-label").textContent = "Running";
      startScenario();
      setTimeout(() => {
        btn.classList.remove("running");
        btn.querySelector(".start-label").textContent = "Launch run";
      }, 1600);
    });
    $("#btnRecorded").addEventListener("click", async () => {
      try {
        const res = await fetch("data/replay-d4.json", { cache: "no-store" });
        if (!res.ok) throw new Error(`HTTP ${res.status}`);
        S.replayData = await res.json();
        startScenario();
      } catch (err) {
        window.__lastReplayError = (err && err.stack) || String(err);
        console.error("replay data unavailable", err);
        showToast("replay unavailable", "data/replay-d4.json could not be loaded");
      }
    });
    $("#btnPause").addEventListener("click", () => setPaused(S.running));
    $("#btnReplay").addEventListener("click", startScenario);
    $("#btnSpeed").addEventListener("click", () => {
      S.speed = S.speed === 1 ? 2 : S.speed === 2 ? 4 : 1;
      $("#speedLabel").textContent = `${S.speed}×`;
    });
    $("#btnCinema").addEventListener("click", () => {
      $("#app").classList.toggle("cinema");
      requestAnimationFrame(() => { layout(); });
    });
    window.addEventListener("resize", () => { layout(); });
    if ("ResizeObserver" in window) {
      let resizeTimer = 0;
      new ResizeObserver(() => {
        clearTimeout(resizeTimer);
        resizeTimer = setTimeout(layout, 60);
      }).observe(stage);
    }
    window.addEventListener("keydown", (e) => {
      if (e.target && ["INPUT", "TEXTAREA"].includes(e.target.tagName)) return;
      if (e.code === "Space") { e.preventDefault(); setPaused(S.running); }
      if (e.key === "r" || e.key === "R") startScenario();
      if (e.key === "1") setStrategy("orchestrated");
      if (e.key === "2") setStrategy("board");
      if (e.key === "3") setStrategy("planner");
    });
  }

  function scenarioCaption() {
    if (S.replayData) {
      const d = S.replayData;
      const short = (d.task || "run").replace(/^pylint-dev__/, "").replace(/^commit0__/, "");
      return `replay · ${short} · ${d.letters} letters · ${d.rounds.length} rounds`;
    }
    if (S.strategy === "orchestrated") return `1 writer · ${clamp(S.workers, 2, 8)} review checks · ${S.budget} budget`;
    if (S.strategy === "planner") return `planner decomposition · ${S.workers} units · ${clamp(Math.min(4, Math.ceil(S.workers / 2)), 2, 4)} review checks`;
    return `${S.workers} writers · board lease 600s · ${boardScript().caption}`;
  }

  /* ------------------------------------------------------------------ */
  /* init                                                               */
  /* ------------------------------------------------------------------ */

  /* Deterministic preview used by the screenshot pass and by anyone who wants a
     frozen frame of a given phase. Fast-forwards the same scripted event stream. */
  function seek(target, strategy) {
    if (strategy && strategy !== S.strategy) {
      S.strategy = strategy;
      $$(".strategy").forEach((b) => b.classList.toggle("active", b.dataset.strategy === strategy));
    }
    startScenario();
    S.autoLoop = false;
    setPaused(true);
    S.time = 0;
    S.eventIndex = 0;
    // Walk events and message arrivals in one time-ordered stream. Advancing all
    // scripted events first would let a stale onArrive callback overwrite a later
    // phase (e.g. REVIEW 2 after the run already reached CLEAN).
    let guard = 0;
    while (guard++ < 10000) {
      const evT = S.eventIndex < S.events.length ? S.events[S.eventIndex].t : Infinity;
      let msg = null;
      let msgT = Infinity;
      for (const m of S.messages) {
        if (m.arrived) continue;
        const at = m.start + m.dur;
        if (at < msgT) { msgT = at; msg = m; }
      }
      const next = Math.min(evT, msgT);
      if (next > target) break;
      S.time = Math.max(S.time, next);
      if (evT <= msgT) {
        const ev = S.events[S.eventIndex++];
        try { ev.fn(); } catch (err) { console.error("seek event failed", err); }
      } else if (msg) {
        arrive(msg);
      }
    }
    S.time = target;
    updateBoardLeases();
    updateTimeline();
    updateHud();
    updateInspector();
    draw();
    $$(".node").forEach((n) => { n.style.opacity = "1"; });
    return { strategy: S.strategy, time: S.time, phase: S.phase, letters: S.letters };
  }

  window.__pulsing = {
    seek,
    pause: () => setPaused(true),
    resume: () => setPaused(false),
    state: S,
  };

  function readConfig() {
    try {
      const raw = localStorage.getItem("pulsing-config");
      return raw ? JSON.parse(raw) : null;
    } catch {
      return null;
    }
  }

  function applyConfig(cfg) {
    if (!cfg) return;
    if (cfg.task) S.taskPath = cfg.task;
    if (["orchestrated", "board", "planner"].includes(cfg.strategy)) {
      S.strategy = cfg.strategy;
      $$(".strategy").forEach((button) => {
        button.classList.toggle("active", button.dataset.strategy === cfg.strategy);
      });
    }
    if (cfg.harness) setHarness(cfg.harness);
    // a dataset with its own board script also names the board and the pre-rendered score
    const script = BOARD_SCRIPTS[cfg.dataset];
    if (script) {
      $("#boardTitle").textContent = script.title;
      $("#topScore").innerHTML = `${script.checks[0]}<em>/${script.checks[1]}</em>`;
      $("#footScore").textContent = `${script.checks[0]} / ${script.checks[1]}`;
    }
    if (cfg.modelUrl) $("#modelUrl").value = cfg.modelUrl;
    if (cfg.modelName) $("#modelName").value = cfg.modelName;
    if (cfg.workers) {
      S.workers = Math.max(2, Math.min(12, Number(cfg.workers) || 8));
      $("#workers").value = String(S.workers);
      updateSliderFill();
    }
    if (cfg.budget) {
      S.budget = cfg.budget;
      $$("#budget button").forEach((button) => {
        button.classList.toggle("active", button.dataset.budget === cfg.budget);
      });
    }
  }

  function init() {
    bind();
    const cfg = readConfig();
    if (cfg) {
      applyConfig(cfg);
    } else {
      updateSliderFill();
      setHarness("codex");
      S.workers = Number($("#workers").value);
    }
    // no model configured? default to Pulsing's own 30B backend
    if (!$("#modelUrl").value.trim()) $("#modelUrl").value = "http://10.201.6.48:8717/v1";
    if (!$("#modelName").value.trim()) $("#modelName").value = "qwen3-coder-30b";
    updateRunIdentity();
    const backlink = $(".backlink");
    if (backlink) backlink.classList.toggle("hidden", !/\/console(\/|$)/.test(location.pathname));
    probeGateway();
    startScenario();
    // rAF is throttled in the embedded browser when the pane loses focus; a plain
    // interval keeps the simulation and the canvas alive for screenshots and demos.
    S.lastTs = performance.now();
    setInterval(() => tick(performance.now()), 33);
  }

  init();
})();
