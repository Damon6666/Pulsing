/* Pulsing · Live team run (live.html) — 真实调用 178 本地模型：N 名 researcher 两轮 + director 汇总，
   实时看板（带类型的笔记）+ 点任意 agent 看它的实时轨迹播报（收到的信、流式输出、贴到看板的笔记）。

   Server: live_demo_server.py on 178 -> /v1/team-run (POST), /v1/team-run/<id>/events (SSE, ?since=),
   /v1/team-run/<id>/state, /v1/team-run/status.  The module is live_team.py.
   Opened from the static (https) site the endpoints do not exist: the page says so and does not pretend. */
(() => {
  "use strict";

  const q = new URLSearchParams(location.search);
  const $ = (sel) => document.querySelector(sel);
  const esc = (v) => String(v ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));

  const COLORS = ["#0b74d1", "#0f9d7a", "#c48a1c", "#c026d3", "#e85f42", "#0d9488", "#7b61ff", "#b552c8"];
  const KIND_COLOR = { CLAIM: "#5b4bff", OBSERVED: "#0b74d1", FACT: "#0f9d7a", FAIL: "#d94b68", PATCH_SUMMARY: "#c48a1c" };
  const STATE_TEXT = { spawned: "已就位", thinking: "思考中…", writing: "播报中…", judging: "评分中…", running: "跑程序中…", posted: "已贴板", idle: "空闲", error: "出错" };
  const ROLE_TEXT = { researcher: "RESEARCHER", director: "DIRECTOR · 汇总", verdict: "TEAM · 最终最好" };
  const DATASET_NAME = { science10: "科学 10 题", programbench: "ProgramBench", einstein: "Einstein Arena", goldbach: "Goldbach", rcbench: "RC Bench" };
  const AGENTS = Math.max(1, Math.min(8, parseInt(q.get("agents") || "4", 10) || 4));
  const ROUNDS = Math.max(1, Math.min(3, parseInt(q.get("rounds") || "2", 10) || 2));

  const S = {
    problem: null, live: false, model: "", fake: false,
    status: "idle", error: "", notice: "", noticeKind: "",
    runId: null, otherRun: null, following: false,
    agents: {}, order: [], notes: [], verdict: null, scores: [], unit: "pts", kind: "qa", seedScore: 1,
    round: 0, rounds: ROUNDS, nAgents: AGENTS, phase: "",
    startedAt: 0, elapsed: 0, lastSeq: 0, selected: null,
    openLetters: new Set(), autoScroll: true, experimentBusy: false,
  };

  /* ------------------------------------------------------------------ state helpers */

  function agent(id) {
    if (!S.agents[id]) S.agents[id] = { id, name: id, index: 0, role: id === "director" ? "director" : "researcher", color: id === "director" ? "#15130f" : "#9a9387",
      state: "spawned", round: 0, letters: {}, live: {}, turns: {}, notes: [], kind: "", summary: "" };
    if (!S.order.includes(id)) S.order.push(id);
    return S.agents[id];
  }

  function resetRun() {
    S.status = "idle"; S.error = ""; S.runId = null; S.otherRun = null; S.following = false;
    S.agents = {}; S.order = []; S.notes = []; S.verdict = null; S.round = 0; S.phase = "";
    S.scores = []; S.unit = "pts"; S.kind = "qa"; S.seedScore = 1;
    S.startedAt = 0; S.elapsed = 0; S.lastSeq = 0; S.selected = null; S.openLetters = new Set(); S.fake = false;
    const board = $("#board");
    if (board) board.innerHTML = `<li class="empty">点「运行这道题」：${S.nAgents} 名 researcher 在 ${S.rounds} 轮里把带类型的笔记贴到这里，director 最后汇总成团队答案。点任意一条笔记或任意一个 agent，看它收到的信和实时输出。</li>`;
    const verdict = $("#verdict");
    if (verdict) { verdict.hidden = true; verdict.innerHTML = ""; }
    closeDrawer();
  }

  function setNotice(html, kind = "") {
    const el = $("#notice");
    if (!el) return;
    if (!html) { el.hidden = true; el.innerHTML = ""; return; }
    el.hidden = false;
    el.className = "notice" + (kind ? " " + kind : "");
    el.innerHTML = html;
  }

  /* ------------------------------------------------------------------ problem */

  function problemFromLocation() {
    const ds = q.get("dataset") || "";
    const id = q.get("id") || "";
    const label = q.get("label") || "";
    let p = null;
    try {
      const st = JSON.parse(sessionStorage.getItem("pulsing-live-problem") || "null");
      if (st && st.text && (!id || st.id === id)) p = st;
    } catch { /* private mode */ }
    if (!p && window.PULSING_BENCHMARKS) {
      const src = { einstein: window.PULSING_BENCHMARKS.arena, goldbach: window.PULSING_BENCHMARKS.goldbach, rcbench: window.PULSING_BENCHMARKS.rcbench }[ds];
      const it = src && Array.isArray(src.items) ? src.items.find((x) => x.id === id) : null;
      if (it) p = { dataset: ds, id: it.id, label: it.label, sub: it.sub || it.tag || "", text: it.text || it.excerpt || it.label };
    }
    if (!p && id) p = { dataset: ds, id, label: label || id, sub: "", text: "" };
    if (!p) p = { dataset: ds, id: "", label: "（未指定题目——请从 Configure 页点某道题的 ▶ 进入）", sub: "", text: "" };
    p.text = String(p.text || "").trim();
    // a short card only carries a hint: give the team the title and identifier with it
    if (p.text.length < 80) p.text = [p.label, p.sub, p.text].filter(Boolean).join(" · ");
    return p;
  }

  function renderProblem() {
    const p = S.problem;
    document.title = `Pulsing · Live · ${p.label}`;
    $("#title").textContent = p.label;
    $("#sub").textContent = [DATASET_NAME[p.dataset] || p.dataset, p.id, p.sub].filter(Boolean).join(" · ") || "—";
    $("#problemText").textContent = p.text || "—";
    $("#problemMeta").textContent = `${(p.text || "").length} 字`;
  }

  /* ------------------------------------------------------------------ events -> state */

  function onEvent(ev) {
    switch (ev.type) {
      case "run_started": {
        S.status = "running"; S.rounds = ev.rounds || S.rounds; S.nAgents = ev.agents || S.nAgents;
        S.fake = !!ev.fake; S.startedAt = performance.now() - (ev.t || 0) * 1000; S.phase = "round"; S.round = 0; S.error = "";
        S.kind = ev.kind || "qa"; S.unit = ev.score_unit || (S.kind === "snake" ? "edges" : "pts"); S.seedScore = ev.seed_score || 1;
        S.scores = [];
        if (S.kind === "snake") S.scores.push({ t: 0, agent: "seed", value: S.seedScore, round: 0, unit: "edges", source: "seed" });
        break;
      }
      case "agent_spawned": {
        const a = agent(ev.agent);
        a.name = ev.name || a.name; a.index = ev.index || a.index; a.role = ev.role || a.role;
        a.color = a.role === "director" ? "#15130f" : COLORS[(Math.max(1, a.index) - 1) % COLORS.length];
        break;
      }
      case "phase": S.phase = ev.name || ""; if (ev.round) S.round = ev.round; break;
      case "letter": { const a = agent(ev.agent); a.letters[ev.round] = ev.body || ""; a.round = Math.max(a.round, ev.round || 0); break; }
      case "agent_state": { const a = agent(ev.agent); a.state = ev.state || a.state; if (ev.round) a.round = Math.max(a.round, ev.round); break; }
      case "delta": {
        const a = agent(ev.agent); const r = ev.round || a.round || 1;
        a.live[r] = (a.live[r] || "") + (ev.text || "");
        if (a.state !== "writing") a.state = "writing";
        a.round = Math.max(a.round, r);
        break;
      }
      case "agent_turn": {
        const a = agent(ev.agent); const r = ev.round || a.round || 1;
        a.turns[r] = { seconds: ev.seconds, chars: ev.chars, ttft: ev.ttft, finish: ev.finish, error: ev.error || "" };
        if (ev.error) a.state = "error";
        break;
      }
      case "score": {
        S.scores.push({ t: ev.t || 0, agent: ev.agent, round: ev.round || 0, value: ev.value, unit: ev.unit || S.unit, source: ev.source || "", valid: ev.valid !== false });
        if (ev.agent !== "seed" && ev.valid !== false && typeof ev.value === "number") { const a = agent(ev.agent); a.score = ev.value; }
        break;
      }
      case "note": {
        const a = agent(ev.agent); a.notes.push(ev); a.kind = ev.kind; a.summary = ev.summary;
        S.notes.push(ev); addNote(ev);
        break;
      }
      case "verdict": S.verdict = ev; showVerdict(ev); break;
      case "run_done": S.status = "done"; S.elapsed = ev.seconds || 0; S.phase = "done"; setNoticeForIdle(); break;
      case "error": S.status = "error"; S.error = ev.message || "error"; break;
      default: break;
    }
    schedule();
  }

  /* ------------------------------------------------------------------ render: hero / agents / board / drawer */

  let raf = 0;
  function schedule() { if (!raf) raf = requestAnimationFrame(() => { raf = 0; render(); }); }

  function statusText() {
    if (S.status === "idle") return "待机";
    if (S.status === "starting") return "启动中…";
    if (S.status === "running") {
      if (S.phase === "verdict") return S.kind === "snake" ? "运行中 · 判定" : "运行中 · director 汇总";
      if (S.phase === "judge") return `运行中 · 评分（第 ${Math.max(1, S.round)} / ${S.rounds} 轮）`;
      return `运行中 · 第 ${Math.max(1, S.round)} / ${S.rounds} 轮`;
    }
    if (S.status === "done") return "完成";
    if (S.status === "busy") return "暂停（等实验结束）";
    return "出错";
  }

  function renderHero() {
    const el = $("#status");
    if (el) el.dataset.state = S.status;
    $("#statusText").textContent = statusText();
    const timer = $("#timer");
    if (S.status === "running") {
      const sec = (performance.now() - S.startedAt) / 1000;
      timer.textContent = `t+${sec.toFixed(1)}s`;
    } else if (S.status === "done") {
      timer.textContent = `用时 ${Number(S.elapsed).toFixed(1)} s`;
    } else {
      timer.textContent = "";
    }
    $("#meta").textContent = `${S.nAgents} researchers × ${S.rounds} 轮${S.kind === "snake" ? " · 程序在 178 本机跑 · 精确校验" : " + director"} · ${S.model || "deepseek-v4.1-flash"}${S.fake ? " · FAKE" : ""}`;
    const scTitle = $("#scoreTitle");
    if (scTitle) scTitle.textContent = S.kind === "snake" ? "分数 – 时间曲线 · LIVE · Snake Q13 边数（种子校验器 + 独立检查器精确判定）" : "分数 – 时间曲线 · LIVE · 裁判模型 0–100 分（启发式评分，非精确校验）";
    const scMeta = $("#scoreMeta");
    if (scMeta) {
      const vals = S.scores.filter((x) => typeof x.value === "number").map((x) => x.value);
      scMeta.textContent = vals.length ? `团队最好 ${Math.max(...vals)} ${S.unit === "edges" ? "边" : "分"} · ${vals.length} 个点` : "尚无分数";
    }
    const runBtn = $("#runBtn");
    const busy = S.status === "starting" || S.status === "running";
    runBtn.disabled = busy || !S.live;
    runBtn.textContent = busy ? "运行中…" : S.status === "done" || S.status === "error" || S.status === "busy" ? "▶ 再跑一次" : "▶ 运行这道题";
    const am = $("#agentsMeta");
    if (am) {
      const spawned = S.order.length;
      am.textContent = spawned ? `${spawned} 个 agent${S.fake ? " · FAKE 流" : ""}` : "未开始";
    }
    const bm = $("#boardMeta");
    if (bm) bm.textContent = `${S.notes.length} 条笔记`;
    if (S.status === "error" && S.error) setNotice(esc(S.error), "err");
  }

  function renderAgents() {
    const box = $("#agents");
    if (!box) return;
    if (!S.order.length) {
      box.innerHTML = `<div class="empty">还没有 agent。点「运行这道题」后，${S.nAgents} 名 researcher 与 1 名 director 会出现在这里。运行中点任意一个看它的实时轨迹。</div>`;
      return;
    }
    box.innerHTML = S.order.map((id) => {
      const a = S.agents[id];
      const r = a.round || 1;
      const liveTxt = (a.live[r] || "").replace(/\s+/g, " ").trim();
      const tail = liveTxt.slice(-96);
      const writing = a.state === "writing";
      const thinking = a.state === "thinking";
      const t = a.turns[r];
      const meta = t ? `${t.seconds}s · ${t.chars} 字` : (writing ? `${(a.live[r] || "").length} 字` : "");
      const tailHtml = tail ? `${esc(tail)}${writing ? '<i class="cursor"></i>' : ""}` : (thinking ? "（已发信，等待首 token…）" : "");
      return `<button class="agent${S.selected === id ? " sel" : ""}" type="button" data-agent="${esc(id)}" style="--c:${a.color}">
        <span class="agent-top"><span class="adot"></span><b>${esc(a.name)}</b><span class="astate s-${esc(a.state)}">${esc(STATE_TEXT[a.state] || a.state)}</span></span>
        <span class="agent-row2"><span>${esc(ROLE_TEXT[a.role] || a.role || "RESEARCHER")}</span><span>${a.score != null ? `得分 ${a.score} ${S.unit === "edges" ? "边" : "分"}${meta ? " · " + esc(meta) : ""}` : esc(meta)}</span></span>
        <span class="atail">${tailHtml}</span>
        ${a.summary ? `<span class="anote"><span class="kbadge k-${esc(a.kind)}">${esc(a.kind)}</span> ${esc(a.summary)}</span>` : ""}
      </button>`;
    }).join("");
  }

  function addNote(ev) {
    const board = $("#board");
    if (!board) return;
    const empty = board.querySelector(".empty");
    if (empty) empty.remove();
    const li = document.createElement("li");
    li.className = `note fresh k-${ev.kind}`;
    li.dataset.agent = ev.agent;
    li.style.setProperty("--kc", KIND_COLOR[ev.kind] || "#9a9387");
    const col = (S.agents[ev.agent] && S.agents[ev.agent].color) || "#726c61";
    li.innerHTML = `<div class="note-head"><span class="nt mono">+${Number(ev.t || 0).toFixed(1)}s</span><span class="nwho" style="--c:${col}">${esc(ev.name || ev.agent)}</span><span class="kbadge k-${esc(ev.kind)}">${esc(ev.kind)}</span>${ev.agent === "director" ? '<span class="nt mono">DIRECTOR</span>' : ""}</div>
      <div class="nsum">${esc(ev.summary || "")}</div>
      ${ev.text ? `<details class="nfull"><summary>全文 · ${ev.text.length} 字</summary><div class="ntext">${esc(ev.text)}</div></details>` : ""}`;
    board.appendChild(li);
    board.scrollTop = board.scrollHeight;
    setTimeout(() => li.classList.remove("fresh"), 800);
  }

  function showVerdict(ev) {
    const box = $("#verdict");
    if (!box) return;
    box.hidden = false;
    const who = ev.agent === "team" ? "TEAM · 团队最终最好" : "DIRECTOR · 团队最终答案";
    box.innerHTML = `<div class="vhead"><span class="kbadge k-${esc(ev.kind || "FACT")}">${esc(ev.kind || "FACT")}</span><b>${who}</b><span class="mono">+${Number(ev.t || 0).toFixed(1)}s${Number(ev.seconds) ? ` · ${Number(ev.seconds).toFixed(1)}s` : ""}${ev.value != null ? ` · ${ev.value} ${S.unit === "edges" ? "边" : "分"}` : ""}</span></div>
      <div class="vtext">${esc(ev.text || "")}</div>`;
  }

  /* ------------------------------------------------------------------ live time–score chart */

  function renderScoreChart() {
    const svg = $("#scoreChart");
    if (!svg) return;
    const W = 1000, H = 268, L = 54, R = 172, T = 14, B = 30;
    const unit = S.unit;
    const pts = S.scores.filter((s) => typeof s.value === "number");
    const running = S.status === "running" || S.status === "starting";
    const nowSec = running ? Math.max(0, (performance.now() - S.startedAt) / 1000) : (S.elapsed || (pts.length ? pts[pts.length - 1].t : 0));
    const lastT = pts.length ? pts[pts.length - 1].t : 0;
    const tmax = running ? Math.max(30, Math.ceil((nowSec + 15) / 30) * 30)
      : Math.max(10, Math.ceil(Math.max(lastT, 1) * 1.08 / 10) * 10);
    const vmaxRaw = pts.length ? Math.max(...pts.map((s) => s.value)) : 0;
    const ymax = unit === "edges" ? Math.max(20, Math.ceil((vmaxRaw * 1.18) / 10) * 10) : 100;
    const x = (t) => L + (Math.max(0, Math.min(t, tmax)) / tmax) * (W - L - R);
    const y = (v) => T + (1 - Math.max(0, Math.min(v, ymax)) / ymax) * (H - T - B);
    const out = [];
    const yticks = unit === "edges" ? [0, 0.25, 0.5, 0.75, 1].map((f) => Math.round(ymax * f)) : [0, 25, 50, 75, 100];
    for (const v of yticks) {
      out.push(`<line class="grid" x1="${L}" x2="${W - R}" y1="${y(v).toFixed(1)}" y2="${y(v).toFixed(1)}"/>`);
      out.push(`<text x="${L - 8}" y="${(y(v) + 3.5).toFixed(1)}" text-anchor="end">${v}</text>`);
    }
    for (let k = 0; k <= 5; k++) {
      const t = Math.round((tmax / 5) * k);
      out.push(`<line class="grid" x1="${x(t).toFixed(1)}" x2="${x(t).toFixed(1)}" y1="${T}" y2="${H - B}" opacity=".55"/>`);
      out.push(`<text x="${x(t).toFixed(1)}" y="${H - B + 16}" text-anchor="middle">${t}s</text>`);
    }
    if (!pts.length) {
      out.push(`<text x="${(L + W - R) / 2}" y="${(T + H - B) / 2}" text-anchor="middle" font-size="13">点「运行这道题」：分数随时间实时画在这里</text>`);
      svg.innerHTML = out.join("");
      return;
    }
    const colorOf = (id) => (id === "seed" ? "#9a9387" : ((S.agents[id] && S.agents[id].color) || "#726c61"));
    const series = {};
    for (const s of pts) (series[s.agent] = series[s.agent] || []).push(s);
    const legend = [];
    for (const [id, arr] of Object.entries(series)) {
      arr.sort((a, b) => a.t - b.t);
      const col = colorOf(id);
      if (id !== "seed") {
        let d = `M${x(arr[0].t).toFixed(1)},${y(arr[0].value).toFixed(1)}`;
        for (let k = 1; k < arr.length; k++) d += ` H${x(arr[k].t).toFixed(1)} V${y(arr[k].value).toFixed(1)}`;
        out.push(`<path d="${d}" fill="none" stroke="${col}" stroke-width="1.8" opacity=".9"/>`);
        for (const p of arr) out.push(`<circle cx="${x(p.t).toFixed(1)}" cy="${y(p.value).toFixed(1)}" r="3.4" fill="${col}" stroke="#fff" stroke-width="1.2"/>`);
      } else {
        out.push(`<circle cx="${x(arr[0].t).toFixed(1)}" cy="${y(arr[0].value).toFixed(1)}" r="3.6" fill="${col}" stroke="#fff" stroke-width="1.2"/>`);
      }
      legend.push({ id, color: col, last: arr[arr.length - 1] });
    }
    // team best: the running maximum over every score so far, held to "now"
    let runMax = -Infinity;
    const bestPts = [];
    for (const s of pts.slice().sort((a, b) => a.t - b.t)) if (s.value > runMax) { runMax = s.value; bestPts.push(s); }
    let d = `M${x(bestPts[0].t).toFixed(1)},${y(bestPts[0].value).toFixed(1)}`;
    for (let k = 1; k < bestPts.length; k++) d += ` H${x(bestPts[k].t).toFixed(1)} V${y(bestPts[k].value).toFixed(1)}`;
    const endT = running ? Math.max(nowSec, bestPts[bestPts.length - 1].t) : bestPts[bestPts.length - 1].t;
    d += ` H${x(endT).toFixed(1)}`;
    out.push(`<path d="${d}" fill="none" stroke="var(--accent)" stroke-width="3" stroke-linejoin="round" stroke-linecap="round"/>`);
    const lastBest = bestPts[bestPts.length - 1];
    out.push(`<circle cx="${x(lastBest.t).toFixed(1)}" cy="${y(runMax).toFixed(1)}" r="4.6" fill="var(--accent)" stroke="#fff" stroke-width="1.6"/>`);
    out.push(`<text class="strong" x="${(x(lastBest.t) - 7).toFixed(1)}" y="${(y(runMax) - 9).toFixed(1)}" text-anchor="end">最好 ${runMax} ${unit === "edges" ? "边" : "分"}</text>`);
    // legend on the right: one line per series with its last value, kept 15 px apart
    legend.sort((a, b) => y(a.last.value) - y(b.last.value));
    let prevY = -Infinity;
    for (const it of legend) {
      const ly = Math.max(Math.min(y(it.last.value), y(0)), prevY + 15, T + 8);
      prevY = ly;
      out.push(`<line x1="${W - R + 8}" x2="${W - R + 26}" y1="${ly.toFixed(1)}" y2="${ly.toFixed(1)}" stroke="${it.color}" stroke-width="2.2"/>`);
      out.push(`<text class="num" x="${W - R + 32}" y="${(ly + 3.5).toFixed(1)}">${esc(it.id === "seed" ? "种子（起点）" : ((S.agents[it.id] && S.agents[it.id].name) || it.id))} <tspan style="fill:${it.color}" font-weight="700">${it.last.value}</tspan></text>`);
    }
    svg.innerHTML = out.join("");
  }

  function drawerHTML(a) {
    const blk = [];
    const final = a.role === "director" || a.role === "verdict";
    const rounds = final ? [S.rounds + 1] : Array.from({ length: Math.max(S.rounds, a.round, 1) }, (_, i) => i + 1);
    for (const r of rounds) {
      const has = (r in a.letters) || (r in a.live) || a.turns[r] || a.notes.some((n) => n.round === r);
      if (!has) continue;
      const cur = r === a.round && (a.state === "thinking" || a.state === "writing");
      blk.push(`<div class="tphase">${final ? (ROLE_TEXT[a.role] || "DIRECTOR · 汇总") : `第 ${r} 轮 / 共 ${S.rounds} 轮`}${cur ? " · 进行中" : ""}</div>`);
      if (a.letters[r] !== undefined) {
        const key = `${a.id}:${r}`;
        blk.push(`<details class="tblock" data-key="${key}"${S.openLetters.has(key) ? " open" : ""}><summary>收到的信 · ${a.letters[r].length} 字</summary><pre>${esc(a.letters[r])}</pre></details>`);
      }
      const txt = a.live[r] || "";
      const t = a.turns[r];
      if (txt || cur || t) {
        let meta = "";
        if (t) meta = `${Number(t.seconds).toFixed(1)} s · ${t.chars} 字${t.ttft != null ? ` · 首 token ${t.ttft} s` : ""}`;
        else if (a.state === "thinking") meta = "已发信，等待首 token…";
        else if (a.state === "writing") meta = `${txt.length} 字（流式中）`;
        const cursor = cur ? (a.state === "writing" ? '<i class="cursor"></i>' : '<i class="cursor dim"></i>') : "";
        blk.push(`<div class="tstream"><div class="tlabel"><span>实时输出</span><span>${esc(meta)}</span></div><pre id="dStreamText">${esc(txt)}${cursor}</pre>${t && t.error ? `<div class="terr">${esc(t.error)}</div>` : ""}</div>`);
      }
      const nt = a.notes.find((n) => n.round === r);
      if (nt) {
        blk.push(`<div class="tnote" style="--kc:${KIND_COLOR[nt.kind] || "#9a9387"}"><div class="note-head"><span class="kbadge k-${esc(nt.kind)}">${esc(nt.kind)}</span><span class="nt mono">贴到看板 · +${Number(nt.t || 0).toFixed(1)}s</span></div><div class="nsum">${esc(nt.summary || "")}</div>${nt.text ? `<div class="ntext">${esc(nt.text)}</div>` : ""}</div>`);
      }
      const sc = S.scores.find((s) => s.agent === a.id && s.round === r && typeof s.value === "number");
      if (sc) {
        const how = sc.source === "judge" ? "裁判模型 0–100（启发式评分）" : (sc.source === "seed" ? "种子起点" : "精确校验器：种子校验器 OK、独立检查器一致");
        blk.push(`<div class="tscore">得分 <b>${sc.value}</b> ${S.unit === "edges" ? "边" : "分"} · ${how}</div>`);
      }
    }
    return blk.join("") || `<div class="empty">还没有轨迹：点「运行这道题」，这个 agent 收到的信和它的实时输出会出现在这里。</div>`;
  }

  function renderDrawer() {
    const dr = $("#drawer");
    if (!dr) return;
    if (!S.selected) { dr.classList.remove("open"); dr.setAttribute("aria-hidden", "true"); $("#scrim").hidden = true; return; }
    const a = S.agents[S.selected];
    if (!a) return;
    dr.classList.add("open"); dr.setAttribute("aria-hidden", "false"); $("#scrim").hidden = false;
    $("#dDot").style.setProperty("--c", a.color);
    $("#dName").textContent = a.name;
    $("#dRole").textContent = ROLE_TEXT[a.role] || "RESEARCHER";
    const st = $("#dState");
    st.textContent = STATE_TEXT[a.state] || a.state;
    st.className = "astate s-" + a.state;
    const chars = Object.values(a.live).reduce((n, t) => n + (t || "").length, 0);
    const secs = Object.values(a.turns).reduce((n, t) => n + (t ? Number(t.seconds) || 0 : 0), 0);
    $("#dStats").textContent = `${a.id} · 已播报 ${chars} 字 · 模型用时 ${secs.toFixed(1)} s · 笔记 ${a.notes.length} 条`;
    const body = $("#dBody");
    body.innerHTML = drawerHTML(a);
    if (S.autoScroll) body.scrollTop = body.scrollHeight;
  }

  function render() {
    renderHero();
    renderScoreChart();
    renderAgents();
    renderDrawer();
  }

  function selectAgent(id) {
    if (!S.agents[id]) return;
    S.selected = id;
    S.autoScroll = true;
    render();
  }

  function closeDrawer() {
    S.selected = null;
    const dr = $("#drawer");
    if (dr) { dr.classList.remove("open"); dr.setAttribute("aria-hidden", "true"); }
    const sc = $("#scrim");
    if (sc) sc.hidden = true;
  }

  /* ------------------------------------------------------------------ talking to the server */

  async function refreshStatus() {
    if (!S.live || S.status === "running" || S.status === "starting") return;
    try {
      const st = await fetch("/v1/team-run/status", { cache: "no-store" }).then((r) => (r.ok ? r.json() : null));
      if (!st) return;
      const busy = !!st.busy_experiment;
      if (busy !== S.experimentBusy) { S.experimentBusy = busy; setNoticeForIdle(); }
    } catch { /* server restarting */ }
  }

  function setNoticeForIdle() {
    if (!S.live) return;
    if (S.status === "running" || S.status === "starting") return;
    if (S.experimentBusy && S.status === "idle") {
      setNotice(`<b>178 正在跑基准实验</b>（Agensh team16 复跑 ∥ Pulsing Core team16，占用同一个模型副本）。实验结束后点 <b>▶ 运行这道题</b> 即可直接运行；现在点会被服务器拒绝（<code>409</code>），以免两边互相干扰。`, "warn");
    } else if (S.status === "idle" || S.status === "done") {
      const shape = S.kind === "snake"
        ? `${S.nAgents} 名 researcher × ${S.rounds} 轮（每轮写一个 Python 程序，服务器在本机跑它，用种子校验器 + 独立检查器判精确边数）`
        : `${S.nAgents} 名 researcher × ${S.rounds} 轮 + 1 名 director（每条答案由裁判模型打 0–100 分，启发式）`;
      setNotice(`<b>LIVE 演示</b>：真实调用 178 本地的 <code>deepseek-v4.1-flash</code>（thinking 关、短程：${shape}），展示 Pulsing 的 board / letter / typed-note 机制。它是演示运行，不是 3 小时基准配置，成绩不计入任何实测结果。`, "");
    }
  }

  async function startRun() {
    if (!S.problem) return;
    if (!S.live) {
      setNotice(`<b>LIVE 实跑只走 178 演示地址</b>：这个页面需要调用 <code>10.140.66.178:8103</code> 上的模型代理，GitHub Pages（https）调不到它。请打开 <a href="http://10.140.66.178:8103/live.html${esc(location.search)}">http://10.140.66.178:8103/live.html${esc(location.search)}</a>，那里点一次题目就直接运行。`, "warn");
      return;
    }
    if (S.status === "starting" || S.status === "running") return;
    const prev = S.problem;
    resetRun();
    S.problem = prev;
    S.status = "starting"; S.error = ""; setNotice("");
    render();
    try {
      const resp = await fetch("/v1/team-run", {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ dataset: S.problem.dataset, id: S.problem.id, label: S.problem.label, sub: S.problem.sub || "", text: S.problem.text, agents: S.nAgents, rounds: S.rounds }),
      });
      const data = await resp.json().catch(() => ({}));
      if (!resp.ok) {
        if (data.reason === "experiment" || data.reason === "active") {
          S.status = "busy";
          S.otherRun = data.run_id || null;
          const link = data.run_id ? ` <a href="live.html?run=${encodeURIComponent(data.run_id)}">看正在跑的那一次 →</a>` : "";
          setNotice(esc(data.message || "服务器忙") + link, "warn");
        } else {
          S.status = "error"; S.error = data.message || data.error || `HTTP ${resp.status}`;
          setNotice(esc(S.error), "err");
        }
        render();
        return;
      }
      S.runId = data.run_id; S.status = "running"; S.startedAt = performance.now(); S.lastSeq = 0; S.fake = !!data.fake;
      try {
        const u = new URL(location.href);
        u.searchParams.set("run", data.run_id); u.searchParams.delete("auto");
        history.replaceState(null, "", u);
      } catch { /* history may be unavailable */ }
      render();
      await follow(S.runId, 0);
    } catch (err) {
      S.status = "error"; S.error = "请求失败：" + (err && err.message ? err.message : err); setNotice(esc(S.error), "err"); render();
    }
  }

  function applyEvents(events) {
    for (const ev of events || []) {
      if (ev.seq) S.lastSeq = Math.max(S.lastSeq, ev.seq);
      onEvent(ev);
    }
  }

  async function follow(runId, since) {
    let seq = since;
    S.following = true;
    let fails = 0;
    while (S.following) {
      try {
        const resp = await fetch(`/v1/team-run/${encodeURIComponent(runId)}/events?since=${seq}`, { cache: "no-store" });
        if (resp.status === 404) { S.status = "error"; S.error = "这次运行已经不在服务器内存里（服务器重启过）。点「再跑一次」即可。"; setNotice(esc(S.error), "err"); render(); return; }
        if (!resp.ok || !resp.body || !resp.body.getReader) { await pollState(runId, seq); return; }
        fails = 0;
        const rd = resp.body.getReader(); const dec = new TextDecoder(); let buf = "";
        while (true) {
          const chunk = await rd.read();
          if (chunk.done) break;
          buf += dec.decode(chunk.value, { stream: true });
          let i;
          while ((i = buf.indexOf("\n\n")) >= 0) {
            const frame = buf.slice(0, i); buf = buf.slice(i + 2);
            for (const line of frame.split("\n")) {
              if (!line.startsWith("data:")) continue;
              let ev; try { ev = JSON.parse(line.slice(5)); } catch { continue; }
              if (ev.seq) seq = Math.max(seq, ev.seq);
              S.lastSeq = seq;
              onEvent(ev);
            }
          }
        }
        if (!S.following || S.status === "done" || S.status === "error") return;
      } catch (err) {
        if (!S.following) return;
        fails += 1;
        if (fails > 40) { S.status = "error"; S.error = "与服务器的流中断了：" + (err && err.message ? err.message : err); setNotice(esc(S.error), "err"); render(); return; }
        await new Promise((r) => setTimeout(r, 1200));
      }
    }
  }

  async function pollState(runId, seq) {
    for (let k = 0; k < 1200 && S.following; k++) {
      try {
        const st = await fetch(`/v1/team-run/${encodeURIComponent(runId)}/state?since=${seq}`, { cache: "no-store" }).then((r) => (r.ok ? r.json() : null));
        if (!st) { S.status = "error"; S.error = "找不到这次运行。"; render(); return; }
        for (const ev of st.events || []) { seq = Math.max(seq, ev.seq || 0); S.lastSeq = seq; onEvent(ev); }
        if (st.done) { if (S.status !== "done" && S.status !== "error") S.status = "done"; render(); return; }
      } catch { /* retry */ }
      await new Promise((r) => setTimeout(r, 1000));
    }
  }

  async function attach(runId) {
    S.status = "starting"; render();
    try {
      const st = await fetch(`/v1/team-run/${encodeURIComponent(runId)}/state?since=0`, { cache: "no-store" }).then((r) => (r.ok ? r.json() : null));
      if (!st) { S.status = "error"; S.error = "找不到这次运行（可能服务器重启过）。点「运行这道题」重新开始。"; setNotice(esc(S.error), "err"); render(); return; }
      const spec = st.spec || {};
      const prev = S.problem;
      if (spec.label && (!prev || !prev.id)) {
        // a ?run= link alone still shows which problem the run was for
        S.problem = { dataset: spec.dataset || "", id: spec.id || "", label: spec.label, sub: spec.sub || "", text: spec.text || "" };
        renderProblem();
      } else {
        S.problem = prev;
      }
      resetRun();
      if (spec.rounds) S.rounds = spec.rounds;
      if (spec.agents) S.nAgents = spec.agents;
      S.runId = runId;
      applyEvents(st.events || []);
      if (st.done && S.status !== "done" && S.status !== "error") { S.status = "done"; }
      setNoticeForIdle();
      render();
      if (!st.done) await follow(runId, S.lastSeq);
    } catch (err) {
      S.status = "error"; S.error = String(err && err.message ? err.message : err); render();
    }
  }

  /* ------------------------------------------------------------------ wiring */

  function wire() {
    $("#runBtn").addEventListener("click", () => startRun());
    $("#agents").addEventListener("click", (ev) => {
      const card = ev.target.closest(".agent");
      if (!card) return;
      const id = card.dataset.agent;
      if (S.selected === id) closeDrawer(); else selectAgent(id);
    });
    $("#board").addEventListener("click", (ev) => {
      const li = ev.target.closest(".note");
      if (!li || ev.target.closest("details")) return;
      selectAgent(li.dataset.agent);
    });
    $("#scrim").addEventListener("click", () => closeDrawer());
    $("#dClose").addEventListener("click", () => closeDrawer());
    $("#dBody").addEventListener("scroll", () => {
      const b = $("#dBody");
      S.autoScroll = b.scrollHeight - b.scrollTop - b.clientHeight < 80;
    });
    $("#dBody").addEventListener("toggle", (ev) => {
      const d = ev.target;
      if (d && d.dataset && d.dataset.key) { if (d.open) S.openLetters.add(d.dataset.key); else S.openLetters.delete(d.dataset.key); }
    }, true);
    document.addEventListener("keydown", (ev) => { if (ev.key === "Escape") closeDrawer(); });
    setInterval(() => { if (S.status === "running") schedule(); }, 200);
  }

  async function init() {
    S.problem = problemFromLocation();
    renderProblem();
    resetRun();
    wire();
    // a live-capable origin answers /v1/models; the static (https) site does not
    try {
      const m = await fetch("/v1/models", { cache: "no-store" }).then((r) => (r.ok ? r.json() : null));
      if (m && Array.isArray(m.data) && m.data.length) {
        S.live = true;
        const hit = m.data.find((x) => x.id === "deepseek-v4.1-flash") || m.data[0];
        S.model = hit.id || "";
      }
    } catch { /* not the demo server */ }
    if (!S.live) {
      const here = `http://10.140.66.178:8103/live.html${location.search}`;
      setNotice(`<b>LIVE 实跑只走 178 演示地址</b>：这个页面需要调用 <code>10.140.66.178:8103</code> 上的模型代理，当前来源（${esc(location.host) || "file"}）调不到它。请打开 <a href="${esc(here)}">${esc(here)}</a>。`, "warn");
    } else {
      setNoticeForIdle();
    }
    render();
    const runId = q.get("run");
    if (runId && S.live) { await attach(runId); return; }
    if (S.live && q.get("auto") === "1" && S.problem.id) { await startRun(); return; }
    if (S.live) { await refreshStatus(); setInterval(refreshStatus, 12000); }
  }

  init().catch((err) => {
    setNotice("页面初始化出错：" + esc(err && err.message ? err.message : err), "err");
  });
})();
