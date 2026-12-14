(() => {
  "use strict";

  const $ = (sel, root = document) => root.querySelector(sel);
  const $$ = (sel, root = document) => Array.from(root.querySelectorAll(sel));
  const STORAGE_KEY = "pulsing-doris-api";
  const META_API = document.querySelector('meta[name="pulsing-api"]')?.content || "";
  const storageGet = (key) => {
    try { return localStorage.getItem(key) || ""; } catch { return ""; }
  };
  const storageSet = (key, value) => {
    try { if (value) localStorage.setItem(key, value); else localStorage.removeItem(key); } catch { /* private mode */ }
  };
  const normalizeApi = (value) => {
    const raw = String(value || "").trim().replace(/\/+$/, "");
    if (!raw) return "";
    return /^https?:\/\//i.test(raw) ? raw : "";
  };
  const queryParams = new URLSearchParams(location.search);
  const requestedSnapshot = queryParams.get("api") === "snapshot";
  const initialApi = requestedSnapshot
    ? ""
    : queryParams.get("api") || storageGet(STORAGE_KEY) || META_API || "";

  const state = {
    runs: [],
    run: null,
    agents: [],
    agent: null,
    steps: [],
    health: null,
    filter: "all",
    query: "",
    loading: false,
    mode: "api",
    snapshot: null,
    apiBase: normalizeApi(initialApi),
    forceSnapshot: requestedSnapshot,
    agentCache: new Map(),
    compare: { active: false, a: null, b: null, agentsA: [], agentsB: [], seq: 0 },
  };

  const esc = (value) =>
    String(value ?? "")
      .replaceAll("&", "&amp;")
      .replaceAll("<", "&lt;")
      .replaceAll(">", "&gt;")
      .replaceAll('"', "&quot;")
      .replaceAll("'", "&#39;");

  const fmtTokens = (n) => {
    if (n === null || n === undefined || n === "") return "—";
    const v = Number(n);
    if (!Number.isFinite(v)) return "—";
    if (v >= 1e6) return (v / 1e6).toFixed(2) + "M";
    if (v >= 1e3) return (v / 1e3).toFixed(1) + "K";
    return String(v);
  };
  const fmtWall = (s) => {
    const v = Number(s);
    if (!Number.isFinite(v)) return "—";
    if (v < 60) return v.toFixed(1) + "s";
    const h = Math.floor(v / 3600);
    const m = Math.floor((v % 3600) / 60);
    return h ? `${h}h ${m}m` : `${m}m ${Math.round(v % 60)}s`;
  };
  const fmtTime = (v) => {
    if (!v) return "—";
    return String(v).replace("T", " ").replace("Z", "").slice(0, 19);
  };
  const asJson = (value) => {
    if (typeof value !== "string") return value;
    try {
      return JSON.parse(value);
    } catch {
      return value;
    }
  };
  const pretty = (value) => {
    const v = asJson(value);
    if (v === null || v === undefined) return "";
    if (typeof v === "string") return v;
    return JSON.stringify(v, null, 2);
  };
  const statusClass = (status) => {
    if (status === "completed") return "completed";
    if (status === "failed") return "failed";
    return "incomplete";
  };

  async function loadSnapshot() {
    const response = await fetch("data/trajectory-snapshot.json", { cache: "no-store" });
    if (!response.ok) throw new Error(`snapshot HTTP ${response.status}`);
    const data = await response.json();
    state.snapshot = data;
    state.mode = "snapshot";
    return data;
  }

  async function get(path) {
    const response = await fetch(`${state.apiBase}${path}`, { headers: { Accept: "application/json" } });
    let data = {};
    try {
      data = await response.json();
    } catch {
      data = {};
    }
    if (!response.ok) throw new Error(data.error || `HTTP ${response.status}`);
    return data;
  }

  function renderHealth() {
    const h = state.health;
    const healthEl = $("#health");
    const pill = $("#storePill");
    const snapshot = state.mode === "snapshot";
    if (!h) {
      healthEl.textContent = "API offline";
      healthEl.classList.add("off");
      pill.textContent = "offline";
      return;
    }
    healthEl.classList.remove("off");
    healthEl.classList.toggle("snapshot", snapshot);
    const counts = h.counts || {};
    healthEl.textContent = snapshot
      ? `snapshot · ${counts.run_results ?? 0} runs · ${counts.pulsing_step ?? 0} steps`
      : `${h.doris?.current_user || "?"} · ${counts.run_results ?? 0} runs · ${counts.pulsing_step ?? 0} steps`;
    const connectLabel = $("#connectLabel");
    const connectButton = $("#btnConnect");
    if (connectLabel) connectLabel.textContent = snapshot ? "Connect" : "Live";
    if (connectButton) connectButton.classList.toggle("connected", !snapshot);
    $("#target").textContent = h.target || "pulsing_meta";
    $("#storeRuns").textContent = counts.run_results ?? 0;
    $("#storeAgents").textContent = counts.agent_sessions ?? 0;
    $("#storeSteps").textContent = counts.pulsing_step ?? 0;
    $("#storeLetters").textContent = counts.run_letters ?? 0;
    pill.textContent = snapshot ? "snapshot" : "read-only";
    pill.classList.toggle("snapshot", snapshot);
    $("#storeNote").textContent = snapshot
      ? `static snapshot · ${state.snapshot?.generated_at || "Doris pulsing_meta"}`
      : `${h.target || "pulsing_meta"} · Stream Load · Unique Key`;
  }

  function renderRuns() {
    const root = $("#runs");
    $("#runCount").textContent = state.runs.length;
    if (!state.runs.length) {
      root.innerHTML = `<div class="empty"><b>No runs yet</b><p>Run the exporter against a Pulsing run.</p></div>`;
      return;
    }
    root.innerHTML = state.runs
      .map((run) => {
        const selected = state.run && run.run_id === state.run.run_id ? " selected" : "";
        const failed = run.verdict && run.verdict !== "clean";
        const score =
          run.score_passed !== null && run.score_total !== null
            ? `${run.score_passed}/${run.score_total}`
            : "—";
        return `
          <button class="run-card${selected}" data-run="${esc(run.run_id)}" type="button">
            <div class="run-top">
              <b>${esc(run.run_id)}</b>
              <span class="verdict${failed ? " fail" : ""}">${esc(run.verdict || "unknown")}</span>
            </div>
            <span class="run-task">${esc(run.task || "")}</span>
            <div class="run-meta">
              <span>${esc(score)}</span>
              <span>${esc(fmtWall(run.wall_seconds))}</span>
              <span>${run.agent_count ?? 0} agents</span>
              <span>${run.step_count ?? 0} steps</span>
            </div>
          </button>`;
      })
      .join("");
    $$(".run-card", root).forEach((button) => {
      button.addEventListener("click", () => {
        const run = state.runs.find((item) => item.run_id === button.dataset.run);
        if (run) selectRun(run);
      });
    });
  }

  function renderAgents() {
    const root = $("#agents");
    $("#agentCount").textContent = state.agents.length;
    if (!state.agents.length) {
      root.innerHTML = `<div class="empty"><b>No agent sessions</b><p>This run has no agent_sessions rows.</p></div>`;
      return;
    }
    root.innerHTML = state.agents
      .map((agent) => {
        const selected = state.agent && agent.session_id === state.agent.session_id ? " selected" : "";
        const dot = statusClass(agent.session_status);
        return `
          <button class="agent-row${selected}" data-agent="${esc(agent.session_id)}" type="button">
            <span class="agent-dot ${dot}"></span>
            <span class="agent-name">
              <b>${esc(agent.agent_role || agent.session_id)}</b>
              <span>${esc(agent.session_id)} · ${esc(agent.session_status || "unknown")}</span>
            </span>
            <span class="agent-stats">
              <b>${agent.tool_calls ?? 0} tools · ${agent.step_count ?? 0} steps</b>
              <span>${esc(fmtTokens(agent.tokens_input))} / ${esc(fmtTokens(agent.tokens_output))}</span>
            </span>
          </button>`;
      })
      .join("");
    $$(".agent-row", root).forEach((button) => {
      button.addEventListener("click", () => {
        const agent = state.agents.find((item) => item.session_id === button.dataset.agent);
        if (agent) selectAgent(agent);
      });
    });
  }

  function renderSummary() {
    const root = $("#summary");
    if (!state.run) {
      root.innerHTML = `
        <div class="summary-empty">
          <span class="micro">TRAJECTORY</span>
          <h1>Select a run</h1>
          <p>Every step is read from <code>pulsing_meta.pulsing_step</code>.</p>
        </div>`;
      return;
    }
    const run = state.run;
    const agent = state.agent;
    const failed = run.verdict && run.verdict !== "clean";
    const score =
      run.score_passed !== null && run.score_total !== null
        ? `${run.score_passed}/${run.score_total}`
        : "—";
    const agentTitle = agent ? agent.agent_role || agent.session_id : "Select an agent";
    const agentSub = agent
      ? `${agent.session_id} · ${agent.model_name || "model"} · ${agent.session_status}`
      : "Pick an agent on the left to open its trajectory.";
    root.innerHTML = `
      <div class="summary-top">
        <div class="summary-title">
          <span class="micro">RUN · ${esc(run.task || "")}</span>
          <h1>${esc(run.run_id)}</h1>
          <p>${esc(agentTitle)} <span style="color:var(--faint)">· ${esc(agentSub)}</span></p>
        </div>
        <span class="verdict${failed ? " fail" : ""} summary-badge">${esc(run.verdict || "unknown")}</span>
      </div>
      <div class="summary-stats">
        <div><span>SCORE</span><b>${esc(score)}</b></div>
        <div><span>WALL</span><b>${esc(fmtWall(run.wall_seconds))}</b></div>
        <div><span>AGENT·S</span><b>${esc(fmtWall(run.agent_seconds))}</b></div>
        <div><span>AGENTS</span><b>${run.agent_count ?? 0}</b></div>
        <div><span>STEPS</span><b>${run.step_count ?? 0}</b></div>
        ${
          agent
            ? `<div><span>TOOLS</span><b>${agent.tool_calls ?? 0}</b></div>
               <div><span>TOKENS</span><b>${esc(fmtTokens(agent.tokens_input))}<em> / ${esc(fmtTokens(agent.tokens_output))}</em></b></div>`
            : ""
        }
      </div>`;
  }

  function matches(step) {
    if (state.filter === "tools" && !(step.tool_call_count > 0)) return false;
    if (state.filter === "messages" && !(step.message || step.reasoning_content)) return false;
    if (!state.query) return true;
    const haystack = [
      step.message,
      step.reasoning_content,
      step.tool_names,
      pretty(step.tool_calls),
      pretty(step.observation),
    ]
      .join("\n")
      .toLowerCase();
    return haystack.includes(state.query.toLowerCase());
  }

  function toolsHtml(step) {
    const calls = asJson(step.tool_calls);
    if (!Array.isArray(calls) || !calls.length) return "";
    return `
      <details class="fold">
        <summary>${calls.length} tool calls</summary>
        ${calls
          .map((call) => {
            const name = call.function_name || call.name || "tool";
            const args = call.arguments ?? call.args ?? call.input ?? {};
            return `
              <div class="tool">
                <div class="tool-name">${esc(name)} <span>${esc(call.tool_call_id || "")}</span></div>
                <pre>${esc(pretty(args))}</pre>
              </div>`;
          })
          .join("")}
      </details>`;
  }

  function observationHtml(step) {
    const obs = asJson(step.observation);
    if (!obs) return "";
    const results = Array.isArray(obs.results) ? obs.results : [];
    if (!results.length && typeof obs === "string") {
      return `<details class="fold"><summary>Observation</summary><div class="obs"><pre>${esc(obs)}</pre></div></details>`;
    }
    if (!results.length) return "";
    return `
      <details class="fold">
        <summary>Observation · ${results.length} result${results.length === 1 ? "" : "s"}</summary>
        ${results
          .map(
            (result) => `
              <div class="obs">
                <div class="tool-name">${esc(result.source_call_id || "result")}</div>
                <pre>${esc(pretty(result.content ?? result.output ?? ""))}</pre>
              </div>`
          )
          .join("")}
      </details>`;
  }

  function stepHtml(step) {
    const message = step.message || "";
    const reasoning = step.reasoning_content || "";
    const error = /^\[error\]/.test(message) && !step.tool_call_count;
    const tokenText =
      step.prompt_tokens !== null && step.prompt_tokens !== undefined
        ? `${fmtTokens(step.prompt_tokens)} in / ${fmtTokens(step.completion_tokens)} out`
        : "no turn.completed";
    return `
      <article class="step${error ? " error" : ""}">
        <div class="step-rail"><span class="step-dot"></span></div>
        <div class="step-body">
          <div class="step-head">
            <b>STEP ${step.step_id}</b>
            <span class="src">${esc(step.source || "agent")}</span>
            <span class="step-meta">${step.tool_call_count ?? 0} tools · ${esc(tokenText)}</span>
          </div>
          <div class="step-content">
            ${message ? `<pre class="text">${esc(message)}</pre>` : ""}
            ${
              reasoning
                ? `<details class="fold"><summary>Reasoning</summary><pre class="text reasoning">${esc(reasoning)}</pre></details>`
                : ""
            }
            ${toolsHtml(step)}
            ${observationHtml(step)}
            ${
              step.payload_rest
                ? `<details class="fold"><summary>Stored payload_rest</summary><pre>${esc(pretty(step.payload_rest))}</pre></details>`
                : ""
            }
          </div>
        </div>
      </article>`;
  }

  function renderSteps() {
    const root = $("#steps");
    const visible = state.steps.filter(matches);
    const toolTotal = state.steps.reduce((sum, step) => sum + (Number(step.tool_call_count) || 0), 0);
    $("#stepCount").textContent = `${visible.length} / ${state.steps.length} steps · ${toolTotal} tools`;
    if (!state.steps.length) {
      root.innerHTML = `<div class="empty"><span class="micro">NO TRAJECTORY</span><b>No steps stored for this session.</b><p>pulsing_step is empty for this run/session.</p></div>`;
      return;
    }
    if (!visible.length) {
      root.innerHTML = `<div class="empty"><span class="micro">FILTERED</span><b>No step matches the current filter.</b><p>Clear the search or switch back to All.</p></div>`;
      return;
    }
    root.innerHTML = visible.map(stepHtml).join("");
  }

  const pctScore = (run) => {
    const passed = Number(run.score_passed);
    const total = Number(run.score_total);
    return Number.isFinite(passed) && Number.isFinite(total) && total > 0
      ? (passed / total) * 100
      : null;
  };
  const fmtPct = (value) => (value === null ? "—" : `${value.toFixed(1)}%`);
  const cmpDelta = (a, b, { lowerBetter = false, unit = "", pct = false, neutral = false } = {}) => {
    if (
      a === null || a === undefined || b === null || b === undefined ||
      !Number.isFinite(Number(a)) || !Number.isFinite(Number(b))
    ) {
      return `<span class="cmp-delta">—</span>`;
    }
    const av = Number(a);
    const bv = Number(b);
    const d = bv - av;
    if (Math.abs(d) < 1e-9) return `<span class="cmp-delta same">same</span>`;
    const cls = neutral ? "same" : (lowerBetter ? d < 0 : d > 0) ? "up" : "down";
    let text;
    if (pct) {
      const base = av === 0 ? null : (d / av) * 100;
      text = base === null
        ? `${d > 0 ? "+" : ""}${d.toFixed(1)}${unit}`
        : `${d > 0 ? "+" : ""}${base.toFixed(1)}%`;
    } else {
      text = `${d > 0 ? "+" : ""}${d.toFixed(unit === "pp" ? 1 : 0)}${unit}`;
    }
    return `<span class="cmp-delta ${cls}">${text}</span>`;
  };
  const cmpPp = (a, b) => {
    const av = pctScore(a);
    const bv = pctScore(b);
    if (av === null || bv === null) return `<span class="cmp-delta">—</span>`;
    const d = bv - av;
    if (Math.abs(d) < 1e-9) return `<span class="cmp-delta same">same</span>`;
    return `<span class="cmp-delta ${d > 0 ? "up" : "down"}">${d > 0 ? "+" : ""}${d.toFixed(1)}pp</span>`;
  };
  const verdictHtml = (run) => {
    const failed = run.verdict && run.verdict !== "clean";
    return `<span class="verdict${failed ? " fail" : ""}">${esc(run.verdict || "unknown")}</span>`;
  };

  async function getAgents(runId) {
    if (state.mode === "snapshot") {
      return (state.snapshot?.agents || {})[runId] || [];
    }
    if (state.agentCache.has(runId)) return state.agentCache.get(runId);
    try {
      const data = await get(`/api/runs/${encodeURIComponent(runId)}/agents`);
      const agents = data.agents || [];
      state.agentCache.set(runId, agents);
      return agents;
    } catch (error) {
      if (state.snapshot) return (state.snapshot.agents || {})[runId] || [];
      throw error;
    }
  }

  function populateCompare() {
    const options = state.runs
      .map((run) => `<option value="${esc(run.run_id)}">${esc(run.run_id)} · ${esc(run.task || "")}</option>`)
      .join("");
    const a = $("#runA");
    const b = $("#runB");
    const previousA = a.value;
    const previousB = b.value;
    a.innerHTML = options;
    b.innerHTML = options;
    if (previousA && state.runs.some((run) => run.run_id === previousA)) a.value = previousA;
    if (previousB && state.runs.some((run) => run.run_id === previousB)) b.value = previousB;
  }

  function setCompare(active) {
    state.compare.active = active;
    $("#btnCompare").classList.toggle("active", active);
    $("#summary").hidden = active;
    $("#toolbar").hidden = active;
    $("#steps").hidden = active;
    $("#compare").hidden = !active;
    const agentsPanel = document.querySelector(".agents-panel");
    const runsPanel = document.querySelector(".runs-panel");
    if (agentsPanel) agentsPanel.hidden = active;
    if (runsPanel) runsPanel.classList.toggle("compare-mode", active);
    const url = new URL(location.href);
    if (active) url.searchParams.set("compare", "1");
    else url.searchParams.delete("compare");
    history.replaceState(null, "", url);
    if (!active) {
      renderSummary();
      renderSteps();
      return;
    }
    populateCompare();
    const current = state.run ? state.run.run_id : null;
    const aId = (state.compare.a && state.runs.some((r) => r.run_id === state.compare.a.run_id))
      ? state.compare.a.run_id
      : current && state.runs.some((r) => r.run_id === current)
        ? current
        : state.runs[0] && state.runs[0].run_id;
    const bId = (state.compare.b && state.runs.some((r) => r.run_id === state.compare.b.run_id))
      ? state.compare.b.run_id
      : state.runs.find((r) => r.run_id !== aId)?.run_id || aId;
    if (aId) $("#runA").value = aId;
    if (bId) $("#runB").value = bId;
    loadCompare();
  }

  async function loadCompare() {
    const aId = $("#runA").value;
    const bId = $("#runB").value;
    const a = state.runs.find((run) => run.run_id === aId);
    const b = state.runs.find((run) => run.run_id === bId);
    const body = $("#compareBody");
    if (!a || !b) {
      body.innerHTML = `<div class="empty"><b>Pick two runs</b><p>There are not enough runs in Doris yet.</p></div>`;
      $("#compareStatus").textContent = "no runs";
      return;
    }
    state.compare.a = a;
    state.compare.b = b;
    const seq = ++state.compare.seq;
    $("#compareStatus").textContent = "loading…";
    try {
      const [agentsA, agentsB] = await Promise.all([getAgents(a.run_id), getAgents(b.run_id)]);
      if (seq !== state.compare.seq) return;
      state.compare.agentsA = agentsA;
      state.compare.agentsB = agentsB;
      renderCompare();
      $("#compareStatus").textContent = `${a.run_id} vs ${b.run_id}`;
    } catch (error) {
      if (seq !== state.compare.seq) return;
      body.innerHTML = `<div class="empty"><b>API error</b><p>${esc(error.message)}</p></div>`;
      $("#compareStatus").textContent = "error";
    }
  }

  function renderCompare() {
    const a = state.compare.a;
    const b = state.compare.b;
    if (!a || !b) return;
    const pctA = pctScore(a);
    const pctB = pctScore(b);
    const row = (label, av, bv, delta) => `
      <div class="cmp-row">
        <span class="cmp-label">${label}</span>
        <span class="cmp-value a">${av}</span>
        <span class="cmp-value b">${bv}</span>
        ${delta}
      </div>`;
    const runHead = (run, cls) => `
      <div class="cmp-run ${cls}">
        <div class="cmp-run-top"><b>${esc(run.run_id)}</b>${verdictHtml(run)}</div>
        <div class="cmp-run-sub">
          <span>${esc(run.task || "")}</span>
          <span>${run.agent_count ?? 0} agents</span>
          <span>${run.step_count ?? 0} steps</span>
        </div>
      </div>`;
    const scoreText = (run) =>
      run.score_passed !== null && run.score_total !== null
        ? `${run.score_passed}/${run.score_total}`
        : "—";
    const rows = [
      row("Task", esc(a.task || "—"), esc(b.task || "—"), `<span class="cmp-delta ${a.task === b.task ? "same" : ""}">${a.task === b.task ? "same" : "different"}</span>`),
      row("Verdict", verdictHtml(a), verdictHtml(b), `<span class="cmp-delta ${a.verdict === b.verdict ? "same" : ""}">${a.verdict === b.verdict ? "same" : "different"}</span>`),
      row("Score", `${scoreText(a)} <small>${fmtPct(pctA)}</small>`, `${scoreText(b)} <small>${fmtPct(pctB)}</small>`, cmpPp(a, b)),
      row("Wall", fmtWall(a.wall_seconds), fmtWall(b.wall_seconds), cmpDelta(a.wall_seconds, b.wall_seconds, { lowerBetter: true, pct: true })),
      row("Agent-seconds", fmtWall(a.agent_seconds), fmtWall(b.agent_seconds), cmpDelta(a.agent_seconds, b.agent_seconds, { lowerBetter: true, pct: true })),
      row("Rounds", a.rounds ?? "—", b.rounds ?? "—", cmpDelta(a.rounds, b.rounds, { neutral: true })),
      row("Agents", a.agent_count ?? 0, b.agent_count ?? 0, cmpDelta(a.agent_count, b.agent_count, { neutral: true })),
      row("Steps", a.step_count ?? 0, b.step_count ?? 0, cmpDelta(a.step_count, b.step_count, { neutral: true })),
      row("Letters", a.letter_count ?? 0, b.letter_count ?? 0, cmpDelta(a.letter_count, b.letter_count, { neutral: true })),
    ].join("");

    const bars = `
      <div class="cmp-bars">
        <div class="cmp-bar-line">
          <span>A</span><b>${esc(a.run_id)}</b>
          <div class="cmp-bar-track"><i style="width:${pctA === null ? 0 : pctA}%"></i></div>
          <em>${fmtPct(pctA)}</em>
        </div>
        <div class="cmp-bar-line b">
          <span>B</span><b>${esc(b.run_id)}</b>
          <div class="cmp-bar-track"><i style="width:${pctB === null ? 0 : pctB}%"></i></div>
          <em>${fmtPct(pctB)}</em>
        </div>
      </div>`;

    const byRole = (list) => {
      const map = new Map();
      for (const agent of list) map.set(agent.agent_role || agent.session_id, agent);
      return map;
    };
    const mapA = byRole(state.compare.agentsA);
    const mapB = byRole(state.compare.agentsB);
    const roles = [...new Set([...mapA.keys(), ...mapB.keys()])].sort((x, y) => {
      const ax = mapA.get(x)?.tool_calls || 0;
      const bx = mapB.get(x)?.tool_calls || 0;
      const ay = mapA.get(y)?.tool_calls || 0;
      const by = mapB.get(y)?.tool_calls || 0;
      return Math.max(bx, by) - Math.max(ax, ay);
    });
    const cell = (agent, cls) => {
      if (!agent) return `<span class="cmp-agent-cell ${cls} cmp-missing">—</span>`;
      return `<span class="cmp-agent-cell ${cls}">${agent.tool_calls ?? 0} tools · ${agent.step_count ?? 0} steps<small>${esc(fmtTokens(agent.tokens_input))} / ${esc(fmtTokens(agent.tokens_output))} · ${esc(agent.session_status || "")}</small></span>`;
    };
    const agentRows = roles.length
      ? roles.map((role) => {
          const aa = mapA.get(role);
          const bb = mapB.get(role);
          return `
            <div class="cmp-agent-row">
              <span class="cmp-agent-role">${esc(role)}</span>
              ${cell(aa, "a")}
              ${cell(bb, "b")}
              ${cmpDelta(aa ? aa.tool_calls : 0, bb ? bb.tool_calls : 0)}
            </div>`;
        }).join("")
      : `<div class="empty"><b>No agent sessions</b><p>Neither run has agent_sessions rows.</p></div>`;

    const agentsBlock = `
      <div>
        <div class="cmp-agents-head">
          <h2>Agents</h2>
          <span>${mapA.size} in A · ${mapB.size} in B · Δ tools</span>
        </div>
        <div class="cmp-agent-table">
          <div class="cmp-agent-row head">
            <span>Agent</span><span>A · tools / steps / tokens</span><span>B · tools / steps / tokens</span><span>Δ</span>
          </div>
          ${agentRows}
        </div>
      </div>`;

    $("#compareBody").innerHTML = `
      <div class="cmp-runs">${runHead(a, "a")}<div class="cmp-vs">vs</div>${runHead(b, "b")}</div>
      ${a.task !== b.task ? `<div class="cmp-note">A and B are different tasks; agent roles may not line up. Compare the run-level metrics first.</div>` : ""}
      ${bars}
      <div class="cmp-table">
        <div class="cmp-row head"><span>Metric</span><span>A</span><span>B</span><span>Δ</span></div>
        ${rows}
      </div>
      ${agentsBlock}`;
  }

  async function selectRun(run) {
    if (state.compare.active) {
      state.compare.a = run;
      if ($("#runA")) $("#runA").value = run.run_id;
      await loadCompare();
      return;
    }
    state.run = run;
    state.agent = null;
    state.agents = [];
    state.steps = [];
    renderRuns();
    renderAgents();
    renderSummary();
    renderSteps();
    const url = new URL(location.href);
    url.searchParams.set("run", run.run_id);
    url.searchParams.delete("session");
    history.replaceState(null, "", url);
    try {
      state.agents = await getAgents(run.run_id);
      renderAgents();
      if (state.agents.length) {
        const preferred = new URL(location.href).searchParams.get("session");
        const agent = state.agents.find((item) => item.session_id === preferred) || state.agents[0];
        await selectAgent(agent);
      }
    } catch (error) {
      $("#agents").innerHTML = `<div class="empty"><b>API error</b><p>${esc(error.message)}</p></div>`;
    }
  }

  async function selectAgent(agent) {
    state.agent = agent;
    state.steps = [];
    renderAgents();
    renderSummary();
    const url = new URL(location.href);
    url.searchParams.set("session", agent.session_id);
    history.replaceState(null, "", url);
    const runId = state.run.run_id;
    const snapshotSteps = () =>
      (state.snapshot?.steps || {})[`${runId}|${agent.session_id}`] || [];
    try {
      if (state.mode === "snapshot") {
        state.steps = snapshotSteps();
        renderSteps();
        return;
      }
      const data = await get(
        `/api/runs/${encodeURIComponent(runId)}/trajectory?session_id=${encodeURIComponent(agent.session_id)}&limit=500`
      );
      state.steps = data.steps || [];
      renderSteps();
    } catch (error) {
      if (state.snapshot) {
        state.steps = snapshotSteps();
        renderSteps();
        return;
      }
      $("#steps").innerHTML = `<div class="empty"><b>API error</b><p>${esc(error.message)}</p></div>`;
    }
  }

  async function useSnapshotData() {
    const snap = await loadSnapshot();
    state.health = snap.health || { counts: {} };
    state.runs = snap.runs || [];
    renderHealth();
    if (!state.runs.length) throw new Error("snapshot has no runs");
  }

  async function load() {
    if (state.loading) return;
    state.loading = true;
    $("#refresh").disabled = true;
    $("#btnCompare").disabled = true;
    $("#btnConnect").disabled = true;
    try {
      state.agentCache.clear();
      if (state.forceSnapshot) {
        await useSnapshotData();
      } else {
        try {
          const health = await get("/api/health");
          state.mode = "api";
          state.health = health;
          renderHealth();
          const data = await get("/api/runs?limit=50");
          state.runs = data.runs || [];
        } catch (apiError) {
          await useSnapshotData();
        }
      }
      renderRuns();
      const params = new URLSearchParams(location.search);
      if (state.compare.active || params.get("compare") === "1") {
        await setCompare(true);
      } else if (state.runs.length) {
        const preferred = params.get("run");
        const run = state.runs.find((item) => item.run_id === preferred) || state.runs[0];
        await selectRun(run);
      } else {
        renderSummary();
        renderSteps();
      }
    } catch (error) {
      $("#health").textContent = state.mode === "snapshot" ? "snapshot error" : "API offline";
      $("#health").classList.add("off");
      $("#storePill").textContent = "offline";
      $("#storeNote").textContent = "connect a pjlab-ws API, or add data/trajectory-snapshot.json";
      $("#steps").innerHTML = `<div class="empty"><span class="micro">NO DATA SOURCE</span><b>${esc(error.message)}</b><p>Use <code>Connect</code> to point at your pjlab-ws API, or place <code>data/trajectory-snapshot.json</code> next to this page.</p></div>`;
    } finally {
      state.loading = false;
      $("#refresh").disabled = false;
      $("#btnCompare").disabled = false;
      $("#btnConnect").disabled = false;
    }
  }


  function openConnect() {
    const modal = $("#connectModal");
    const status = $("#connectStatus");
    $("#apiInput").value = state.apiBase || "http://127.0.0.1:8099";
    status.className = "connect-status";
    status.textContent = state.mode === "snapshot"
      ? "currently using the static snapshot"
      : "currently connected to a live API";
    modal.hidden = false;
    setTimeout(() => $("#apiInput").focus(), 30);
  }

  function closeConnect() {
    $("#connectModal").hidden = true;
  }

  function connectStatus(message, kind = "") {
    const status = $("#connectStatus");
    status.className = "connect-status" + (kind ? " " + kind : "");
    status.textContent = message;
  }

  async function testConnect() {
    const raw = $("#apiInput").value.trim();
    const base = normalizeApi(raw);
    if (!base) {
      connectStatus("Enter an http:// or https:// API URL, for example http://127.0.0.1:8099", "err");
      return;
    }
    connectStatus("testing…");
    const controller = new AbortController();
    const timer = setTimeout(() => controller.abort(), 8000);
    try {
      const response = await fetch(`${base}/api/health`, {
        headers: { Accept: "application/json" },
        signal: controller.signal,
      });
      let data = {};
      try { data = await response.json(); } catch { data = {}; }
      if (!response.ok || !data.ok) {
        throw new Error(data.error || `HTTP ${response.status}`);
      }
      storageSet(STORAGE_KEY, base);
      state.apiBase = base;
      state.forceSnapshot = false;
      connectStatus(`connected · ${data.target || "Doris"} · ${data.counts?.pulsing_step ?? 0} steps`, "ok");
      closeConnect();
      await load();
    } catch (error) {
      const message = error.name === "AbortError" ? "timeout after 8s" : error.message;
      connectStatus(`failed: ${message}`, "err");
    } finally {
      clearTimeout(timer);
    }
  }

  function useSnapshotSource() {
    storageSet(STORAGE_KEY, "");
    state.apiBase = "";
    state.forceSnapshot = true;
    closeConnect();
    load();
  }

  $("#btnConnect").addEventListener("click", openConnect);
  $("#apiClose").addEventListener("click", closeConnect);
  $("#connectBackdrop").addEventListener("click", closeConnect);
  $("#apiTest").addEventListener("click", testConnect);
  $("#apiSnapshot").addEventListener("click", useSnapshotSource);
  $("#apiInput").addEventListener("keydown", (event) => {
    if (event.key === "Enter") testConnect();
  });
  window.addEventListener("keydown", (event) => {
    if (event.key === "Escape" && !$("#connectModal").hidden) closeConnect();
  });
  $("#btnCompare").addEventListener("click", () => {
    if (state.loading) return;
    setCompare(!state.compare.active);
  });
  $("#closeCompare").addEventListener("click", () => setCompare(false));
  $("#runA").addEventListener("change", loadCompare);
  $("#runB").addEventListener("change", loadCompare);
  $("#swapRuns").addEventListener("click", () => {
    const a = $("#runA").value;
    $("#runA").value = $("#runB").value;
    $("#runB").value = a;
    loadCompare();
  });
  $("#refresh").addEventListener("click", load);
  $("#search").addEventListener("input", (event) => {
    state.query = event.target.value.trim();
    renderSteps();
  });
  $$("#filters button").forEach((button) => {
    button.addEventListener("click", () => {
      state.filter = button.dataset.filter;
      $$("#filters button").forEach((item) => item.classList.toggle("active", item === button));
      renderSteps();
    });
  });
  window.addEventListener("keydown", (event) => {
    if (event.key === "/" && event.target.tagName !== "INPUT") {
      event.preventDefault();
      $("#search").focus();
    }
    if (event.key.toLowerCase() === "r" && event.target.tagName !== "INPUT") {
      load();
    }
  });

  load();
})();
