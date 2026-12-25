/* Pulsing · Science scaling demo (ms10 · 1 → 100 agents).
   Data: data/science-scaling.json (metrics + per-problem judge results)
         data/science-answers.json (the 10-idea answers per arm per problem)
   Numbers are the measured 2026-12-17 runs on deepseek-v4.1-flash (vLLM, 8×A800). */
(() => {
  "use strict";

  const $ = (s, r = document) => r.querySelector(s);
  const $$ = (s, r = document) => Array.from(r.querySelectorAll(s));
  const esc = (s) => String(s).replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;");
  const f1 = (v) => (v === null || v === undefined ? "—" : Number(v).toFixed(1));
  const clamp = (v, a, b) => Math.max(a, Math.min(b, v));

  const ARM_ORDER = ["single", "pulsing8", "agensh8", "pulsing100", "pulsing100b"];
  const ARM_SHORT = { single: "单 agent", pulsing8: "pulsing-8", agensh8: "agensh-8", pulsing100: "pulsing-100", pulsing100b: "pulsing-100 补测" };
  const ARM_SHORT_EN = { single: "single", pulsing8: "pulsing-8", agensh8: "agensh-8", pulsing100: "pulsing-100", pulsing100b: "top-up" };
  const ACCENT = "#5b4bff";
  const WARM = "#db3504";

  const state = { data: null, answers: null, armById: {}, problem: null, armL: "single", armR: "pulsing100" };

  const wallText = (a) => {
    if (!a.wall_seconds) return a.id === "pulsing100b" ? "—（补测）" : "—";
    const m = a.wall_seconds / 60;
    const t = m >= 60 ? (m / 60).toFixed(1) + " h" : m.toFixed(1) + " min";
    return a.budget && a.budget !== "—" ? `${t}（${a.budget}）` : t;
  };
  const agentsText = (a) => {
    if (a.id === "pulsing100" || a.id === "pulsing100b") return `${a.workers} workers + ${a.selectors} selectors`;
    if (a.id === "pulsing8") return `${a.workers} workers + 4 sessions`;
    return `${a.agents} agent${a.agents > 1 ? "s" : ""}`;
  };

  /* ------------------------------------------------------------------ stat cards */
  function renderCards() {
    const host = $("#cards");
    host.innerHTML = ARM_ORDER.map((id) => {
      const a = state.armById[id];
      const cls = id === "pulsing100" ? "card best" : id === "agensh8" || id === "pulsing100b" ? "card dim" : "card";
      const sub = id === "single" ? "单 agent · 10 题并行各 1 次调用"
        : id === "pulsing8" ? "8 workers + planner / writer / reviewer / reviser"
        : id === "agensh8" ? "8 workers · Gitea + Mattermost + board"
        : id === "pulsing100" ? "100 位研究者 + 10 位 selector（110 进程）"
        : "同 pulsing-100 · 9 个超时 worker 补测后";
      return `<div class="${cls}">
        <div class="k">${esc(ARM_SHORT_EN[id])}</div>
        <div class="v">${f1(a.summary.rubric)}</div>
        <div class="s">${esc(sub)}</div>
        <div class="m">${esc(agentsText(a))} · ${esc(wallText(a))}</div>
      </div>`;
    }).join("");
  }

  /* ------------------------------------------------------------------ scaling curve */
  function drawCurve() {
    const svg = $("#curveChart");
    const W = 1000, H = 360;
    const pad = { l: 64, r: 120, t: 34, b: 54 };
    const ymin = 35, ymax = 60;
    const xAt = (n) => pad.l + (Math.log10(n) / 2) * (W - pad.l - pad.r);
    const yAt = (v) => pad.t + (1 - (v - ymin) / (ymax - ymin)) * (H - pad.t - pad.b);
    const A = state.armById;
    const P = {
      single: [1, A.single.summary.rubric],
      pulsing8: [8, A.pulsing8.summary.rubric],
      agensh8: [8, A.agensh8.summary.rubric],
      pulsing100: [100, A.pulsing100.summary.rubric],
      pulsing100b: [100, A.pulsing100b.summary.rubric],
    };
    const out = [];

    // grid + y labels
    for (let v = 40; v <= 60; v += 5) {
      out.push(`<line class="grid" x1="${pad.l}" x2="${W - pad.r}" y1="${yAt(v)}" y2="${yAt(v)}"/>`);
      out.push(`<text x="${pad.l - 10}" y="${yAt(v) + 4}" text-anchor="end">${v}</text>`);
    }
    out.push(`<line class="axis" x1="${pad.l}" x2="${W - pad.r}" y1="${H - pad.b}" y2="${H - pad.b}"/>`);

    // x ticks
    [[1, "1 agent"], [8, "8 agents"], [100, "100 agents"]].forEach(([n, lab]) => {
      const x = xAt(n);
      out.push(`<line class="axis" x1="${x}" x2="${x}" y1="${H - pad.b}" y2="${H - pad.b + 6}"/>`);
      out.push(`<text x="${x}" y="${H - pad.b + 24}" text-anchor="middle">${lab}</text>`);
    });
    out.push(`<text x="${(pad.l + W - pad.r) / 2}" y="${H - 10}" text-anchor="middle">agent 数（对数刻度）</text>`);

    // legend (top strip)
    out.push(`<line x1="${pad.l}" x2="${pad.l + 22}" y1="15" y2="15" stroke="${ACCENT}" stroke-width="2.5"/>`);
    out.push(`<text x="${pad.l + 28}" y="19">pulsing 编排（1 → 8 → 100）</text>`);
    out.push(`<circle cx="${pad.l + 228}" cy="15" r="4.5" fill="#fff" stroke="${WARM}" stroke-width="1.8"/>`);
    out.push(`<text x="${pad.l + 238}" y="19">agensh-8</text>`);
    out.push(`<circle cx="${pad.l + 330}" cy="15" r="4.5" fill="#fff" stroke="${ACCENT}" stroke-width="1.8"/>`);
    out.push(`<text x="${pad.l + 340}" y="19">pulsing-100 补测（top-up）</text>`);

    // pulsing line
    const line = ["single", "pulsing8", "pulsing100"].map((k) => `${xAt(P[k][0])},${yAt(P[k][1])}`).join(" ");
    out.push(`<polyline points="${line}" fill="none" stroke="${ACCENT}" stroke-width="2.5" stroke-linejoin="round"/>`);

    // pulsing dots + value labels
    const dot = (k, r, fill, stroke) =>
      `<circle cx="${xAt(P[k][0])}" cy="${yAt(P[k][1])}" r="${r}" fill="${fill}"${stroke ? ` stroke="${stroke}" stroke-width="1.8"` : ""}/>`;
    out.push(dot("single", 6, ACCENT, null));
    out.push(`<text class="val" x="${xAt(1)}" y="${yAt(P.single[1]) - 14}" text-anchor="middle">${f1(P.single[1])}</text>`);
    out.push(dot("pulsing8", 6, ACCENT, null));
    out.push(`<text class="val" x="${xAt(8)}" y="${yAt(P.pulsing8[1]) - 14}" text-anchor="middle">${f1(P.pulsing8[1])}</text>`);
    out.push(dot("pulsing100", 7, ACCENT, null));
    out.push(`<text class="val" x="${xAt(100)}" y="${yAt(P.pulsing100[1]) - 16}" text-anchor="middle">${f1(P.pulsing100[1])}</text>`);

    // agensh-8 hollow dot
    out.push(dot("agensh8", 5, "#fff", WARM));
    out.push(`<text x="${xAt(8) + 12}" y="${yAt(41.5)}" text-anchor="start">agensh-8 ${f1(P.agensh8[1])}</text>`);
    // top-up hollow dot
    out.push(dot("pulsing100b", 5, "#fff", ACCENT));
    out.push(`<text x="${xAt(100) + 12}" y="${yAt(P.pulsing100b[1]) + 4}" text-anchor="start">补测 ${f1(P.pulsing100b[1])}</text>`);

    // annotations
    out.push(`<text class="lbl-strong" x="${xAt(8)}" y="${H - pad.b - 14}" text-anchor="middle">8 个 agent：没有收益（${f1(P.pulsing8[1])} / ${f1(P.agensh8[1])}）</text>`);
    out.push(`<text class="lbl-strong" x="${xAt(100)}" y="${H - pad.b - 58}" text-anchor="end">+${f1(P.pulsing100[1] - P.single[1])} vs 单 agent（p = 0.005）</text>`);
    out.push(`<text class="lbl-note" x="${xAt(100)}" y="${H - pad.b - 42}" text-anchor="end">110 个 agent 进程 · 19.8 min</text>`);

    svg.innerHTML = out.join("");
  }

  /* ------------------------------------------------------------------ breakdown table */
  function bar(v, cls) {
    const w = clamp(Number(v) || 0, 0, 100);
    return `<div class="bar ${cls || ""}"><i style="width:${w}%"></i></div>`;
  }

  function renderMetrics() {
    const cols = [
      ["rubric 分", "rubric", ""],
      ["重发现", "rediscovery", "#5b4bff"],
      ["开放式覆盖", "open", ""],
      ["单条质量", "idea_quality", ""],
      ["可行性", "feasible", ""],
    ];
    let html = "<thead><tr><th>臂</th><th>agents</th>";
    cols.forEach((c) => { html += `<th>${c[0]}</th>`; });
    html += "<th>墙钟</th><th>节点 full / partial / parallel / none</th></tr></thead><tbody>";
    ARM_ORDER.forEach((id) => {
      const a = state.armById[id];
      const s = a.summary;
      const best = id === "pulsing100" ? ' class="arm-best"' : "";
      const barCls = id === "single" ? "ink" : id === "agensh8" ? "warm" : "";
      html += `<tr${best}><td class="armname">${esc(ARM_SHORT[id])}<small>${esc(a.en)}</small></td>`;
      html += `<td class="num">${a.agents}</td>`;
      cols.forEach((c) => {
        const v = s[c[1]];
        html += `<td class="num${c[1] === "rubric" ? " strong" : ""}">${f1(v)}${bar(v, barCls)}</td>`;
      });
      html += `<td class="num">${esc(wallText(a))}</td>`;
      const n = s.nodes;
      html += `<td class="num">${n.target_full} / ${n.target_partial} / ${n.parallel} / ${n.none}</td></tr>`;
    });
    html += "</tbody>";
    $("#metricsTable").innerHTML = html;
  }

  /* ------------------------------------------------------------------ per-problem heatmap */
  function renderHeat() {
    let html = '<thead><tr><th>题目</th>';
    ARM_ORDER.forEach((id) => { html += `<th>${ARM_SHORT_EN[id]}</th>`; });
    html += "</tr></thead><tbody>";
    state.data.problems.forEach((p) => {
      const pid = p.id;
      html += `<tr data-pid="${esc(pid)}"><td class="pname"><button type="button" data-pid="${esc(pid)}">${esc(pid)}</button></td>`;
      const scores = ARM_ORDER.map((id) => state.armById[id].per_problem[pid].score);
      const mx = Math.max(...scores);
      ARM_ORDER.forEach((id, i) => {
        const sc = scores[i];
        const a = clamp((sc - 25) / 60, 0.06, 0.72).toFixed(2);
        const nodes = state.armById[id].per_problem[pid].nodes || {};
        const tip = Object.entries(nodes).map(([k, v]) => `${k} ${v}`).join(" · ");
        html += `<td class="cell"><button type="button" data-pid="${esc(pid)}" title="${esc(tip)}" style="--a:${a}"${sc === mx ? ' class="best"' : ""}>${f1(sc)}</button></td>`;
      });
      html += "</tr>";
    });
    html += "</tbody>";
    $("#heatTable").innerHTML = html;
    $$("#heatTable button[data-pid]").forEach((b) => {
      b.addEventListener("click", () => selectProblem(b.dataset.pid, true));
    });
  }

  /* ------------------------------------------------------------------ 100-agent flow + facts */
  function renderHow() {
    const steps = [
      ["01 · 题目", "10 道开放科研题", "物质科学 ms10：每题 1 个研究问题 + 文献截止日期"],
      ["02 · 研究者 ×100", "每位独立提 3 条", "每题 10 位独立 researcher 进程；各 1 次模型调用，无工具"],
      ["03 · 候选池", "30 条 / 题", "同一题 10 位研究者的候选汇总（共 ~300 条）"],
      ["04 · selector ×10", "每题 1 位", "从 30 条中挑选 / 整合出恰好 10 条互异 idea"],
      ["05 · 产出", "10 条 idea / 题", "同一 rubric（LLM judge, temp 0）判分"],
    ];
    const flow = [];
    steps.forEach((s, i) => {
      flow.push(`<div class="step"><div class="n">${esc(s[0])}</div><b>${esc(s[1])}</b><small>${esc(s[2])}</small></div>`);
      if (i < steps.length - 1) flow.push('<span class="arr" aria-hidden="true">→</span>');
    });
    $("#flow").innerHTML = flow.join("");

    const p = state.armById.pulsing100;
    const facts = [
      `<b>110 个 agent 进程</b>：100 个独立 worker + 10 个 selector，每个 worker 只发 1 次模型调用（100/100 个 worker 的调用数 = 1）`,
      `<b>池并发 25</b>（进程级，100 个 worker 分 ~4 波）；vLLM 日志峰值 Running 27、Waiting 0（从未排队）`,
      `<b>墙钟 19.8 min</b>：phase 1（100 workers）${(p.phase1_seconds / 60).toFixed(1)} min + phase 2（10 selectors）${(p.phase2_seconds / 60).toFixed(1)} min（10 题全程）`,
      `<b>91/100 worker 首轮交卷</b>（9 个因首次生成超过 300s 运行上限空手）；600s 上限补测后 98/100`,
      `<b>+9.3 分</b> vs 单 agent（44.7 → 54.0，p = 0.005）；补测版 52.8，与 54.0 差异在 judge 重打分噪声内（均值差 1.25）`,
    ];
    $("#facts").innerHTML = facts.map((f) => `<li>${f}</li>`).join("");
  }

  /* ------------------------------------------------------------------ answers viewer */
  function mdToHtml(text) {
    const lines = String(text || "").split(/\r?\n/);
    const out = [];
    let para = [];
    const inline = (s) => esc(s)
      .replace(/\*\*(.+?)\*\*/g, "<strong>$1</strong>")
      .replace(/`([^`]+)`/g, "<code>$1</code>");
    const flush = () => {
      if (para.length) { out.push("<p>" + para.map(inline).join("<br>") + "</p>"); para = []; }
    };
    for (const raw of lines) {
      const line = raw.trim();
      if (!line) { flush(); continue; }
      if (/^[-*_]{3,}$/.test(line)) { flush(); out.push("<hr>"); continue; }
      let m;
      if ((m = line.match(/^(#{1,6})\s+(.*)$/))) {
        flush();
        const lvl = clamp(m[1].length + 2, 3, 6);
        out.push(`<h${lvl}>${inline(m[2])}</h${lvl}>`);
        continue;
      }
      if ((m = line.match(/^[-*•]\s+(.*)$/))) { flush(); out.push(`<div class="li">• ${inline(m[1])}</div>`); continue; }
      if ((m = line.match(/^(\d+)[\.、)]\s+(.*)$/))) { flush(); out.push(`<div class="li">${m[1]}. ${inline(m[2])}</div>`); continue; }
      para.push(line);
    }
    flush();
    return out.join("");
  }

  function renderArmSelects() {
    const mk = (sel) => {
      sel.innerHTML = ARM_ORDER.map((id) => {
        const a = state.armById[id];
        return `<option value="${id}">${esc(a.label)} · ${f1(a.summary.rubric)}</option>`;
      }).join("");
    };
    mk($("#armL"));
    mk($("#armR"));
    $("#armL").value = state.armL;
    $("#armR").value = state.armR;
    $("#armL").addEventListener("change", (e) => { state.armL = e.target.value; renderCols(); });
    $("#armR").addEventListener("change", (e) => { state.armR = e.target.value; renderCols(); });
  }

  function renderProblems() {
    // order the chips by gain (pulsing-100 − single) so the clearest examples come first
    const gain = (pid) => state.armById.pulsing100.per_problem[pid].score - state.armById.single.per_problem[pid].score;
    const sorted = [...state.data.problems].sort((a, b) => gain(b.id) - gain(a.id));
    $("#ansProblems").innerHTML = sorted.map((p) =>
      `<button type="button" data-pid="${esc(p.id)}" title="+${f1(gain(p.id))} vs 单 agent">${esc(p.id)}</button>`).join("");
    $$("#ansProblems button").forEach((b) => {
      b.addEventListener("click", () => selectProblem(b.dataset.pid, false));
    });
  }

  const stClass = (st) => (st === "target_full" ? "full" : st === "target_partial" || st === "parallel" ? "partial" : "none");

  function renderCol(side, armId) {
    const a = state.armById[armId];
    const pid = state.problem;
    const pp = a.per_problem[pid];
    const chips = Object.entries(pp.nodes || {}).map(([k, v]) => `<span class="chip ${stClass(v)}">${esc(k)} ${esc(v)}</span>`).join("");
    $("#head" + side).innerHTML =
      `<span class="t">${esc(a.label)}</span><span class="score">${f1(pp.score)}</span>` +
      `<div class="m">重发现 ${f1(pp.rediscovery)} · 开放覆盖 ${f1(pp.open)} · 单条质量 ${f1(pp.idea_quality)} · 可行性 ${f1(pp.feasible)}<br>${chips}</div>`;
    const body = $("#body" + side);
    const txt = (state.answers[armId] || {})[pid] || "";
    body.innerHTML = mdToHtml(txt);
    body.scrollTop = 0;
  }

  function renderCols() {
    const p = state.data.problems.find((x) => x.id === state.problem);
    $("#qbox").innerHTML = `<div class="meta">题目 · <b>${esc(p.id)}</b> · 文献截止 ${esc(p.cutoff)}</div><div>${esc(p.question)}</div>`;
    renderCol("L", state.armL);
    renderCol("R", state.armR);
  }

  function selectProblem(pid, scroll) {
    if (!pid) return;
    state.problem = pid;
    $$("#ansProblems button").forEach((b) => b.classList.toggle("on", b.dataset.pid === pid));
    $$("#heatTable tr").forEach((tr) => tr.classList.toggle("sel", tr.dataset.pid === pid));
    const lp = $("#livePid");
    if (lp) lp.textContent = pid;
    renderCols();
    if (scroll) $("#answers").scrollIntoView({ behavior: "smooth", block: "start" });
  }

  /* ------------------------------------------------------------------ LIVE run (real calls to 178 DeepSeek via the local demo proxy) */
  const liveState = { running: false, ctrl: null, base: null, cancelling: false, releasing: false, cancelled: false };

  // an https page (GitHub Pages) cannot call the http demo hosts (mixed content), so it only tries its own origin
  const isHttpsPage = location.protocol === "https:";
  async function probeLiveBase(base, timeoutMs) {
    try {
      const ctrl = new AbortController();
      const timer = setTimeout(() => ctrl.abort(), timeoutMs);
      const r = await fetch(base + "/v1/models", { cache: "no-store", signal: ctrl.signal });
      clearTimeout(timer);
      if (r.ok) {
        const j = await r.json();
        if (j && Array.isArray(j.data)) return "ok";
      }
      return "no";
    } catch (e) {
      return e && e.name === "AbortError" ? "timeout" : "no";
    }
  }
  async function resolveLiveBase() {
    const cands = [];
    if (/^https?:$/.test(location.protocol)) cands.push(location.origin);
    if (!isHttpsPage) {
      cands.push("http://127.0.0.1:8103");
      cands.push("http://10.140.66.178:8103");
    }
    for (const base of cands) {
      const res = await probeLiveBase(base, 4000);
      if (res === "ok") return base;
      // this page is itself served over http: the demo host may just be busy — try the POST there anyway
      if (res === "timeout" && base === location.origin) return base;
    }
    return null;
  }

  function setLiveBadge(kind, text) {
    const b = $("#liveBadge");
    if (!b) return;
    b.className = "live-badge" + (kind ? " " + kind : "");
    b.textContent = text;
  }

  // the 实跑 button shows a spinner while the server is still winding the previous fan-out down
  function setLiveStartBusy(on) {
    const b = $("#liveStart");
    if (!b) return;
    b.disabled = on;
    b.innerHTML = on ? '<i class="spin" aria-hidden="true"></i> 等模型释放…' : "▶ 实跑";
  }

  async function waitLiveRelease(base, t0) {
    // a cancel stops the research streams at once; the server's run ends a moment later (the model drops
    // the closed streams). Until then a new run would queue behind it, so 实跑 stays disabled.
    const end = performance.now() + 90000;
    while (performance.now() < end) {
      let st = null;
      try {
        st = await fetch((base || "") + "/v1/live-run/status", { cache: "no-store" }).then((r) => (r.ok ? r.json() : null));
      } catch (e) { /* keep polling */ }
      if (!st || !(st.active > 0)) break;
      $("#liveStatus").textContent = `取消中… 模型还在停：已返回 ${st.done || 0} / ${st.n || "?"} · 已用 ${((performance.now() - t0) / 1000).toFixed(1)} s`;
      await new Promise((r) => setTimeout(r, 600));
    }
    setLiveBadge("", "已取消");
    $("#liveStatus").textContent = `已取消 · 已用 ${((performance.now() - t0) / 1000).toFixed(1)} s`;
  }

  function syncLiveLabels() {
    const pidEl = $("#livePid");
    if (pidEl && state.problem) pidEl.textContent = state.problem;
    const agEl = $("#liveAgents");
    const nEl = $("#liveN");
    if (agEl && nEl) agEl.textContent = String(Math.min(100, Math.max(1, parseInt(nEl.value, 10) || 10)));
  }

  function paintTraceSel(ui) {
    if (!ui.trace) return;
    ui.cells.forEach((c, idx) => c.classList.toggle("sel", ui.trace.view === idx + 1));
  }

  function paintTrace(ui) {
    const tr = ui.trace;
    const what = $("#ltWhat"), meta = $("#ltMeta"), promptEl = $("#ltPrompt"), out = $("#ltOut");
    if (!tr || !what || !out) return;
    if (tr.view === 0) {
      what.textContent = "点上方任一格查看该研究者的轨迹";
      meta.textContent = "";
      promptEl.hidden = true;
      out.textContent = "";
      return;
    }
    if (tr.view === -1) {
      what.textContent = "selector（汇总研究者）";
      meta.textContent = tr.selText ? (tr.selText.length + " 字符") : "等待候选…";
      promptEl.hidden = true;
      out.textContent = tr.selText || "…";
      out.scrollTop = out.scrollHeight;
      return;
    }
    const i = tr.view;
    const cell = ui.cells[i - 1];
    const done = cell && cell.classList.contains("ok");
    const err = cell && cell.classList.contains("err");
    const txt = tr.texts[i] || "";
    what.textContent = `研究者 #${i}`;
    meta.textContent = `${done ? "完成" : err ? "失败" : "生成中…"} · ${txt.length} 字符`;
    promptEl.hidden = false;
    promptEl.textContent = (tr.prompt || "").replace("{i}", String(i));
    out.textContent = txt || "…";
    out.scrollTop = out.scrollHeight;
  }

  function applyLiveEvent(e, ui) {
    const st = $("#liveStatus");
    if (e.event === "phase") {
      if (e.phase === "researchers") {
        ui.phaseText = `研究者并行中：0 / ${ui.n} 已返回`;
        if (e.prompt && ui.trace) ui.trace.prompt = e.prompt;
      } else if (e.phase === "selector") {
        ui.inSelector = true;
        $("#liveBar").style.width = "82%";
        ui.phaseText = `selector 正在从 ${ui.usable} 位研究者的候选中选出 10 条 …`;
        if (ui.trace) { ui.trace.view = -1; ui.trace.selText = ""; paintTraceSel(ui); paintTrace(ui); }
      }
    } else if (e.event === "tick") {
      // heartbeat from the demo server: keeps the progress line moving while the model works
      if (!ui.finished && !ui.inSelector) {
        ui.done = Math.max(ui.done, e.done || 0);
        ui.phaseText = `研究者并行中：${ui.done} / ${ui.n} 已返回 · 等待 ${e.elapsed} s`;
      }
    } else if (e.event === "delta") {
      if (ui.trace) {
        ui.trace.texts[e.i] = (ui.trace.texts[e.i] || "") + (e.text || "");
        if (ui.trace.view === e.i) paintTrace(ui);
      }
    } else if (e.event === "worker") {
      const cell = ui.cells[e.i - 1];
      if (cell) cell.className = "live-cell " + (e.ok ? "ok" : "err") + (ui.trace && ui.trace.view === e.i ? " sel" : "");
      ui.done += 1;
      $("#liveBar").style.width = (70 * ui.done / ui.n).toFixed(1) + "%";
      ui.phaseText = `研究者已返回 ${ui.done} / ${ui.n}（最近一位 ${e.seconds}s${e.ok ? "" : " · 失败"}）`;
      if (ui.trace) {
        if (e.content) ui.trace.texts[e.i] = e.content;
        if (ui.trace.view === e.i) paintTrace(ui);
      }
    } else if (e.event === "candidates") {
      ui.usable = e.usable;
      ui.phaseText = `候选齐了：${e.usable} / ${ui.n} 位研究者有产出 → 进入 selector`;
    } else if (e.event === "selector_delta") {
      if (ui.trace) {
        ui.trace.selText = (ui.trace.selText || "") + (e.text || "");
        if (ui.trace.view === -1) paintTrace(ui);
      }
    } else if (e.event === "result") {
      ui.finished = true;
      $("#liveBar").style.width = "100%";
      const cnt = ((e.content || "").match(/^#{2,4}\s*Idea\s+\d+/gim) || []).length;
      $("#liveCount").textContent = String(cnt);
      $("#liveElapsed").textContent = `${e.total_seconds} s`;
      $("#liveBody").innerHTML = mdToHtml(e.content || "");
      $("#liveResult").hidden = false;
      st.textContent = `完成：${ui.done} / ${ui.n} 位研究者 · selector ${e.seconds}s → ${cnt} 条 idea · 总用时 ${e.total_seconds} s`;
      setLiveBadge("done", "已完成");
      if (ui.trace) {
        ui.trace.selText = e.content || ui.trace.selText || "";
        if (ui.trace.view === -1) paintTrace(ui);
      }
    } else if (e.event === "error") {
      const box = $("#liveErr");
      box.hidden = false;
      box.textContent = "实跑出错：" + e.message;
    } else if (e.event === "done") {
      if (!ui.finished) {
        st.textContent = `完成 · 总用时 ${e.total_seconds} s`;
        setLiveBadge("done", "已完成");
      }
    }
    if (typeof ui.paint === "function") ui.paint();
  }

  async function startLive() {
    if (liveState.running || liveState.releasing) return;
    liveState.cancelling = false;
    const pid = state.problem;
    const p = state.data.problems.find((x) => x.id === pid);
    let n = parseInt($("#liveN").value, 10);
    if (!Number.isFinite(n) || n < 1) n = 10;
    n = Math.min(100, n);
    $("#liveN").value = String(n);
    liveState.running = true;
    liveState.ctrl = new AbortController();
    $("#liveStart").disabled = true;
    $("#liveCancel").hidden = false;
    $("#liveCancel").disabled = false;
    $("#liveCancel").textContent = "■ 取消";
    $("#liveResult").hidden = true;
    $("#liveErr").hidden = true;
    $("#liveBody").innerHTML = "";
    $("#liveCount").textContent = "0";
    $("#liveElapsed").textContent = "—";
    const grid = $("#liveGrid");
    grid.innerHTML = Array.from({ length: n }, (_, k) =>
      `<button type="button" class="live-cell" title="研究者 #${k + 1}"></button>`).join("");
    const cells = Array.from(grid.children);
    $("#liveBar").style.width = "0%";
    setLiveBadge("run", "运行中");
    const t0 = performance.now();
    const ui = {
      n, t0, cells, done: 0, usable: 0, finished: false,
      phaseText: `正在连接 178 的 deepseek-v4.1-flash · 题 ${pid} · ${n} 位研究者 …`,
      trace: { texts: new Array(n + 1).fill(""), selText: "", view: 0, prompt: "" },
    };
    cells.forEach((c, idx) => c.addEventListener("click", () => {
      ui.trace.view = idx + 1;
      paintTraceSel(ui);
      paintTrace(ui);
    }));
    paintTraceSel(ui);
    paintTrace(ui);
    ui.paint = () => {
      if (ui.finished) return;
      const sec = ((performance.now() - t0) / 1000).toFixed(1);
      $("#liveStatus").textContent = `${ui.phaseText} · 已用 ${sec} s`;
    };
    ui.paint();
    const timer = setInterval(ui.paint, 250);
    let base = null;
    try {
      base = await resolveLiveBase();
      liveState.base = base;
      if (!base) {
        throw new Error("未找到演示服务（127.0.0.1:8103 与 10.140.66.178:8103 均不可达）。注意：GitHub Pages 的 https 页面无法调用 http 演示服务；要实跑请打开 http://10.140.66.178:8103/science.html 或本机 8103 / 8100 / 8101 的页面。");
      }
      const resp = await fetch(base + "/v1/live-run", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        signal: liveState.ctrl.signal,
        body: JSON.stringify({ problem_id: pid, problem_text: p.question, cutoff: p.cutoff, n, model: "deepseek-v4.1-flash" }),
      });
      if (!resp.ok) throw new Error("live-run HTTP " + resp.status);
      const reader = resp.body.getReader();
      const dec = new TextDecoder();
      let buf = "";
      for (;;) {
        const rd = await reader.read();
        if (rd.done) break;
        buf += dec.decode(rd.value, { stream: true });
        let idx;
        while ((idx = buf.indexOf("\n\n")) >= 0) {
          const block = buf.slice(0, idx);
          buf = buf.slice(idx + 2);
          for (const line of block.split("\n")) {
            if (!line.startsWith("data:")) continue;
            let e;
            try { e = JSON.parse(line.slice(5).trim()); } catch { continue; }
            applyLiveEvent(e, ui);
          }
        }
      }
      if (!ui.finished) setLiveBadge("done", "已完成");
    } catch (err) {
      if (err && err.name === "AbortError") {
        liveState.cancelled = true;
        setLiveBadge("run", "取消中…");
        $("#liveStatus").textContent = `取消中… 等模型停下正在生成的研究者 · 已用 ${((performance.now() - t0) / 1000).toFixed(1)} s`;
        if (typeof ui.paint === "function") ui.finished = true;
      } else {
        setLiveBadge("err", "未连接");
        const box = $("#liveErr");
        box.hidden = false;
        const msg = err && err.message ? err.message : String(err);
        if (/未找到演示服务/.test(msg)) {
          // the https (static) page cannot reach the http demo host: offer this same page there, same query
          const qs = location.search.replace(/"/g, "%22").replace(/</g, "%3C").replace(/>/g, "%3E");
          const here = "http://10.140.66.178:8103/science.html" + qs;
          box.innerHTML = esc("实跑未启动：" + msg) + ` <a href="${here}" style="font-weight:700; text-decoration:underline;">▶ 在 178 演示地址打开（保留当前参数）</a>`;
        } else {
          box.textContent = "实跑未启动：" + msg;
        }
        $("#liveStatus").textContent = "待机";
      }
    } finally {
      liveState.running = false;
      liveState.ctrl = null;
      liveState.cancelling = false;
      $("#liveCancel").hidden = true;
      clearInterval(timer);
      if (liveState.cancelled) {
        liveState.cancelled = false;
        liveState.releasing = true;
        setLiveStartBusy(true);
        await waitLiveRelease(base || liveState.base, t0);
        setLiveStartBusy(false);
        liveState.releasing = false;
      }
      $("#liveStart").disabled = false;
    }
  }

  /* ------------------------------------------------------------------ boot */
  async function boot() {
    const [dres, ares] = await Promise.all([
      fetch("data/science-scaling.json", { cache: "no-store" }),
      fetch("data/science-answers.json", { cache: "no-store" }),
    ]);
    state.data = await dres.json();
    state.answers = await ares.json();
    state.data.arms.forEach((a) => { state.armById[a.id] = a; });

    const q = new URLSearchParams(location.search);
    const lvl = Number(q.get("level"));
    if (lvl === 1) state.armR = "single";
    else if (lvl === 8) state.armR = "pulsing8";
    else if (lvl === 100) state.armR = "pulsing100";
    const wantList = (q.get("problems") || "").split(",").map((x) => x.trim()).filter(Boolean);
    const wantPid = q.get("problem") || wantList[0] || "";
    // default to the problem with the largest gain (pulsing-100 − single)
    const bestPid = [...state.data.problems].sort((x, y) =>
      (state.armById.pulsing100.per_problem[y.id].score - state.armById.single.per_problem[y.id].score) -
      (state.armById.pulsing100.per_problem[x.id].score - state.armById.single.per_problem[x.id].score))[0].id;
    state.problem = (wantPid && state.armById.single.per_problem[wantPid]) ? wantPid : bestPid;

    renderCards();
    drawCurve();
    renderMetrics();
    renderHeat();
    renderHow();
    renderProblems();
    renderArmSelects();
    renderCols();

    // LIVE run wiring: ?live=1 auto-starts; ?agents=N or ?level=N sets the researcher count
    let liveN = 10;
    if (lvl === 100) liveN = 100;
    else if (lvl === 8 || lvl === 1) liveN = lvl;
    const liveAgentsParam = parseInt(q.get("agents") || "", 10);
    if (Number.isFinite(liveAgentsParam) && liveAgentsParam >= 1) liveN = Math.min(100, liveAgentsParam);
    $("#liveN").value = String(liveN);
    syncLiveLabels();
    $("#liveN").addEventListener("input", syncLiveLabels);
    $("#liveStart").addEventListener("click", () => startLive());
    $("#liveCancel").addEventListener("click", () => {
      if (!liveState.ctrl || liveState.cancelling) return;
      liveState.cancelling = true;
      $("#liveCancel").disabled = true;
      setLiveBadge("run", "取消中…");
      // tell the server first (it flips its cancel flag at once), then drop the stream
      if (liveState.base) fetch(liveState.base + "/v1/live-run/cancel", { method: "POST" }).catch(() => {});
      liveState.ctrl.abort();
    });
    if (q.get("live") === "1") setTimeout(() => startLive(), 250);

    $("#foot").innerHTML =
      "数据来自 2026-12-17 的实测：模型 deepseek-v4.1-flash（vLLM · 8×A800）· 数据同 console/data/science-scaling.json 与 science-answers.json。" +
      "pulsing-8 = planner + 8 workers + writer + reviewer + reviser（12 会话）；agensh-8 = 8 个容器内 codex worker（1h 预算）；" +
      "pulsing-100 = 100 workers + 10 selectors（110 进程，池并发 25）。rubric judge 用同一模型（temperature 0）；" +
      "同一答案重打分存在噪声：6 道未改动的答案重判有 2 题变动（−16.7 / −8.3），10 题均值差 1.25 分 —— pulsing-100 相对单 agent 的 +9.3 分（p = 0.005）大于该噪声。" +
      "节点四态：target_full（命中目标）· target_partial（部分命中）· parallel（平行路线，计入开放式覆盖）· none（未命中）。";

    if (location.hash) {
      setTimeout(() => {
        const el = document.querySelector(location.hash);
        if (el) el.scrollIntoView();
      }, 80);
    }
  }

  boot().catch((err) => {
    console.error(err);
    const el = $("#heroSub");
    if (el) el.textContent = "加载失败：" + (err && err.message ? err.message : String(err));
  });
})();
