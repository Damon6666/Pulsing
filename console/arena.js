/* Pulsing console · Einstein Arena results (arena.html).
   Every number comes from data/arena.json — snake_exp/export_arena_site.py writes it from each arm's own
   derived tables and from the independent verification records — and from benchmarks.js (the Arena's own
   problem list). The notes spell out what was run and how it was checked. */
(() => {
  "use strict";

  const $ = (sel, root = document) => root.querySelector(sel);
  const NS = "http://www.w3.org/2000/svg";
  const BENCH = window.PULSING_BENCHMARKS || { arena: { items: [], solved: [] } };
  const DATA_URL = "data/arena.json";

  // one colour per arm, the same in both charts; the rerun of team16 is team16's colour, dashed
  const COLOR = {
    standalone: "#726c61",
    agensh_team8: "#c48a1c",
    agensh_team16: "#e85f42",
    agensh_team32: "#0d9488",
    agensh_team64: "#c026d3",
    agensh_team16_rerun: "#e85f42",
    pulsing_team16: "#5b4bff",
  };
  const ORDER = ["standalone", "agensh_team8", "agensh_team16", "agensh_team32", "agensh_team64",
    "agensh_team16_rerun", "pulsing_team16"];
  // arms whose run has not been verified yet get a row that says so, instead of a silent gap
  const PENDING = {
    agensh_team64: { label: "Agensh team64", note: "运行中 · 复核后更新本页" },
    agensh_team16_rerun: { label: "Agensh team16 (rerun)", note: "运行中 · 12/24 21:38 起跑，与 Pulsing Core team16 并排同机" },
    pulsing_team16: { label: "Pulsing Core team16", note: "运行中 · Pulsing Core v0.1.4 · 12/24 21:38 起跑，与 Agensh team16 复跑并排同机" },
  };
  // einsteinarena.com on 2026-12-24: the problem text's baseline, and the top Snake score in the activity feed
  const SNAKE_REFS = [
    { value: 2972, label: "Arena 活动流所见最高 2,972（未提供给任何臂）" },
    { value: 2934, label: "题面基线 2,934 · Taylor 报告 2,938", below: true },
  ];
  const SNAKE_YMIN = 1800;   // the Snake chart's axis starts here: the arms are within a few hundred edges above
  const SYSTEM = { standalone: "standalone", agensh: "Agensh", pulsing: "Pulsing Core" };

  const fmt = (n) => Number(n).toLocaleString("en-US");
  const mins = (v) => (v === null || v === undefined ? "—" : `${Number(v).toFixed(1)}m`);
  const agents = (n) => `${n} agent${Number(n) === 1 ? "" : "s"}`;
  const short = (a) => a.label.replace(/^Agensh /, "").replace(/^Standalone.*$/, "单 agent").replace(/^Pulsing Core /, "Pulsing ");

  function node(tag, attrs, text) {
    const el = document.createElementNS(NS, tag);
    for (const key in attrs) el.setAttribute(key, attrs[key]);
    if (text !== undefined) el.textContent = text;
    return el;
  }

  /* ------------------------------------------------------------------ charts */

  // one best-so-far line per series, reference lines, final values, and a legend that dims a line on click
  function lineChart(el, spec) {
    const { w, h, L, R, T, B, xmax } = spec;
    const x = (v) => L + (v / xmax) * (w - L - R);
    const y = (v) => T + (1 - (v - spec.ymin) / (spec.ymax - spec.ymin)) * (h - T - B);
    el.setAttribute("viewBox", `0 0 ${w} ${h}`);
    el.replaceChildren();
    spec.yTicks.forEach((t) => {
      el.append(node("line", { x1: L, x2: w - R, y1: y(t.v), y2: y(t.v), class: t.axis ? "axis" : "grid" }),
        node("text", { x: L - 10, y: y(t.v) + 4, "text-anchor": "end" }, t.label));
    });
    spec.xTicks.forEach((t) => {
      el.append(node("line", { x1: x(t.v), x2: x(t.v), y1: T, y2: h - B, class: "grid" }),
        node("text", { x: x(t.v), y: h - B + 18, "text-anchor": "middle" }, t.label));
    });
    el.append(node("text", { x: L + (w - L - R) / 2, y: h - 8, "text-anchor": "middle", class: "lbl-note" }, spec.xTitle));
    const mid = T + (h - T - B) / 2;
    el.append(node("text", { x: 16, y: mid, "text-anchor": "middle", class: "lbl-note", transform: `rotate(-90 16 ${mid})` }, spec.yTitle));
    (spec.refs || []).forEach((r) => {
      el.append(node("line", { x1: L, x2: w - R, y1: y(r.value), y2: y(r.value), class: "ref", style: `stroke:${r.color || "#9a9387"}` }),
        node("text", { x: w - R - 8, y: y(r.value) + (r.below ? 14 : -6), "text-anchor": "end", class: "ref-lbl" }, r.label));
    });

    const hidden = new Set();
    const entries = [];
    const defs = node("defs", {});
    const clip = node("clipPath", { id: spec.clipId });
    clip.append(node("rect", { x: L, y: T - 1, width: w - L - R, height: h - T - B + 2 }));
    defs.append(clip);
    el.append(defs);
    spec.series.forEach((s) => {
      if (!s.pts.length) return;
      const d = s.pts.map((p, i) => `${i ? "L" : "M"}${x(p[0]).toFixed(1)},${y(p[1]).toFixed(1)}`).join("");
      const wrap = node("g", { class: "curve", "data-arm": s.key });
      const g = node("g", { "clip-path": `url(#${spec.clipId})` });
      const path = node("path", {
        d, fill: "none", stroke: s.color, "stroke-width": s.width || 2, "stroke-linejoin": "round", "stroke-linecap": "round",
      });
      if (s.dashed) path.setAttribute("stroke-dasharray", "7 5");
      if (s.opacity) path.setAttribute("opacity", s.opacity);
      const last = s.pts[s.pts.length - 1];
      g.append(path);
      wrap.append(g, node("circle", { cx: x(last[0]), cy: y(last[1]), r: 4, fill: "#fbf9f5", stroke: s.color, "stroke-width": 2.2 }));
      el.append(wrap);
      entries.push({ key: s.key, y: y(last[1]), g: wrap, final: last[1], color: s.color, s });
    });
    // one value at the end of the lines per distinct final (arms that tie share a label), kept 13 px apart
    entries.sort((a, b) => a.y - b.y);
    const labels = [];
    entries.forEach((e) => {
      const text = spec.fmt(e.final);
      const tie = labels.find((l) => l.text === text);
      if (tie) tie.y = Math.min(tie.y, e.y - 8);
      else labels.push({ text, y: e.y - 8, color: e.color });
    });
    for (let i = 1; i < labels.length; i++) {
      if (labels[i].y - labels[i - 1].y < 13) labels[i].y = labels[i - 1].y + 13;
    }
    labels.forEach((l) => {
      el.append(node("text", { x: w - R - 8, y: l.y + 4, "text-anchor": "end", class: "fin", style: `fill:${l.color}` }, l.text));
    });
    // a note inside the plot area: at a data value, a few px below (or above) it
    (spec.notes || []).forEach((n) => {
      el.append(node("text", { x: L + 10, y: y(n.at) + (n.dy || 0), class: "lbl-note" }, n.text));
    });
    entries.forEach((e, i) => {
      const ly = T + 10 + i * 24;
      const g = node("g", { class: "lg", "data-arm": e.key, role: "button", tabindex: "0", "aria-label": `隐藏或恢复 ${e.s.label}` });
      const line = node("line", { x1: w - R + 14, x2: w - R + 40, y1: ly, y2: ly, stroke: e.color, "stroke-width": 2.6 });
      if (e.s.dashed) line.setAttribute("stroke-dasharray", "7 5");
      g.append(line,
        node("text", { x: w - R + 48, y: ly + 1, class: "who", style: `fill:${e.color}` }, e.s.label),
        node("text", { x: w - R + 48, y: ly + 14, class: "meta" }, e.s.meta));
      const toggle = () => {
        if (hidden.has(e.key)) hidden.delete(e.key);
        else hidden.add(e.key);
        e.g.classList.toggle("off", hidden.has(e.key));
        g.classList.toggle("off", hidden.has(e.key));
      };
      g.addEventListener("click", toggle);
      g.addEventListener("keydown", (ev) => {
        if (ev.key === "Enter" || ev.key === " ") {
          ev.preventDefault();
          toggle();
        }
      });
      el.append(g);
    });
  }

  /* ------------------------------------------------------------------ Snake-in-the-Box */

  function renderSnake(doc) {
    const arms = doc.snake.arms;
    const series = ORDER.filter((k) => arms.some((a) => a.arm === k)).map((k) => {
      const a = arms.find((arm) => arm.arm === k);
      return {
        key: k, label: a.label, color: COLOR[k] || "#726c61",
        pts: (a.curve || []).map((p) => [Number(p[0]), Number(p[1])]),
        dashed: k === "agensh_team16_rerun",
        width: a.system === "pulsing" ? 2.8 : 2,
        meta: `${SYSTEM[a.system] || a.system} · ${agents(a.workers)} · 3h`,
      };
    });
    // the axis starts where the arms separate: every one of them is past SNAKE_YMIN by this minute
    const crossed = arms.map((a) => ((a.curve || []).find((p) => Number(p[1]) >= SNAKE_YMIN) || [null])[0]);
    const latest = crossed.length && crossed.every((m) => m !== null) ? Math.max(...crossed.map(Number)) : null;
    lineChart($("#snakeChart"), {
      w: 1000, h: 440, L: 66, R: 214, T: 28, B: 48, xmax: 180, ymin: SNAKE_YMIN, ymax: 3000, fmt, clipId: "clip-snake",
      yTicks: Array.from({ length: 7 }, (_, i) => ({ v: SNAKE_YMIN + i * 200, label: fmt(SNAKE_YMIN + i * 200), axis: i === 0 })),
      xTicks: [[0, "0"], [30, "30m"], [60, "1h"], [90, "1.5h"], [120, "2h"], [150, "2.5h"], [180, "3h"]]
        .map(([v, label]) => ({ v, label })),
      xTitle: "TIME FROM ARM START (minutes · 3h budget)",
      yTitle: "EDGES (exact verifier)",
      notes: latest === null ? [] : [{ text: `纵轴从 ${fmt(SNAKE_YMIN)} 起 · 各臂最晚在 ${latest.toFixed(1)} 分钟越过 ${fmt(SNAKE_YMIN)}，此前一段在图外`, at: 2934, dy: 17 }],
      refs: SNAKE_REFS,
      series,
    });
    snakeTable($("#snakeTable"), doc);
    $("#snakeFacts").innerHTML = snakeFacts(doc).map((li) => `<li>${li}</li>`).join("");
  }

  function snakeTable(el, doc) {
    const arms = doc.snake.arms;
    const th = (doc.snake.thresholds || []).filter((t) => t >= 2000 && t !== 2200 && t !== 2500);
    const best = Math.max(...arms.map((a) => a.final));
    const head = `<tr><th>ARM</th><th class="num">最终边数</th>${th.map((t) => `<th class="num">到 ${fmt(t)}</th>`).join("")}`
      + '<th class="num">最后一次增益</th><th class="num">主线增益</th><th class="num">有增益的 worker</th><th class="num">复核</th></tr>';
    const rows = arms.map((a) => {
      const isBest = a.final === best;
      const v = a.verified;
      return `<tr class="${isBest ? "arm-best" : ""}">`
        + `<td class="armname who">${a.label}<small>${SYSTEM[a.system] || a.system} · ${agents(a.workers)}${a.core_version ? ` · v${a.core_version}` : ""}</small></td>`
        + `<td class="num ${isBest ? "best" : "strong"}">${fmt(a.final)}</td>`
        + th.map((t) => `<td class="num">${mins(a.minutes_to_reach[String(t)])}</td>`).join("")
        + `<td class="num">${mins(a.last_gain_minute)}</td>`
        + `<td class="num">${a.main_gains === null || a.main_gains === undefined ? "—" : a.main_gains}</td>`
        + `<td class="num">${a.workers_with_gain === null || a.workers_with_gain === undefined ? "—" : `${a.workers_with_gain} / ${a.workers}`}</td>`
        + `<td class="num">${v && v.seed_verifier_edges !== null && v.independent_checker !== null ? "两套一致" : "—"}</td></tr>`;
    });
    const waiting = ORDER.filter((k) => PENDING[k] && !arms.some((a) => a.arm === k));
    const pending = waiting.map((k) => `<tr class="pending"><td class="armname who">${PENDING[k].label}<small>${PENDING[k].note}</small></td>`
      + `<td class="num">—</td>${th.map(() => '<td class="num">—</td>').join("")}<td class="num">—</td><td class="num">—</td><td class="num">—</td><td class="num">—</td></tr>`);
    el.innerHTML = `<thead>${head}</thead><tbody>${rows.join("")}${pending.join("")}</tbody>`;
  }

  function snakeFacts(doc) {
    const arms = doc.snake.arms;
    const one = arms.find((a) => a.workers === 1);
    const ranked = arms.slice().sort((a, b) => b.final - a.final);
    const best = ranked[0];
    const checked = arms.filter((a) => a.verified && a.verified.seed_verifier_edges !== null && a.verified.independent_checker !== null);
    const agree = checked.every((a) => a.verified.seed_verifier_edges === a.final && a.verified.independent_checker === a.final);
    const guard = arms.every((a) => a.verified && a.verified.guard_untouched);
    // "clean" means a different thing per runtime: Agensh delivers a git clone with nothing uncommitted;
    // Pulsing has no commits, so its lane files are edited in place and the question is whether anything
    // else changed, and whether the task's own `check.sh final` passes
    const teams = arms.filter((a) => a.system !== "pulsing");
    const pulsing = arms.filter((a) => a.system === "pulsing");
    const teamsClean = teams.length && teams.every((a) => a.verified && a.verified.worktree_clean);
    const pulsingClean = pulsing.length && pulsing.every((a) => a.verified && a.verified.worktree_clean
      && a.verified.check_final_rc === 0);
    const to = (t) => ranked.filter((a) => a.minutes_to_reach[String(t)] !== null && a.minutes_to_reach[String(t)] !== undefined)
      .sort((a, b) => a.minutes_to_reach[String(t)] - b.minutes_to_reach[String(t)])
      .map((a) => `${short(a)} ${mins(a.minutes_to_reach[String(t)])}`).join(" · ");
    const scale = arms.filter((a) => a.system !== "pulsing" && a.arm !== "agensh_team16_rerun").slice().sort((a, b) => a.workers - b.workers)
      .map((a) => `${a.workers} → ${fmt(a.final)}`).join("　·　");
    // the pair that shared one replica at the same time: Agensh team16 again, and Pulsing Core team16
    const pair = ["agensh_team16_rerun", "pulsing_team16"].map((k) => arms.find((a) => a.arm === k)).filter(Boolean);
    const again = arms.find((a) => a.arm === "agensh_team16");
    return [
      `<b>复核</b>　${checked.length} / ${arms.length} 个臂的最终解由两套程序分别判定：题目自带的种子校验器，与独立编写的检查器${agree ? "，两者与上表终值逐一相同" : ""}；守卫文件（校验脚本、起点文件、题面）${guard ? "与各自的起始提交逐文件比对均无改动" : "的比对见复核记录"}${guard && teamsClean ? "；Agensh 各臂的交付工作区干净" : ""}${guard && pulsingClean ? "；Pulsing 的交付目录里 lane 文件与 solution.json 之外无改动，题目自带的 check.sh final 通过" : ""}。`,
      one ? `<b>单 agent</b>　${fmt(one.final)} 边，最后一次增益在 ${one.last_gain_minute.toFixed(1)} 分钟。` : "",
      `<b>最好的一臂</b>　${best.label}：${fmt(best.final)} 边，最后一次增益在 ${best.last_gain_minute.toFixed(1)} 分钟；${best.main_gains} 次主线增益来自 ${best.workers_with_gain} / ${best.workers} 个 worker，其中 ${best.handoffs} 次是不同 worker 之间的接力（相邻两次增益换了人）。`,
      pair.length === 2 ? `<b>并排对照</b>　同一副本、同时起跑、各 ${pair[0].workers} 个 worker：Agensh team16 复跑 ${fmt(pair[0].final)} 边，${pair[1].label}${pair[1].core_version ? ` v${pair[1].core_version}` : ""} ${fmt(pair[1].final)} 边${again ? `（Agensh team16 首次 ${fmt(again.final)}）` : ""}。` : "",
      `<b>到 2,400 边用时</b>　${to(2400)}　　<b>到 2,600 边用时</b>　${to(2600)}`,
      `<b>团队规模</b>　${scale}（standalone 与 Agensh 各队；每点 n = 1）`,
      `<b>在 Arena 的位置</b>　题面基线是 2,934（Taylor 报告 2,938），首页活动流所见最高 2,972。本页各臂都从 1 条边的种子出发、3 小时内最高 ${fmt(best.final)} —— 这是同起点下系统之间的对比，不是榜位声明。`,
      "<b>读法与瑕疵</b>　各臂都跑在同一个 vLLM 副本上，并非彼此隔离；standalone / team8 / team16 三臂同时跑；team32 运行期间（17:06–17:55）有三次小规模冒烟运行重叠，team64 起跑的前 9 分钟与一次 2-worker 诊断运行重叠；team16 复跑与 Pulsing Core team16 并排同机（12/24 21:38 → 12/25 00:38，共用同一副本，各 16 个 worker），两臂的题面只在协作载体上不同（Gitea / PR 对 lane / board，见任务包的 SEED_DIFF.md）；standalone 尾段有 228 s 的错误提示（已核实不影响结果）；team8 的交付分支名与另一运行相撞，已改道做独立验证。",
    ].filter(Boolean);
  }

  /* ------------------------------------------------------------------ Hadamard-51 */

  function renderHadamard(doc) {
    const arms = doc.hadamard.arms;
    // the three Agensh teams land on the same value and overlap: the wider, fainter line is drawn first
    const BAND = { agensh_team64: { width: 5.5, opacity: 0.5 }, agensh_team32: { width: 3.4, opacity: 0.8 }, agensh_team16: { width: 1.9 } };
    const series = arms.filter((a) => Array.isArray(a.curve) && a.curve.length).map((a) => ({
      key: a.arm, label: a.label, color: COLOR[a.arm] || "#726c61",
      pts: a.curve.map((p) => [Number(p[0]), Number(p[1])]),
      width: 2, ...(BAND[a.arm] || {}), meta: `${agents(a.workers)} · ${a.budget}`,
    }));
    lineChart($("#hadamardChart"), {
      w: 1000, h: 420, L: 70, R: 214, T: 28, B: 48, xmax: 3.2, ymin: 42.8, ymax: 43.4, fmt: (v) => v.toFixed(4), clipId: "clip-hadamard",
      yTicks: Array.from({ length: 7 }, (_, i) => ({ v: 42.8 + i * 0.1, label: (42.8 + i * 0.1).toFixed(1), axis: i === 0 })),
      xTicks: [[0, "0"], [0.5, "0.5h"], [1, "1h"], [1.5, "1.5h"], [2, "2h"], [2.5, "2.5h"], [3, "3h"]]
        .map(([v, label]) => ({ v, label })),
      xTitle: "TIME FROM ARM START (hours · 3h budget)",
      yTitle: "log10 |det A| (exact Bareiss)",
      refs: [{ value: doc.hadamard.arena_top, label: "Arena 公开第 1 名 43.3411（仅作参照，未提供给任何臂）", below: true }],
      series,
    });
    hadamardTable($("#hadamardTable"), doc);
    $("#hadamardFacts").innerHTML = hadamardFacts(doc).map((li) => `<li>${li}</li>`).join("");
  }

  function hadamardTable(el, doc) {
    const arms = doc.hadamard.arms;
    const best = Math.max(...arms.map((a) => a.final));
    const head = '<tr><th>ARM</th><th class="num">最终 log₁₀|det A|</th><th class="num">相对起点</th><th class="num">用时</th><th>精确 |det A|（原始 Bareiss verifier 复核）</th></tr>';
    const rows = arms.map((a) => `<tr class="${a.final === best ? "arm-best" : ""}">`
      + `<td class="armname who">${a.label}<small>${SYSTEM[a.arm.replace(/_team\d+.*$/, "")] || "Pulsing Core"}${a.arm.startsWith("agensh") ? ` · ${agents(a.workers)}` : ""}${a.arm.startsWith("pulsing") ? " · v0.1.0 · team16" : ""}</small></td>`
      + `<td class="num ${a.final === best ? "best" : "strong"}">${a.final.toFixed(12)}</td>`
      + `<td class="num">+${a.delta.toFixed(4)}</td>`
      + `<td class="num">${a.budget}</td>`
      + `<td><span class="long">${a.det}</span></td></tr>`);
    el.innerHTML = `<thead>${head}</thead><tbody>${rows.join("")}</tbody>`;
  }

  function hadamardFacts(doc) {
    const arms = doc.hadamard.arms;
    const one = arms.find((a) => a.workers === 1);
    const best = Math.max(...arms.map((a) => a.final));
    const top = arms.filter((a) => a.final === best);
    const pulsing = arms.find((a) => a.arm.startsWith("pulsing"));
    return [
      `<b>起点相同</b>　所有臂从同一个随机 ±1 矩阵出发（log₁₀|det| = ${doc.hadamard.start.toFixed(4)}），没有 leaderboard baseline；模型同为 178 本地的 deepseek-v4.1-flash（high）。`,
      `<b>复核</b>　终值由原始的精确 Bareiss verifier（fraction-free，整数运算）复核；三条 Agensh 交付分支的 <code>verify_hadamard.py</code> / <code>check*.py</code> / <code>starting_matrix.json</code> 均无改动 —— 没有 baseline 泄漏、没有外网。`,
      `<b>16 人已经到顶</b>　${top.map((a) => short(a)).join(" / ")} 得到同一个值 ${best.toFixed(12)}（精确行列式相同；文件哈希不同，是等价构造）。单 agent 跑满 3 小时是 ${one.final.toFixed(4)}，相差 ${(best - one.final).toFixed(4)}。`,
      "<b>* team16 提前结束</b>　team16 在 00:11 <code>teardown (rc=1)</code> 提前结束（31.5 分钟，没有用满 3 小时），交付矩阵已通过独立验证；曲线在该处截断。",
      "<b>排除项</b>　一次把 43.341 解当作种子的试验已排除，不计入任何臂。",
      pulsing ? `<b>Pulsing Core v0.1.0</b>　${pulsing.final.toFixed(4)}（+${pulsing.delta.toFixed(4)}，3 小时预算耗尽），比单 agent 低 ${(one.final - pulsing.final).toFixed(4)}；这里只有终值、没有逐次提升的曲线。更新后的 v0.1.4 还没有在 Hadamard 上重跑过，它在 Snake 上的结果见上一节。` : "",
    ].filter(Boolean);
  }

  /* ------------------------------------------------------------------ the other problems */

  function renderOthers() {
    const items = (BENCH.arena.items || []).filter((p) => !p.measured);
    const group = (list, title, cls, extra) => (list.length
      ? `<div class="gh">${title}</div><div class="chips">${list.map((p) => `<span class="chip"><span class="k ${cls}">${cls}</span>${p.label}`
        + `<span class="d">${extra(p)}</span></span>`).join("")}</div>`
      : "");
    const dir = (p) => (p.dir === "max" ? "maximize" : p.dir === "min" ? "minimize" : "");
    $("#othersList").innerHTML =
      group(items.filter((p) => p.kind === "new"), `New Problems · 未实测 ${items.filter((p) => p.kind === "new").length} 题`, "new", dir)
      + group(items.filter((p) => p.kind === "opt"), `Optimization Problems · 未实测 ${items.filter((p) => p.kind === "opt").length} 题`, "opt", dir)
      + group(BENCH.arena.solved || [], "已解决 · 提交已关闭", "solved", (p) => p.value);
  }

  /* ------------------------------------------------------------------ header, cards, selection */

  function renderHeader(doc) {
    const s = doc.snake.arms;
    const h = doc.hadamard.arms;
    const sOne = s.find((a) => a.workers === 1);
    const sBest = s.slice().sort((a, b) => b.final - a.final)[0];
    const hOne = h.find((a) => a.workers === 1);
    const hBest = Math.max(...h.map((a) => a.final));
    const sP = s.find((a) => a.system === "pulsing");
    const hP = h.find((a) => a.arm.startsWith("pulsing"));
    $("#heroSub").innerHTML = `同一模型 deepseek-v4.1-flash、同一种子、3 小时预算、精确校验器判分，standalone / Agensh / Pulsing Core 逐臂对比，终值全部经独立复核。`
      + `Snake-in-the-Box Q13：单 agent <b>${fmt(sOne.final)}</b> 边 → 最好的团队 <b>${fmt(sBest.final)}</b>（${sBest.label}）；`
      + `Hadamard-51：log₁₀|det| <b>${hOne.final.toFixed(4)}</b> → <b>${hBest.toFixed(4)}</b>（Arena 公开第 1 名 ${doc.hadamard.arena_top.toFixed(4)}）。`
      + (sP ? ` Pulsing Core v${sP.core_version || "0.1.4"} team${sP.workers}（与 Agensh team16 复跑同机并排）<b>${fmt(sP.final)}</b> 边。`
        : " Pulsing Core 在 Snake 上的同协议运行正在进行，复核后更新本页。");

    const card = (cls, k, v, s, m) => `<div class="card ${cls}"><div class="k">${k}</div><div class="v">${v}</div>`
      + `<div class="s">${s}</div>${m ? `<div class="m">${m}</div>` : ""}</div>`;
    const hTop = h.filter((a) => a.final === hBest).map((a) => short(a)).join(" / ");
    $("#cards").innerHTML = [
      card("best", "Snake Q13 · 最好的团队", fmt(sBest.final), `${sBest.label} · 3h · 从 1 条边的种子出发`,
        `${sBest.main_gains} 次主线增益 · ${sBest.workers_with_gain} / ${sBest.workers} 个 worker 有增益`),
      card("", "Snake Q13 · 单 agent", fmt(sOne.final), "standalone · 同模型 · 同种子 · 3h",
        `最后一次增益 ${sOne.last_gain_minute.toFixed(1)} 分钟`),
      sP
        ? card("pulsing", "Snake Q13 · Pulsing Core", fmt(sP.final), `Pulsing Core v${sP.core_version || "0.1.4"} · team${sP.workers} · 3h`, `两套校验器一致`)
        : card("pending", "Snake Q13 · Pulsing Core", "进行中", "Pulsing Core v0.1.4 team16 · 与 Agensh team16 并排同机复跑", "复核后更新本页"),
      card("best", "Hadamard-51 · 最好的团队", hBest.toFixed(4), `log₁₀|det| · ${hTop}`, "精确整数行列式 · 独立复核"),
      card("dim", "Hadamard-51 · Pulsing Core", hP.final.toFixed(4), "Pulsing Core v0.1.0 team16 · 3h 预算耗尽",
        `比单 agent 低 ${(hOne.final - hP.final).toFixed(4)}`),
    ].join("");

    const chosen = new Set((new URLSearchParams(location.search).get("problems") || "")
      .split(",").map((id) => id.trim()).filter(Boolean));
    if (!chosen.size) return;
    const name = (id) => ((BENCH.arena.items || []).find((p) => p.id === id) || {}).label || id;
    const measured = [...chosen].filter((id) => /snake-q13|hadamard-51/.test(id));
    const rest = chosen.size - measured.length;
    const box = $("#selection");
    box.hidden = false;
    box.innerHTML = !measured.length
      ? `所选的 ${chosen.size} 题尚未在本站实测 —— 下面是我们已经测过的两道题（Snake-in-the-Box Q13、Hadamard-51），其余题目的清单在页尾。`
      : `已选 ${chosen.size} 题，其中实测过的有：<b>${measured.map(name).join("、")}</b>（见下）${rest ? `；其余 ${rest} 题尚未实测，清单在页尾` : ""}。`;
  }

  function renderFoot(doc) {
    const waiting = ORDER.filter((k) => PENDING[k] && !doc.snake.arms.some((a) => a.arm === k));
    $("#foot").innerHTML = `<b>数据</b>　Snake：各臂派生轨迹表里的 best-so-far，终值经题目自带的校验器与独立检查器复核；`
      + "Hadamard：Agensh 交付分支的 git 提交与 standalone 日志里的校验时间戳，终值由原始精确 Bareiss verifier 复核。"
      + `页面数据生成于 <b>${doc.generated}</b>${waiting.length ? `；${waiting.map((k) => PENDING[k].label).join("、")} 的结果待复核后补入` : ""}。`
      + "题目名称与说明来自 <a href=\"https://einsteinarena.com\" target=\"_blank\" rel=\"noopener\">einsteinarena.com</a>（2026-12-24 读取）。";
  }

  async function main() {
    renderOthers();
    let doc;
    try {
      const resp = await fetch(`${DATA_URL}?t=${Date.now()}`, { cache: "no-store" });
      if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
      doc = await resp.json();
    } catch (err) {
      $("#heroSub").textContent = `结果数据（${DATA_URL}）没有加载出来：${err.message}`;
      return;
    }
    renderHeader(doc);
    renderSnake(doc);
    renderHadamard(doc);
    renderFoot(doc);
  }

  main();
})();
