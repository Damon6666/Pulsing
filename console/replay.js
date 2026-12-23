(() => {
  "use strict";

  const $ = (sel, root = document) => root.querySelector(sel);
  const $$ = (sel, root = document) => Array.from(root.querySelectorAll(sel));

  const STATE_LABELS = ["Idle", "Thinking", "Writing", "Reviewing", "Board", "Mailbox"];
  const STATE_VARS = ["--rp-idle", "--rp-thinking", "--rp-writing", "--rp-reviewing", "--rp-board", "--rp-mail"];
  const KIND_VARS = { OPEN: "--rp-ink-2", CLAIM: "--rp-thinking", FINISH: "--rp-writing", RENEW: "--rp-board", RELEASE: "--rp-mail", FACT: "--rp-reviewing" };
  const KIND_ORDER = ["OPEN", "CLAIM", "FINISH", "RENEW", "RELEASE", "FACT"];
  const KIND_LABELS = { OPEN: "OPEN", CLAIM: "CLAIM", FINISH: "FINISH", RENEW: "RENEW", RELEASE: "RELEASE", FACT: "FACT" };
  const reduceMotion = matchMedia("(prefers-reduced-motion: reduce)").matches;

  let META, WORKERS, FRAMES, STATES, COUNTS, TASKS, TASK_BY_NAME, BOARD, MAIL;
  let NBINS = 0, BIN_SEC = 60, N = 0;
  let mailByBin = [], boardByBin = [];
  let currentIndex = 0;
  let playing = false;
  let playFrom = 0, playStart = 0, playSpeed = 1;
  const PLAY_SECONDS = 90;
  let selectedWorker = -1;
  let boardFilter = "all";
  let openTask = null;
  let latestSnapshot = null;

  const fieldCanvas = $("#rpField");
  const fieldCtx = fieldCanvas && fieldCanvas.getContext("2d");
  const commCanvas = $("#rpComm");
  const commCtx = commCanvas && commCanvas.getContext("2d");
  const FIELD = { W: 1400, H: 640, L: 56, R: 18, T: 32, B: 28 };
  const COMM = { W: 900, H: 330 };
  const TL = { W: 1280, H: 250, L: 40, R: 16, T: 16, B: 28 };

  let fieldBase = null;
  let fieldGeom = null;
  let commNodes = [];
  let commNodeByName = new Map();
  let tlGeom = null;

  const cssVar = (name) => getComputedStyle(document.body).getPropertyValue(name).trim();
  const clamp = (v, lo, hi) => Math.max(lo, Math.min(hi, v));
  const pad2 = (n) => String(n).padStart(2, "0");

  function escapeHtml(value) {
    return String(value).replace(/[&<>"']/g, (ch) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[ch]));
  }

  function elapsed(seconds) {
    const s = Math.max(0, Math.round(seconds));
    const h = Math.floor(s / 3600);
    const m = Math.floor((s % 3600) / 60);
    const x = s % 60;
    return `T+${pad2(h)}:${pad2(m)}:${pad2(x)}`;
  }

  function setText(sel, text) {
    const el = $(sel);
    if (el) el.textContent = text;
  }

  function canvasPoint(canvas, event) {
    const rect = canvas.getBoundingClientRect();
    const x = ((event.clientX - rect.left) / rect.width) * canvas.width;
    const y = ((event.clientY - rect.top) / rect.height) * canvas.height;
    return { x, y };
  }

  function showTip(tip, event, html) {
    const wrap = tip.parentElement;
    const rect = wrap.getBoundingClientRect();
    tip.innerHTML = html;
    tip.classList.add("visible");
    const tipRect = tip.getBoundingClientRect();
    const x = event.clientX - rect.left;
    const y = event.clientY - rect.top;
    const maxX = Math.max(4, rect.width - tipRect.width - 4);
    const placeLeft = x > rect.width * 0.62;
    tip.style.left = `${clamp(placeLeft ? x - tipRect.width - 12 : x + 12, 4, maxX)}px`;
    tip.style.top = `${clamp(y + 14, 4, Math.max(4, rect.height - tipRect.height - 4))}px`;
  }

  function hideTip(tip) {
    if (tip) tip.classList.remove("visible");
  }

  function roundRect(ctx, x, y, w, h, r) {
    const radius = Math.min(r, w / 2, h / 2);
    ctx.beginPath();
    ctx.moveTo(x + radius, y);
    ctx.arcTo(x + w, y, x + w, y + h, radius);
    ctx.arcTo(x + w, y + h, x, y + h, radius);
    ctx.arcTo(x, y + h, x, y, radius);
    ctx.arcTo(x, y, x + w, y, radius);
    ctx.closePath();
    ctx.fill();
  }

  function prepare(data) {
    META = data.meta;
    WORKERS = data.workers;
    FRAMES = data.frames;
    BIN_SEC = META.bin_sec || 60;
    NBINS = FRAMES.length;
    N = WORKERS.length;
    STATES = FRAMES.map((frame) => Uint8Array.from(frame.states, (ch) => ch.charCodeAt(0) - 48));
    COUNTS = STATES.map((row) => {
      const counts = [0, 0, 0, 0, 0, 0];
      for (const value of row) counts[value] += 1;
      return counts;
    });
    TASKS = data.tasks.map((task) => ({ ...task }));
    TASK_BY_NAME = new Map(TASKS.map((task) => [task.name, task]));
    BOARD = data.board.slice().sort((a, b) => a.at - b.at);
    MAIL = data.mail.slice().sort((a, b) => a.at - b.at);

    mailByBin = Array.from({ length: NBINS }, () => []);
    for (const msg of MAIL) {
      const b = clamp(Math.floor(msg.at / BIN_SEC), 0, NBINS - 1);
      mailByBin[b].push(msg);
    }
    boardByBin = Array.from({ length: NBINS }, () => []);
    for (const ev of BOARD) {
      const b = clamp(Math.floor(ev.at / BIN_SEC), 0, NBINS - 1);
      boardByBin[b].push(ev);
    }
  }

  function computeSnapshot(t) {
    const snapshot = new Map();
    for (const task of TASKS) {
      snapshot.set(task.name, { status: "open", owner: null, lastAt: null, events: 0 });
    }
    const cumulative = { byKind: {}, board: 0, mail: 0, reopens: 0, claims: 0, renews: 0 };
    for (const kind of KIND_ORDER) cumulative.byKind[kind] = 0;
    for (const ev of BOARD) {
      if (ev.at > t + 1e-6) break;
      cumulative.board += 1;
      cumulative.byKind[ev.kind] = (cumulative.byKind[ev.kind] || 0) + 1;
      if (ev.kind === "CLAIM") cumulative.claims += 1;
      if (ev.kind === "RENEW") cumulative.renews += 1;
      if (ev.kind === "RELEASE" && String(ev.text || "").startsWith("reopened")) cumulative.reopens += 1;
      const rec = snapshot.get(ev.task);
      if (!rec) continue;
      rec.events += 1;
      rec.lastAt = ev.at;
      if (ev.kind === "OPEN") {
        rec.status = "open";
        rec.owner = null;
      } else if (ev.kind === "CLAIM") {
        rec.status = "claimed";
        rec.owner = ev.by;
      } else if (ev.kind === "FINISH") {
        rec.status = "done";
        rec.owner = ev.by;
      } else if (ev.kind === "RELEASE") {
        rec.status = String(ev.text || "").startsWith("reopened") ? "reopened" : "open";
        rec.owner = null;
      }
    }
    for (const msg of MAIL) {
      if (msg.at > t + 1e-6) break;
      cumulative.mail += 1;
    }
    return { tasks: snapshot, cumulative };
  }

  function buildUi() {
    // legend
    const legend = $("#rpLegend");
    if (legend) {
      legend.innerHTML = STATE_LABELS.map((label, idx) => {
        const display = idx === 0 ? "Idle / no session" : label;
        return `<span class="rp-legend-item"><span class="rp-swatch" style="--rp-c:var(${STATE_VARS[idx]})"></span>${escapeHtml(display)}</span>`;
      }).join("");
    }
    const timelineLegend = $("#timelineLegend");
    if (timelineLegend) {
      timelineLegend.innerHTML = STATE_LABELS.slice(1).map((label, idx) => {
        const varName = STATE_VARS[idx + 1];
        return `<span class="rp-legend-item"><span class="rp-swatch" style="--rp-c:var(${varName})"></span>${escapeHtml(label)}</span>`;
      }).join("");
    }
    // scrubber
    const scrubber = $("#rpScrubber");
    if (scrubber) {
      scrubber.max = String(Math.max(0, NBINS - 1));
      scrubber.value = "0";
      scrubber.addEventListener("input", () => {
        const target = Number(scrubber.value) || 0;
        if (playing) {
          playFrom = target;
          playStart = performance.now();
        }
        setIndex(target);
      });
    }
    // board tabs
    const tabs = $("#boardTabs");
    const unitCount = TASKS.filter((task) => task.kind === "unit").length;
    const reviewCount = TASKS.filter((task) => task.kind === "review").length;
    setText("#tabAll", String(TASKS.length));
    setText("#tabUnit", String(unitCount));
    setText("#tabReview", String(reviewCount));
    setText("#tabOther", String(TASKS.length - unitCount - reviewCount));
    if (tabs) {
      tabs.addEventListener("click", (event) => {
        const button = event.target.closest("button[data-filter]");
        if (!button) return;
        boardFilter = button.dataset.filter;
        $$("button[data-filter]", tabs).forEach((btn) => btn.classList.toggle("active", btn === button));
        renderBoardList(latestSnapshot, currentIndex);
      });
    }
    buildBoardList();
    buildKindBars();
    buildTimeline();
    setupFieldInteraction();
    setupCommInteraction();
    setupTimelineInteraction();
    setupDrawer();
    setupControls();
    // provenance
    const parts = [
      `Source: ${META.source}.`,
      META.note,
      `Run ${META.run} · ${META.label} · verdict ${META.verdict} · ${META.wall_seconds}s wall · ${META.agent_seconds}s agent · ${META.session_files} worker sessions · ${Number(META.patch_bytes).toLocaleString("en-US")} patch bytes.`,
      `Board ${META.board_total} records · mailbox ${META.mail_total} messages · ${META.unit_total} units + ${META.review_total} reviews · ${META.bin_sec}s bins.`,
    ];
    setText("#rpProvenance", parts.join(" "));
  }

  function buildBoardList() {
    const list = $("#boardList");
    if (!list) return;
    const rank = { unit: 0, review: 1 };
    const sorted = TASKS.slice().sort((a, b) => {
      const ra = rank[a.kind] ?? 2;
      const rb = rank[b.kind] ?? 2;
      if (ra !== rb) return ra - rb;
      return a.name.localeCompare(b.name);
    });
    list.innerHTML = sorted.map((task) => {
      const kind = task.kind === "unit" || task.kind === "review" ? task.kind : "other";
      const label = task.kind === "unit" || task.kind === "review" ? task.kind : task.kind;
      return `<button class="rp-task-row" type="button" role="listitem" data-task="${escapeHtml(task.name)}" data-kind="${kind}" data-status="open">
        <span class="rp-task-dot" aria-hidden="true"></span>
        <span class="rp-task-name">${escapeHtml(task.name)}</span>
        <span class="rp-task-kind">${escapeHtml(label)}</span>
        <span class="rp-task-state">open</span>
      </button>`;
    }).join("");
    list.addEventListener("click", (event) => {
      const row = event.target.closest(".rp-task-row");
      if (row) openDrawer(row.dataset.task);
    });
  }

  function renderBoardList(snapshot, index) {
    const list = $("#boardList");
    if (!list || !snapshot) return;
    const t = FRAMES[index].at;
    for (const row of $$(".rp-task-row", list)) {
      const rec = snapshot.tasks.get(row.dataset.task) || { status: "open", owner: null };
      row.dataset.status = rec.status;
      const stateEl = row.querySelector(".rp-task-state");
      if (stateEl) stateEl.textContent = rec.owner ? `${rec.status} · ${rec.owner}` : rec.status;
      const kind = row.dataset.kind;
      const visible = boardFilter === "all" || boardFilter === kind;
      row.hidden = !visible;
      row.classList.toggle("is-mine", selectedWorker >= 0 && rec.owner === WORKERS[selectedWorker]);
    }
    const unitDone = TASKS.filter((task) => task.kind === "unit" && snapshot.tasks.get(task.name).status === "done").length;
    const reviewDone = TASKS.filter((task) => task.kind === "review" && snapshot.tasks.get(task.name).status === "done").length;
    const finished = TASKS.filter((task) => snapshot.tasks.get(task.name).status === "done").length;
    setText("#boardStatus", `Units ${unitDone}/${META.unit_total} · Reviews ${reviewDone}/${META.review_total}`);
    setText("#boardChurn", `${snapshot.cumulative.board} of ${META.board_total} records`);
    setText("#boardPill", `${TASKS.length} tasks · ${finished} done`);
    setText("#totFinished", String(finished));
    setText("#totClaims", String(snapshot.cumulative.claims));
    setText("#totReopens", String(snapshot.cumulative.reopens));
    setText("#totRenews", String(snapshot.cumulative.renews));
    setText("#totReviews", String(reviewDone));
    setText("#totRecords", String(snapshot.cumulative.board));
    return { unitDone, reviewDone, finished, t };
  }

  function buildKindBars() {
    const host = $("#kindBars");
    if (!host) return;
    host.innerHTML = KIND_ORDER.map((kind) => (
      `<div class="rp-kind-row" data-kind="${kind}">
        <span class="rp-kind-name">${KIND_LABELS[kind]}</span>
        <span class="rp-kind-track"><span class="rp-kind-fill" style="--rp-k:var(${KIND_VARS[kind]})"></span></span>
        <span class="rp-kind-count">0</span>
      </div>`
    )).join("");
  }

  function renderKindBars(index, cumulative) {
    const host = $("#kindBars");
    if (!host) return;
    const counts = { OPEN: 0, CLAIM: 0, FINISH: 0, RENEW: 0, RELEASE: 0, FACT: 0 };
    const t = FRAMES[index].at;
    const start = t - 4 * BIN_SEC;
    const end = t + BIN_SEC;
    for (const ev of BOARD) {
      if (ev.at >= start && ev.at < end) counts[ev.kind] = (counts[ev.kind] || 0) + 1;
    }
    const total = Object.values(counts).reduce((a, b) => a + b, 0);
    const maxCount = Math.max(6, ...Object.values(counts));
    for (const row of $$(".rp-kind-row", host)) {
      const kind = row.dataset.kind;
      const value = counts[kind] || 0;
      const fill = row.querySelector(".rp-kind-fill");
      if (fill) fill.style.width = `${value ? Math.max(4, (value / maxCount) * 100) : 0}%`;
      const countEl = row.querySelector(".rp-kind-count");
      if (countEl) countEl.textContent = String(value);
    }
    setText("#recordsPill", `${total} record${total === 1 ? "" : "s"} · 5 min`);
    const cum = KIND_ORDER.map((kind) => `${kind.toLowerCase()} ${cumulative.byKind[kind] || 0}`).join(" · ");
    setText("#cumulativeLine", `${cum.board} board · ${cum.mail} mail · ${cum.reopens} reopens · ${cum.claims} claims · ${cum.renews} renewals — ${cum}`);
  }

  // ---- activity field -----------------------------------------------------
  function fieldMetrics() {
    const { W, H, L, R, T, B } = FIELD;
    const colW = (W - L - R) / NBINS;
    const rowH = (H - T - B) / N;
    return { W, H, L, R, T, B, colW, rowH };
  }

  function buildFieldBase() {
    if (!fieldCanvas) return;
    const { W, H, L, R, T, B } = FIELD;
    const { colW, rowH } = fieldMetrics();
    const base = document.createElement("canvas");
    base.width = W;
    base.height = H;
    const ctx = base.getContext("2d");
    const bg = cssVar("--rp-canvas-bg") || "#0c0f15";
    const grid = cssVar("--rp-grid") || "rgba(255,255,255,.07)";
    const muted = cssVar("--rp-muted") || "#7f8798";
    const faint = cssVar("--rp-faint") || "#5c6374";
    const ink = cssVar("--rp-ink") || "#f3f5f9";
    const colors = STATE_VARS.map((name) => cssVar(name));

    ctx.fillStyle = bg;
    ctx.fillRect(0, 0, W, H);

    // alternating lane bands
    for (let i = 0; i < N; i += 2) {
      ctx.fillStyle = "rgba(255,255,255,.016)";
      ctx.fillRect(L, T + i * rowH, W - L - R, rowH);
    }
    // hour grid + labels
    ctx.font = "600 9px ui-monospace, Menlo, Consolas, monospace";
    ctx.textBaseline = "middle";
    for (let h = 0; h <= 6; h++) {
      const bin = Math.min(NBINS - 1, Math.round((h * 3600) / BIN_SEC));
      const x = L + bin * colW;
      ctx.strokeStyle = grid;
      ctx.lineWidth = 1;
      ctx.beginPath();
      ctx.moveTo(x + 0.5, T - 4);
      ctx.lineTo(x + 0.5, H - B + 4);
      ctx.stroke();
      ctx.fillStyle = faint;
      ctx.textAlign = h === 0 ? "left" : h === 6 ? "right" : "center";
      ctx.fillText(`${h}h`, clamp(x, L, W - R), 15);
    }
    // worker labels
    ctx.textAlign = "right";
    ctx.textBaseline = "middle";
    for (let i = 0; i < N; i++) {
      const cy = T + i * rowH + rowH / 2;
      ctx.fillStyle = i === selectedWorker ? ink : muted;
      ctx.font = `${i === selectedWorker ? "600" : "400"} 8.5px ui-monospace, Menlo, Consolas, monospace`;
      ctx.fillText(WORKERS[i], L - 9, cy);
    }
    // cells
    const cellH = Math.max(6, rowH - 5);
    const cellW = Math.max(1.4, colW - 0.45);
    for (let i = 0; i < N; i++) {
      const y = T + i * rowH + (rowH - cellH) / 2;
      for (let b = 0; b < NBINS; b++) {
        const state = STATES[b][i];
        if (state === 0) continue;
        ctx.fillStyle = colors[state] || colors[1];
        ctx.globalAlpha = state === 4 || state === 5 ? 1 : 0.92;
        roundRect(ctx, L + b * colW, y, cellW, cellH, 1.2);
      }
    }
    ctx.globalAlpha = 1;
    fieldBase = base;
  }

  function drawField() {
    if (!fieldCanvas || !fieldCtx || !fieldBase) return;
    const { W, H, L, R, T, B } = FIELD;
    const { colW, rowH } = fieldMetrics();
    fieldCtx.clearRect(0, 0, W, H);
    fieldCtx.drawImage(fieldBase, 0, 0);
    // selected worker outline
    if (selectedWorker >= 0 && selectedWorker < N) {
      const y = T + selectedWorker * rowH + 1;
      fieldCtx.strokeStyle = "rgba(196,185,255,.85)";
      fieldCtx.lineWidth = 1.5;
      fieldCtx.beginPath();
      fieldCtx.roundRect(L - 2, y, W - L - R + 4, rowH - 2, 4);
      fieldCtx.stroke();
    }
    // playhead
    const x = L + (currentIndex + 0.5) * colW;
    fieldCtx.strokeStyle = cssVar("--rp-ink");
    fieldCtx.globalAlpha = 0.72;
    fieldCtx.lineWidth = 1.4;
    fieldCtx.beginPath();
    fieldCtx.moveTo(x, T - 6);
    fieldCtx.lineTo(x, H - B + 6);
    fieldCtx.stroke();
    fieldCtx.globalAlpha = 1;
    fieldCtx.fillStyle = cssVar("--rp-ink");
    fieldCtx.beginPath();
    fieldCtx.moveTo(x - 4, T - 9);
    fieldCtx.lineTo(x + 4, T - 9);
    fieldCtx.lineTo(x, T - 3);
    fieldCtx.closePath();
    fieldCtx.fill();
    // label at playhead
    fieldCtx.font = "600 9px ui-monospace, Menlo, Consolas, monospace";
    fieldCtx.textAlign = "center";
    fieldCtx.textBaseline = "top";
    fieldCtx.fillStyle = cssVar("--rp-ink");
    const label = elapsed(FRAMES[currentIndex].at);
    const labelX = clamp(x, L + 30, W - R - 30);
    fieldCtx.fillText(label, labelX, T + 2);
  }

  function setupFieldInteraction() {
    if (!fieldCanvas) return;
    const tip = $("#rpFieldTip");
    const { L, R, T, B } = FIELD;
    fieldCanvas.addEventListener("mousemove", (event) => {
      const { colW, rowH } = fieldMetrics();
      const pt = canvasPoint(fieldCanvas, event);
      if (pt.x < L || pt.x > FIELD.W - R || pt.y < T || pt.y > FIELD.H - B) {
        hideTip(tip);
        return;
      }
      const b = clamp(Math.floor((pt.x - L) / colW), 0, NBINS - 1);
      const w = clamp(Math.floor((pt.y - T) / rowH), 0, N - 1);
      const state = STATES[b][w];
      showTip(
        tip,
        event,
        `<strong>${WORKERS[w]} · ${elapsed(FRAMES[b].at)}</strong><div class="rp-tip-row"><span class="rp-dot" style="background:var(${STATE_VARS[state]})"></span>${STATE_LABELS[state]}</div>`
      );
    });
    fieldCanvas.addEventListener("mouseleave", () => hideTip(tip));
    fieldCanvas.addEventListener("click", (event) => {
      const { colW, rowH } = fieldMetrics();
      const pt = canvasPoint(fieldCanvas, event);
      if (pt.x < L || pt.x > FIELD.W - R || pt.y < T || pt.y > FIELD.H - B) return;
      const w = clamp(Math.floor((pt.y - T) / rowH), 0, N - 1);
      selectedWorker = selectedWorker === w ? -1 : w;
      buildFieldBase();
      drawField();
      renderBoardList(latestSnapshot, currentIndex);
    });
  }

  // ---- mailbox network -----------------------------------------------------
  function buildCommNodes() {
    const { W, H } = COMM;
    const cx = W / 2;
    const cy = H / 2;
    const rx = W * 0.41;
    const ry = H * 0.39;
    commNodes = [{ name: "director", x: cx, y: cy, isDirector: true, worker: -1 }];
    commNodeByName = new Map([["director", commNodes[0]]]);
    for (let i = 0; i < N; i++) {
      const angle = ((i / N) * Math.PI * 2) - Math.PI / 2;
      const x = cx + Math.cos(angle) * rx;
      const y = cy + Math.sin(angle) * ry;
      const node = { name: WORKERS[i], x, y, isDirector: false, worker: i };
      commNodes.push(node);
      commNodeByName.set(node.name, node);
    }
  }

  function drawComm(index) {
    if (!commCanvas || !commCtx) return;
    const { W, H } = COMM;
    const t = FRAMES[index].at;
    const end = t + BIN_SEC;
    const start = t - 4 * BIN_SEC;
    const bg = cssVar("--rp-canvas-bg") || "#0c0f15";
    const grid = cssVar("--rp-grid") || "rgba(255,255,255,.07)";
    const muted = cssVar("--rp-muted") || "#7f8798";
    const ink = cssVar("--rp-ink") || "#f3f5f9";
    const idle = cssVar("--rp-idle") || "#454c5b";
    const mailColor = cssVar("--rp-mail") || "#fb7185";
    const replyColor = cssVar("--rp-writing") || "#2dd4a7";
    const accent = cssVar("--rp-accent") || "#8b7bff";
    const panel2 = cssVar("--rp-panel-2") || "#171b24";

    commCtx.clearRect(0, 0, W, H);
    commCtx.fillStyle = bg;
    commCtx.fillRect(0, 0, W, H);

    // outer guide ellipse
    const cx = W / 2;
    const cy = H / 2;
    commCtx.strokeStyle = grid;
    commCtx.lineWidth = 1;
    commCtx.beginPath();
    commCtx.ellipse(cx, cy, W * 0.41, H * 0.39, 0, 0, Math.PI * 2);
    commCtx.stroke();
    commCtx.beginPath();
    commCtx.ellipse(cx, cy, W * 0.25, H * 0.24, 0, 0, Math.PI * 2);
    commCtx.stroke();

    const windowMsgs = MAIL.filter((msg) => msg.at >= start && msg.at < end);
    const currentMsgs = MAIL.filter((msg) => msg.at >= t && msg.at < end);
    const involved = new Set();
    const currentInvolved = new Set();

    commCtx.lineCap = "round";
    // faint history of every message sent before the window
    commCtx.strokeStyle = mailColor;
    for (const msg of MAIL) {
      if (msg.at >= start || msg.at >= end) continue;
      const from = commNodeByName.get(msg.from);
      const to = commNodeByName.get(msg.to);
      if (!from || !to) continue;
      commCtx.globalAlpha = 0.065;
      commCtx.lineWidth = 0.7;
      commCtx.beginPath();
      commCtx.moveTo(from.x, from.y);
      commCtx.lineTo(to.x, to.y);
      commCtx.stroke();
    }
    for (const msg of windowMsgs) {
      const from = commNodeByName.get(msg.from);
      const to = commNodeByName.get(msg.to);
      if (!from || !to) continue;
      const isCurrent = msg.at >= t && msg.at < end;
      const age = isCurrent ? 0 : clamp((t - msg.at) / (5 * BIN_SEC), 0, 1);
      const alpha = isCurrent ? 0.95 : 0.55 * (1 - age) + 0.05;
      const isReply = msg.from !== "director";
      const color = isReply ? replyColor : mailColor;
      const dx = to.x - from.x;
      const dy = to.y - from.y;
      const len = Math.hypot(dx, dy) || 1;
      const sign = (from.worker >= 0 ? from.worker : to.worker) % 2 ? 1 : -1;
      const bend = 16 * sign;
      const mx = (from.x + to.x) / 2 - (dy / len) * bend;
      const my = (from.y + to.y) / 2 + (dx / len) * bend;
      commCtx.strokeStyle = color;
      commCtx.globalAlpha = alpha;
      commCtx.lineWidth = isCurrent ? 1.6 : 0.9;
      commCtx.beginPath();
      commCtx.moveTo(from.x, from.y);
      commCtx.quadraticCurveTo(mx, my, to.x, to.y);
      commCtx.stroke();
      if (isCurrent) {
        involved.add(msg.from);
        involved.add(msg.to);
        currentInvolved.add(msg.to);
        currentInvolved.add(msg.from);
      }
    }
    commCtx.globalAlpha = 1;

    // director node
    const director = commNodeByName.get("director");
    const directorCurrent = currentInvolved.has("director");
    commCtx.fillStyle = panel2;
    commCtx.strokeStyle = directorCurrent ? mailColor : accent;
    commCtx.lineWidth = directorCurrent ? 2 : 1.4;
    commCtx.beginPath();
    commCtx.arc(director.x, director.y, 15, 0, Math.PI * 2);
    commCtx.fill();
    commCtx.stroke();
    commCtx.fillStyle = ink;
    commCtx.font = "600 9px ui-monospace, Menlo, Consolas, monospace";
    commCtx.textAlign = "center";
    commCtx.textBaseline = "middle";
    commCtx.fillText("DIR", director.x, director.y + 0.5);
    commCtx.fillStyle = muted;
    commCtx.font = "7px ui-monospace, Menlo, Consolas, monospace";
    commCtx.fillText("director", director.x, director.y + 28);

    // worker nodes + labels
    for (const node of commNodes) {
      if (node.isDirector) continue;
      const active = involved.has(node.name);
      const current = currentInvolved.has(node.name);
      if (active) {
        commCtx.fillStyle = current ? (node.name === "director" ? mailColor : mailColor) : muted;
        commCtx.beginPath();
        commCtx.arc(node.x, node.y, current ? 7.5 : 5.6, 0, Math.PI * 2);
        commCtx.fill();
      } else {
        commCtx.fillStyle = idle;
        commCtx.beginPath();
        commCtx.arc(node.x, node.y, 3.4, 0, Math.PI * 2);
        commCtx.fill();
      }
      if (current) {
        commCtx.strokeStyle = replyColor;
        commCtx.lineWidth = 1;
        commCtx.beginPath();
        commCtx.arc(node.x, node.y, 10.5, 0, Math.PI * 2);
        commCtx.stroke();
      }
      commCtx.fillStyle = active ? ink : muted;
      commCtx.font = `${active ? "600" : "400"} 7px ui-monospace, Menlo, Consolas, monospace`;
      const labelDx = commNodeLabelOffset(node);
      commCtx.textAlign = labelDx.x >= 0 ? "left" : "right";
      commCtx.textBaseline = "middle";
      commCtx.fillText(node.name, node.x + labelDx.x, node.y + labelDx.y);
    }

    setText("#commPill", `${currentMsgs.length} in this minute · ${windowMsgs.length} in 5-min window`);
  }

  function commNodeLabelOffset(node) {
    const cx = COMM.W / 2;
    const cy = COMM.H / 2;
    const dx = node.x - cx;
    const dy = node.y - cy;
    const len = Math.hypot(dx, dy) || 1;
    return { x: (dx / len) * 11, y: (dy / len) * 11 };
  }

  function setupCommInteraction() {
    if (!commCanvas) return;
    const tip = $("#rpCommTip");
    commCanvas.addEventListener("mousemove", (event) => {
      const pt = canvasPoint(commCanvas, event);
      let nearest = null;
      let best = 15;
      for (const node of commNodes) {
        const dist = Math.hypot(node.x - pt.x, node.y - pt.y);
        const radius = node.isDirector ? 18 : 12;
        if (dist < radius && dist < best) {
          best = dist;
          nearest = node;
        }
      }
      if (!nearest) {
        hideTip(tip);
        return;
      }
      const t = FRAMES[currentIndex].at;
      const windowMsgs = MAIL.filter((msg) => msg.at >= t - 4 * BIN_SEC && msg.at < t + BIN_SEC);
      const involved = windowMsgs.filter((msg) => msg.from === nearest.name || msg.to === nearest.name);
      const total = MAIL.filter((msg) => msg.from === nearest.name || msg.to === nearest.name).length;
      const last = involved.length ? involved[involved.length - 1] : null;
      const html = `<strong>${escapeHtml(nearest.name)}</strong>
        <div>${involved.length} message${involved.length === 1 ? "" : "s"} in window · ${total} total</div>
        ${last ? `<div>${escapeHtml(last.from)} → ${escapeHtml(last.to)} · ${escapeHtml(last.subject)}</div>` : `<div>no messages in window</div>`}`;
      showTip(tip, event, html);
    });
    commCanvas.addEventListener("mouseleave", () => hideTip(tip));
  }

  // ---- timeline ------------------------------------------------------------
  function buildTimeline() {
    const svg = $("#rpTimeline");
    if (!svg) return;
    const { W, H, L, R, T, B } = TL;
    const maxActive = Math.max(1, ...COUNTS.map((row) => N - row[0]));
    const maxY = Math.max(8, Math.ceil(maxActive / 4) * 4);
    const xFor = (bin) => L + (bin / Math.max(1, NBINS - 1)) * (W - L - R);
    const yFor = (value) => T + (1 - value / maxY) * (H - T - B);
    tlGeom = { W, H, L, R, T, B, maxY, xFor, yFor };
    const grid = cssVar("--rp-grid") || "rgba(255,255,255,.07)";
    const faint = cssVar("--rp-faint") || "#5c6374";
    const muted = cssVar("--rp-muted") || "#7f8798";
    let html = "";
    // horizontal grid + y labels
    for (let g = 0; g <= 4; g++) {
      const value = Math.round((maxY * g) / 4);
      const y = yFor(value);
      html += `<line x1="${L}" x2="${W - R}" y1="${y.toFixed(1)}" y2="${y.toFixed(1)}" stroke="${grid}" stroke-width="1"/>`;
      html += `<text x="${L - 8}" y="${(y + 3).toFixed(1)}" text-anchor="end" font-size="8" fill="${faint}">${value}</text>`;
    }
    // hourly ticks
    for (let h = 0; h <= 6; h++) {
      const bin = Math.min(NBINS - 1, Math.round((h * 3600) / BIN_SEC));
      const x = xFor(bin);
      html += `<line x1="${x.toFixed(1)}" x2="${x.toFixed(1)}" y1="${T}" y2="${H - B}" stroke="${grid}" stroke-width="1"/>`;
      html += `<text x="${x.toFixed(1)}" y="${H - 9}" text-anchor="${h === 0 ? "start" : h === 6 ? "end" : "middle"}" font-size="8" fill="${faint}">${h}h</text>`;
    }
    // series lines
    for (let s = 1; s < STATE_LABELS.length; s++) {
      const d = COUNTS.map((counts, bin) => `${bin === 0 ? "M" : "L"}${xFor(bin).toFixed(1)},${yFor(counts[s]).toFixed(1)}`).join(" ");
      html += `<path d="${d}" fill="none" stroke="var(${STATE_VARS[s]})" stroke-width="1.5" stroke-linejoin="round" stroke-linecap="round" opacity=".9"/>`;
    }
    html += `<line id="tlMarker" x1="0" x2="0" y1="${T}" y2="${H - B}" stroke="${muted}" stroke-width="1" opacity=".7"/>`;
    for (let s = 1; s < STATE_LABELS.length; s++) {
      html += `<circle class="tl-dot" data-state="${s}" r="2.8" cx="0" cy="0" fill="var(${STATE_VARS[s]})" stroke="${cssVar("--rp-panel")}" stroke-width="1.2"/>`;
    }
    svg.innerHTML = html;
    const peak = Math.max(...COUNTS.map((row) => N - row[0]));
    setText("#peakPill", `peak ${peak} / ${N} active`);
  }

  function updateTimelineMarker(index) {
    if (!tlGeom) return;
    const x = tlGeom.xFor(index);
    const marker = $("#tlMarker");
    if (marker) {
      marker.setAttribute("x1", x.toFixed(1));
      marker.setAttribute("x2", x.toFixed(1));
    }
    for (const dot of $$(".tl-dot")) {
      const state = Number(dot.dataset.state);
      dot.setAttribute("cx", x.toFixed(1));
      dot.setAttribute("cy", tlGeom.yFor(COUNTS[index][state]).toFixed(1));
    }
  }

  function setupTimelineInteraction() {
    const svg = $("#rpTimeline");
    if (!svg) return;
    const tip = $("#rpTimelineTip");
    const binFromEvent = (event) => {
      const rect = svg.getBoundingClientRect();
      const x = ((event.clientX - rect.left) / rect.width) * TL.W;
      const frac = (x - TL.L) / (TL.W - TL.L - TL.R);
      return clamp(Math.round(frac * (NBINS - 1)), 0, NBINS - 1);
    };
    svg.addEventListener("mousemove", (event) => {
      const bin = binFromEvent(event);
      const counts = COUNTS[bin];
      const active = N - counts[0];
      const rows = STATE_LABELS.slice(1).map((label, idx) => (
        `<div class="rp-tip-row"><span class="rp-dot" style="background:var(${STATE_VARS[idx + 1]})"></span>${label} ${counts[idx + 1]}</div>`
      )).join("");
      showTip(tip, event, `<strong>${elapsed(FRAMES[bin].at)} · ${active} active</strong>${rows}`);
    });
    svg.addEventListener("mouseleave", () => hideTip(tip));
    svg.addEventListener("pointerdown", (event) => {
      svg.setPointerCapture?.(event.pointerId);
      const bin = binFromEvent(event);
      if (playing) {
        playFrom = bin;
        playStart = performance.now();
      }
      setIndex(bin);
    });
    svg.addEventListener("pointermove", (event) => {
      if (event.buttons !== 1) return;
      const bin = binFromEvent(event);
      if (playing) {
        playFrom = bin;
        playStart = performance.now();
      }
      setIndex(bin);
    });
  }

  // ---- task drawer ----------------------------------------------------------
  function setupDrawer() {
    const close = $("#drawerClose");
    if (close) close.addEventListener("click", closeDrawer);
    document.addEventListener("keydown", (event) => {
      if (event.key === "Escape") closeDrawer();
    });
  }

  function openDrawer(taskName) {
    openTask = taskName;
    const drawer = $("#taskDrawer");
    if (!drawer) return;
    drawer.hidden = false;
    renderDrawer();
  }

  function closeDrawer() {
    openTask = null;
    const drawer = $("#taskDrawer");
    if (drawer) drawer.hidden = true;
  }

  function renderDrawer() {
    if (!openTask) return;
    const task = TASK_BY_NAME.get(openTask);
    if (!task) return;
    const t = FRAMES[currentIndex].at;
    const snapshot = latestSnapshot;
    const rec = snapshot && snapshot.tasks.get(openTask);
    const kind = task.kind === "unit" ? "UNIT" : task.kind === "review" ? "REVIEW" : task.kind.toUpperCase();
    setText("#drawerKind", kind);
    setText("#drawerTitle", task.name);
    const events = BOARD.filter((ev) => ev.task === openTask);
    const binEnd = FRAMES[currentIndex].at + BIN_SEC - 1e-6;
    const meta = $("#drawerMeta");
    if (meta) {
      const status = rec ? rec.status : "open";
      const owner = rec && rec.owner ? rec.owner : "—";
      const lastAt = rec && rec.lastAt != null ? elapsed(rec.lastAt) : "—";
      meta.innerHTML = `<div><span>status</span><b>${escapeHtml(status)}</b></div>
        <div><span>owner</span><b>${escapeHtml(owner)}</b></div>
        <div><span>events</span><b>${events.length}</b></div>
        <div><span>last event</span><b>${escapeHtml(lastAt)}</b></div>`;
    }
    const host = $("#drawerEvents");
    if (host) {
      host.innerHTML = events.length
        ? events.map((ev) => {
            const future = ev.at > binEnd;
            return `<div class="rp-event${future ? " is-future" : ""}" style="--rp-ev:var(${KIND_VARS[ev.kind] || "--rp-idle"})">
              <div class="rp-event-head"><b>${escapeHtml(ev.kind)}</b><time>${elapsed(ev.at)}</time><span>${escapeHtml(ev.by || "—")}</span></div>
              ${ev.text ? `<div class="rp-event-text">${escapeHtml(ev.text)}</div>` : ""}
              ${ev.evidence ? `<div class="rp-event-evidence">${escapeHtml(ev.evidence)}</div>` : ""}
            </div>`;
          }).join("")
        : `<div class="rp-event" style="--rp-ev:var(--rp-idle)"><div class="rp-event-text">No board events recorded for this task yet.</div></div>`;
    }
  }

  // ---- main state update ----------------------------------------------------
  function setIndex(index) {
    currentIndex = clamp(Math.round(index), 0, NBINS - 1);
    const scrubber = $("#rpScrubber");
    if (scrubber) scrubber.value = String(currentIndex);
    const frame = FRAMES[currentIndex];
    const t = frame.at;
    const binEnd = t + BIN_SEC - 1e-6;
    const counts = COUNTS[currentIndex];
    const active = N - counts[0];
    setText("#kpiActive", String(active));
    setText("#kpiActiveDetail", `of ${N} workers · ${META.bin_sec}s bin`);
    setText("#fieldPill", `${active} active`);
    setText("#rpClock", elapsed(t));

    // board & mailbox counters cover the selected minute, so the snapshot is taken at its end
    const snapshot = computeSnapshot(binEnd);
    latestSnapshot = snapshot;
    const unitDone = TASKS.filter((task) => task.kind === "unit" && snapshot.tasks.get(task.name).status === "done").length;
    const reviewDone = TASKS.filter((task) => task.kind === "review" && snapshot.tasks.get(task.name).status === "done").length;
    setText("#kpiUnits", `${unitDone} / ${META.unit_total}`);
    setText("#kpiUnitsDetail", `reviews ${reviewDone} / ${META.review_total}`);
    const binMail = mailByBin[currentIndex] || [];
    const binBoard = boardByBin[currentIndex] || [];
    setText("#kpiMail", String(binMail.length));
    setText("#kpiMailDetail", `in this minute · ${snapshot.cumulative.mail} total`);
    setText("#kpiBoard", String(binBoard.length));
    setText("#kpiBoardDetail", `in this minute · ${snapshot.cumulative.board} total`);

    renderBoardList(snapshot, currentIndex);
    renderKindBars(currentIndex, snapshot.cumulative);
    drawField();
    drawComm(currentIndex);
    updateTimelineMarker(currentIndex);
    if (openTask) renderDrawer();
  }

  // ---- playback -------------------------------------------------------------
  function setPlaying(on) {
    const button = $("#rpPlay");
    playing = on;
    if (button) {
      button.classList.toggle("is-playing", on);
      button.textContent = on ? "❚❚ Pause" : "▶ Play";
      button.setAttribute("aria-label", on ? "Pause replay" : "Play replay");
    }
  }

  function animation(now) {
    if (!playing) return;
    const elapsedSec = ((now - playStart) / 1000) * playSpeed;
    const progress = playFrom + (elapsedSec / PLAY_SECONDS) * Math.max(1, NBINS - 1);
    if (progress >= NBINS - 1) {
      setIndex(NBINS - 1);
      setPlaying(false);
      return;
    }
    setIndex(Math.floor(progress));
    requestAnimationFrame(animation);
  }

  function startPlayback() {
    if (currentIndex >= NBINS - 1) setIndex(0);
    playFrom = currentIndex;
    playStart = performance.now();
    setPlaying(true);
    requestAnimationFrame(animation);
  }

  function setupControls() {
    const playButton = $("#rpPlay");
    if (playButton) {
      playButton.addEventListener("click", () => {
        if (playing) setPlaying(false);
        else startPlayback();
      });
    }
    const speed = $("#rpSpeed");
    if (speed) {
      speed.addEventListener("change", () => {
        playSpeed = Number(speed.value) || 1;
        if (playing) {
          playFrom = currentIndex;
          playStart = performance.now();
        }
      });
    }
    const theme = $("#rpTheme");
    if (theme) {
      theme.addEventListener("click", () => {
        const next = document.body.dataset.theme === "light" ? "dark" : "light";
        document.body.dataset.theme = next;
        theme.textContent = next === "light" ? "Dark theme" : "Light theme";
        buildFieldBase();
        drawField();
        drawComm(currentIndex);
      });
    }
  }

  async function init() {
    try {
      const response = await fetch("data/pulsing-replay.json", { cache: "no-cache" });
      if (!response.ok) throw new Error(`HTTP ${response.status}`);
      const data = await response.json();
      prepare(data);
      const params = new URLSearchParams(location.search);
      if (params.get("theme") === "light") {
        document.body.dataset.theme = "light";
        const themeButton = $("#rpTheme");
        if (themeButton) themeButton.textContent = "Dark theme";
      }
      buildCommNodes();
      buildUi();
      buildFieldBase();
      const startBin = parseInt(params.get("bin") || "0", 10);
      setIndex(Number.isFinite(startBin) ? startBin : 0);
    } catch (error) {
      const footer = $("#rpProvenance");
      if (footer) footer.textContent = `Could not load replay data (data/pulsing-replay.json): ${error.message}`;
      const hero = $(".rp-subtitle");
      if (hero) hero.textContent = "Replay data could not be loaded.";
    }
  }

  init();
})();
