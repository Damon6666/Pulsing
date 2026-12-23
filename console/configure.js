(() => {
  "use strict";

  const $ = (sel, root = document) => root.querySelector(sel);
  const $$ = (sel, root = document) => Array.from(root.querySelectorAll(sel));

  const STRATEGIES = {
    orchestrated: {
      badge: "DIRECTED",
      label: "Orchestrated / Directed",
      desc: "A director program sends one letter per round. A writer implements, reviewers return CLEAN or NEEDS_FIX, and the change goes back until acceptance passes.",
      core: "DIRECTOR",
    },
    board: {
      badge: "EMERGENT",
      label: "Board / Emergent",
      desc: "A shared board is the work list. Workers claim items, finish with evidence, and a lease that runs out puts the item back for another worker.",
      core: "BOARD",
    },
    planner: {
      badge: "PLANNER",
      label: "Planner / Decomposition",
      desc: "A planner reads the repository and writes plan.md plus a unit list. The director dispatches those units, then reviewers check the result.",
      core: "PLANNER",
    },
    pool: {
      badge: "POOL",
      label: "Pool / Scaling",
      desc: "Pooled mode: N lightweight workers, one model stream each. Every unit is one model call, one file write and one test run — retry once on failure.",
      core: "POOL",
    },
  };

  const TASK_HINTS = {
    "pulsing/science-scaling": "物质科学 10 题 · 每题 10 条研究路线 · 化学 3 / 材料 3 / 物理 2 / 地球 2",
    "pulsing/scaling-simple": "80,000 个单元 · 800,000 个一行函数 · 单 agent 0.6% → 1,024 个 agent 74.9%（122 倍）",
    "pulsing/scaling-hard": "60,000 个单元 · 30 个多步模板 · 单 agent 0.5% → 1,024 个 agent 83.3%（172 倍）",
    "commit0/sqlparse": "408/463 on the reference run · hidden acceptance suite",
    "programbench/tinycc": "422/2062 single-agent calibration · ProgramBench",
    "pulsing/interval_merge": "three defects in a 15-line function · fast demo",
  };

  const TASK_LABELS = {
    "pulsing/science-scaling": "科学创意生成 · 10 题",
    "pulsing/scaling-simple": "简单版 · 80,000 个单元",
    "pulsing/scaling-hard": "多步推理版 · 60,000 个单元",
    "commit0/sqlparse": "commit0 / sqlparse",
    "programbench/tinycc": "ProgramBench / tinycc",
    "pulsing/interval_merge": "interval merge",
  };

  const TASK_DESCS = {
    "pulsing/science-scaling": "物质科学 10 题（化学 3 · 材料 3 · 物理 2 · 地球 2）：每题给出 1 个开放研究问题与文献截止日期，要求提出 10 条彼此有实质区别、可以独立发展的研究路线（idea），每条需说明核心主张与检验方法。推荐 agent 数：100。",
    "pulsing/scaling-simple": "池化模式：1,024 个 agent = 1,024 条模型流；每单元一次模型调用 + 写文件 + 跑测试（不过带报错重试一次）。单 agent 0.6% → 1,024 个 agent 74.9%。",
    "pulsing/scaling-hard": "池化模式：1,024 个 agent = 1,024 条模型流；每单元一次模型调用 + 写文件 + 跑测试。单 agent 0.5% → 1,024 个 agent 83.3%。",
  };

  // the scaling tasks run on the pool mode and launch into their scaling demo page
  // (scale.html for the two unit tasks, science.html for the ms10 science-idea task)
  const SCALING_TASK = {
    "pulsing/science-scaling": "science",
    "pulsing/scaling-simple": "easy",
    "pulsing/scaling-hard": "hard",
  };
  // the scaling tasks were measured at fixed agent counts only — the TEAM list offers exactly those
  const SCALING_LEVELS_BY_TASK = {
    "pulsing/science-scaling": [1, 8, 100],
    "pulsing/scaling-simple": [1, 8, 64, 256, 512, 1024],
    "pulsing/scaling-hard": [1, 8, 64, 256, 512, 1024],
  };
  const levelsFor = (task) => SCALING_LEVELS_BY_TASK[task] || [1, 8, 64, 256, 512, 1024];
  const TEAM_LEVELS = [2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12];

  function teamLabel(n) {
    return n === 1 ? "1 agent" : `${n.toLocaleString("en-US")} agents`;
  }

  const QUICK_TITLES = {
    "pulsing/science-scaling": "科学创意生成：10 题。",
    "pulsing/scaling-simple": "简单版：80,000 个单元，1,024 个 agent。",
    "pulsing/scaling-hard": "多步推理版：60,000 个单元，1,024 个 agent。",
    "commit0/sqlparse": "SQL parser, as a team.",
    "programbench/tinycc": "TinyCC, as a team.",
    "pulsing/interval_merge": "Interval merge, as a team.",
  };

  const QUICK_REFS = {
    "pulsing/science-scaling": "54.0 vs 44.7 @ 100 agents",
    "pulsing/scaling-simple": "74.9% @ 1,024 agents",
    "pulsing/scaling-hard": "83.3% @ 1,024 agents",
    "commit0/sqlparse": "408/463 reference",
    "programbench/tinycc": "422/2062 calibration",
    "pulsing/interval_merge": "7/7 acceptance · fast demo",
  };

  /* Default model: DeepSeek-V4.1-Flash on the 178 backend (OpenAI-compatible vLLM endpoint).
     A visitor can put their own gateway in the fields; if both are cleared, launch falls back to this. */
  const DEFAULT_MODEL = { modelUrl: "http://10.140.66.178:8000/v1", modelName: "deepseek-v4.1-flash" };

  const CASE = {
    task: "pulsing/science-scaling",
    harness: "codex",
    modelUrl: DEFAULT_MODEL.modelUrl,
    modelName: DEFAULT_MODEL.modelName,
    strategy: "pool",
    workers: 100,
    budget: "2h",
    planRequired: false,
    boardRequired: false,
    unitGate: false,
    oracleGate: false,
  };

  const cfg = { ...CASE };

  const query = new URLSearchParams(location.search);
  if (query.get("task")) cfg.task = query.get("task");
  if (query.get("strategy") && STRATEGIES[query.get("strategy")]) {
    cfg.strategy = query.get("strategy");
  }
  // TEAM is a free numeric input: ?workers=N (or ?agents=N) wins; otherwise the task default applies
  const qWorkers = parseInt(query.get("workers") || query.get("agents") || "", 10);
  const qAgents = Number.isFinite(qWorkers) && qWorkers >= 1 ? Math.min(100000, qWorkers) : null;
  if (SCALING_TASK[cfg.task]) {
    const lv = levelsFor(cfg.task);
    cfg.workers = qAgents !== null ? qAgents : lv[lv.length - 1];
    if (cfg.task === "pulsing/science-scaling") {
      if (!["2h", "6h", "12h"].includes(cfg.budget)) cfg.budget = "2h";
    } else if (!["15m", "2h", "6h", "12h"].includes(cfg.budget)) {
      cfg.budget = "15m";
    }
    if (cfg.strategy !== "pool") cfg.strategy = "pool";
  } else {
    if (cfg.strategy === "pool") cfg.strategy = "board";
    cfg.workers = qAgents !== null ? qAgents : 8;
    if (!["2h", "6h", "12h"].includes(cfg.budget)) cfg.budget = "6h";
  }

  // a task change brings its own topology / team / budget defaults
  function applyTaskDefaults() {
    if (SCALING_TASK[cfg.task]) {
      const lv = levelsFor(cfg.task);
      cfg.strategy = "pool";
      cfg.workers = lv[lv.length - 1];
      cfg.budget = cfg.task === "pulsing/science-scaling" ? "2h" : "15m";
    } else {
      if (cfg.strategy === "pool") cfg.strategy = "board";
      cfg.workers = 8;
      cfg.budget = "6h";
    }
  }

  function setHarnessUi() {
    const codex = cfg.harness === "codex";
    $$("#harness button").forEach((button) => {
      button.classList.toggle("active", button.dataset.harness === cfg.harness);
    });
    $("#harnessHint").textContent = codex
      ? "codex exec --json · mailbox + board as MCP servers"
      : "claude --print --output-format stream-json · MCP via --mcp-config";
    $("#wirePill").textContent = codex ? "/responses" : "/v1/messages";
    $("#modelHint").textContent = codex
      ? "留空 = 默认用 178 后端的 DeepSeek-V4.1-Flash · 填自己的端点会覆盖 · 仅存本浏览器 (per-run codex-home config)"
      : "留空 = 默认用 178 后端的 DeepSeek-V4.1-Flash · 填自己的端点会覆盖 · ANTHROPIC_BASE_URL per run";
  }

  function setTaskUi() {
    $$("#tasks button").forEach((button) => {
      button.classList.toggle("active", button.dataset.task === cfg.task);
    });
    $("#taskHint").textContent = TASK_HINTS[cfg.task] || "Custom task";
  }

  function setWorkerUi() {
    const slider = $("#workers");
    if (slider) {
      const min = Number(slider.min);
      const max = Number(slider.max);
      const shown = Math.max(min, Math.min(max, cfg.workers));
      slider.value = String(shown);
      slider.style.setProperty("--fill", `${((shown - min) / (max - min)) * 100}%`);
      // the slider is 2..12 (small team flow); the number field accepts any positive integer
      slider.disabled = !!SCALING_TASK[cfg.task];
    }
    const num = $("#workersNum");
    if (num) {
      const want = String(cfg.workers);
      if (num.value !== want && document.activeElement !== num) num.value = want;
    }
    const val = $("#workersVal");
    if (val) val.textContent = cfg.workers.toLocaleString("en-US");
  }

  function syncTeamOptions() {
    // the TEAM quick field is a free numeric input (#quickAgents): mirror cfg.workers into it
    const input = $("#quickAgents");
    if (!input) return;
    const want = String(cfg.workers);
    if (input.value !== want && document.activeElement !== input) input.value = want;
  }

  function setStrategyUi() {
    $$("#strategies .strategy").forEach((button) => {
      button.classList.toggle("active", button.dataset.strategy === cfg.strategy);
    });
  }

  function setBudgetUi() {
    $$("#budget button").forEach((button) => {
      button.classList.toggle("active", button.dataset.budget === cfg.budget);
    });
  }

  function setToggleUi() {
    $$("[data-toggle]").forEach((button) => {
      button.setAttribute("aria-pressed", String(!!cfg[button.dataset.toggle]));
    });
  }

  function renderPreviewNodes() {
    const stage = $("#previewStage");
    const core = $("#previewCore");
    if (!stage || !core) return;
    $$(".pv-node", stage).forEach((node) => node.remove());
    const strategy = STRATEGIES[cfg.strategy] || STRATEGIES.board;
    core.textContent = strategy.core;
    const count = Math.min(cfg.workers, 48);
    const rx = 38;
    const ry = 34;
    for (let i = 0; i < count; i++) {
      const angle = ((360 / count) * i - 90) * (Math.PI / 180);
      const node = document.createElement("span");
      node.className = `pv-node${i < 2 ? " hot" : ""}`;
      node.textContent = `w${i + 1}`;
      node.style.left = `${50 + rx * Math.cos(angle)}%`;
      node.style.top = `${50 + ry * Math.sin(angle)}%`;
      stage.appendChild(node);
    }
  }

  function syncQuickSelect(field, value, label) {
    const select = $(`.quick-select[data-quick="${field}"]`);
    if (!select) return;
    if (!Array.from(select.options).some((option) => option.value === value)) {
      select.add(new Option(label || value, value));
    }
    select.value = value;
  }

  function syncModelSelect() {
    const select = $('.quick-select[data-quick="model"]');
    if (!select) return;
    Array.from(select.querySelectorAll("option[data-user-model]")).forEach((option) => option.remove());
    const name = cfg.modelName.trim();
    if (name) {
      const option = new Option(name, name);
      option.dataset.userModel = "1";
      select.add(option);
      select.value = name;
    } else {
      select.value = "";
    }
  }

  function setQuickUi() {
    const strategy = STRATEGIES[cfg.strategy] || STRATEGIES.board;
    const harnessLabel = cfg.harness === "codex" ? "Codex" : "Claude Code";
    const quickTitle = $("#quickTitle");
    if (quickTitle) quickTitle.textContent = QUICK_TITLES[cfg.task] || "A team run.";
    const quickDesc = $("#quickDesc");
    if (quickDesc) quickDesc.textContent = TASK_DESCS[cfg.task] || strategy.desc;
    const quickTask = $("#quickTask");
    if (quickTask) quickTask.textContent = TASK_LABELS[cfg.task] || cfg.task;
    $("#quickHarness").textContent = harnessLabel;
    const isDefaultModel = cfg.modelName === DEFAULT_MODEL.modelName && cfg.modelUrl === DEFAULT_MODEL.modelUrl;
    $("#quickModel").textContent = cfg.modelName
      ? (isDefaultModel ? `${cfg.modelName} · 默认` : cfg.modelName)
      : `默认 ${DEFAULT_MODEL.modelName}`;
    $("#quickTopology").textContent = strategy.label;
    const teamInput = $("#quickAgents");
    if (teamInput) teamInput.value = String(cfg.workers);
    $("#quickBudget").textContent = cfg.budget;
    $("#quickRef").textContent = QUICK_REFS[cfg.task] || "custom task";
    syncQuickSelect("task", cfg.task, cfg.task);
    syncQuickSelect("harness", cfg.harness, harnessLabel);
    syncQuickSelect("topology", cfg.strategy, strategy.label);
    syncTeamOptions();
    syncQuickSelect("budget", cfg.budget, cfg.budget);
    syncModelSelect();
  }

  function setStackText(id, text) {
    const el = $(id);
    if (el) el.textContent = text;
  }

  // The five layers of a run: orchestration / verification / execution / capacity / model.
  // Each layer reads the current configuration, so the stack updates as the form changes.
  function updateStack() {
    if (!$("#stackCard")) return;
    const strategy = STRATEGIES[cfg.strategy] || STRATEGIES.board;
    const isDefaultModel = cfg.modelName === DEFAULT_MODEL.modelName && cfg.modelUrl === DEFAULT_MODEL.modelUrl;
    const modelText = cfg.modelName
      ? (isDefaultModel ? `${cfg.modelName} · 默认` : cfg.modelName)
      : `默认 ${DEFAULT_MODEL.modelName}`;
    setStackText("#stackModel", modelText);
    setStackText("#advModelState", modelText);

    const ep = (cfg.modelUrl || DEFAULT_MODEL.modelUrl).replace(/^https?:\/\//i, "").replace(/\/.*$/, "");
    setStackText("#stackCapacity", `${cfg.workers} agents · ${cfg.budget} · 1 endpoint (${ep})`);
    const n = Number(cfg.workers) || 0;
    const over = n > 32;
    const capText = over
      ? `${n} agents on one endpoint: a single 8-GPU replica saturates past ~32 (32 → no queue; 128 → about 2/3 timeouts). Add replicas or backpressure.`
      : "≤ 32 concurrent agents per model replica is the sweet spot (32: no queue).";
    ["#stackCapacityHint", "#capacityHint"].forEach((sel) => {
      const el = $(sel);
      if (!el) return;
      el.textContent = capText;
      el.classList.toggle("warn", over);
    });

    const execText = `${cfg.harness === "codex" ? "Codex" : "Claude Code"} · sandbox (bwrap) · mailbox + board MCP`;
    setStackText("#stackExecution", execText);
    setStackText("#advExecState", execText);

    const verify = ["check.sh (interface / smoke / oracle samples)"];
    verify.push(cfg.unitGate ? "unit gate on" : "unit gate off");
    verify.push(cfg.oracleGate ? "oracle gate on" : "oracle gate off");
    if (cfg.planRequired) verify.push("planner gate on");
    if (cfg.boardRequired) verify.push("board gate on");
    setStackText("#stackVerify", verify.join(" · "));

    const orchText = `${strategy.label} · ${teamLabel(cfg.workers)}`;
    setStackText("#stackOrchestration", orchText);
    setStackText("#advOrchState", orchText);
  }

  function updatePreview() {
    const strategy = STRATEGIES[cfg.strategy] || STRATEGIES.board;
    $("#previewBadge").textContent = strategy.badge;
    $("#previewStrategy").textContent = strategy.label;
    $("#previewDesc").textContent = strategy.desc;
    $("#previewTask").textContent = TASK_LABELS[cfg.task] || cfg.task;
    $("#previewHarness").textContent = cfg.harness === "codex" ? "Codex" : "Claude Code";
    $("#previewModel").textContent = cfg.modelName
      ? (cfg.modelName === DEFAULT_MODEL.modelName && cfg.modelUrl === DEFAULT_MODEL.modelUrl ? `${cfg.modelName} · 默认` : cfg.modelName)
      : `默认 ${DEFAULT_MODEL.modelName}`;
    $("#previewTeam").textContent = teamLabel(cfg.workers);
    $("#previewBudget").textContent = cfg.budget;
    setWorkerUi();
    renderPreviewNodes();
    setQuickUi();
    updateStack();
  }

  function refresh() {
    setTaskUi();
    setHarnessUi();
    setStrategyUi();
    setWorkerUi();
    setBudgetUi();
    setToggleUi();
    $("#modelUrl").value = cfg.modelUrl;
    $("#modelName").value = cfg.modelName;
    updatePreview();
  }

  $$("#tasks button").forEach((button) => {
    button.addEventListener("click", () => {
      cfg.task = button.dataset.task;
      applyTaskDefaults();
      refresh();
    });
  });
  $$("#harness button").forEach((button) => {
    button.addEventListener("click", () => {
      cfg.harness = button.dataset.harness;
      setHarnessUi();
      updatePreview();
    });
  });
  $("#modelUrl").addEventListener("input", (event) => {
    cfg.modelUrl = event.target.value.trim();
    updatePreview();
  });
  $("#modelName").addEventListener("input", (event) => {
    cfg.modelName = event.target.value.trim();
    updatePreview();
  });
  $$("#strategies .strategy").forEach((button) => {
    button.addEventListener("click", () => {
      cfg.strategy = button.dataset.strategy;
      setStrategyUi();
      updatePreview();
    });
  });
  $("#workers").addEventListener("input", (event) => {
    if (SCALING_TASK[cfg.task]) return;           // scaling tasks: use the TEAM dropdown
    cfg.workers = Math.max(2, Math.min(12, Number(event.target.value) || 8));
    setWorkerUi();
    updatePreview();
  });
  $$("#budget button").forEach((button) => {
    button.addEventListener("click", () => {
      cfg.budget = button.dataset.budget;
      setBudgetUi();
      updatePreview();
    });
  });
  $$(".quick-select").forEach((select) => {
    select.addEventListener("change", () => {
      const field = select.dataset.quick;
      const value = select.value;
      if (field === "model") {
        if (value === "__custom__") {
          setAdvanced(true);
          setQuickUi();
          setTimeout(() => {
            const target = cfg.modelUrl.trim() ? $("#modelName") : $("#modelUrl");
            target.focus();
            target.select?.();
          }, 420);
        } else if (value) {
          cfg.modelName = value;
          refresh();
        }
        return;
      }
      if (field === "task") { cfg.task = value; applyTaskDefaults(); }
      else if (field === "harness") cfg.harness = value;
      else if (field === "topology") cfg.strategy = value;
      else if (field === "team") cfg.workers = SCALING_TASK[cfg.task]
        ? (Number(value) || levelsFor(cfg.task).slice(-1)[0])
        : Number(value) || 8;
      else if (field === "budget") cfg.budget = value;
      refresh();
    });
  });
  $$("[data-toggle]").forEach((button) => {
    button.addEventListener("click", () => {
      cfg[button.dataset.toggle] = !cfg[button.dataset.toggle];
      setToggleUi();
      updatePreview();
    });
  });
  // TEAM (agents) is a free numeric input: accept any positive integer
  const teamAgentsInput = $("#quickAgents");
  if (teamAgentsInput) {
    teamAgentsInput.addEventListener("input", () => {
      const n = parseInt(teamAgentsInput.value, 10);
      if (Number.isFinite(n) && n >= 1) {
        cfg.workers = Math.min(100000, n);
        updatePreview();
      }
    });
    const commitAgents = () => {
      let n = parseInt(teamAgentsInput.value, 10);
      if (!Number.isFinite(n) || n < 1) n = SCALING_TASK[cfg.task] ? levelsFor(cfg.task).slice(-1)[0] : 8;
      cfg.workers = Math.min(100000, n);
      teamAgentsInput.value = String(cfg.workers);
      updatePreview();
    };
    teamAgentsInput.addEventListener("change", commitAgents);
    teamAgentsInput.addEventListener("blur", commitAgents);
    teamAgentsInput.addEventListener("keydown", (event) => {
      if (event.key === "Enter") { event.preventDefault(); teamAgentsInput.blur(); }
    });
    // clicking anywhere on the TEAM cell focuses + selects the number (the input itself is small)
    const teamCell = teamAgentsInput.closest(".quick-pick");
    if (teamCell) {
      teamCell.addEventListener("click", (event) => {
        if (event.target !== teamAgentsInput) {
          teamAgentsInput.focus();
          teamAgentsInput.select();
        }
      });
    }
  }
  const workersNum = $("#workersNum");
  if (workersNum) {
    workersNum.addEventListener("input", () => {
      const n = parseInt(workersNum.value, 10);
      if (Number.isFinite(n) && n >= 1) {
        cfg.workers = Math.min(100000, n);
        updatePreview();
      }
    });
    const commitWorkers = () => {
      let n = parseInt(workersNum.value, 10);
      if (!Number.isFinite(n) || n < 1) n = SCALING_TASK[cfg.task] ? levelsFor(cfg.task).slice(-1)[0] : 8;
      cfg.workers = Math.min(100000, n);
      workersNum.value = String(cfg.workers);
      updatePreview();
    };
    workersNum.addEventListener("change", commitWorkers);
    workersNum.addEventListener("blur", commitWorkers);
    workersNum.addEventListener("keydown", (event) => {
      if (event.key === "Enter") { event.preventDefault(); workersNum.blur(); }
    });
  }

  const advancedPanel = $("#advancedPanel");
  const toggleAdvanced = $("#toggleAdvanced");

  function setAdvanced(open) {
    advancedPanel.hidden = !open;
    $("#quickCase").hidden = open;
    toggleAdvanced.setAttribute("aria-expanded", String(open));
    toggleAdvanced.querySelector("span").textContent = open ? "收起高级配置" : "高级配置";
    if (open) {
      requestAnimationFrame(() => advancedPanel.scrollIntoView({ behavior: "smooth", block: "start" }));
    } else {
      $("#quickCase").scrollIntoView({ behavior: "smooth", block: "start" });
    }
  }

  toggleAdvanced.addEventListener("click", () => setAdvanced(advancedPanel.hidden));
  $("#closeAdvanced").addEventListener("click", () => setAdvanced(false));

  function launchRun(button) {
    let url = cfg.modelUrl.trim();
    let name = cfg.modelName.trim();
    if (!url && !name) {
      // nothing configured: fall back to the Pulsing 30B backend
      url = DEFAULT_MODEL.modelUrl;
      name = DEFAULT_MODEL.modelName;
    }
    if (!url || !/^https?:\/\//i.test(url)) {
      if (advancedPanel.hidden) setAdvanced(true);
      $("#modelUrl").focus();
      $("#modelHint").textContent = "Enter your own http:// or https:// gateway URL.";
      $("#modelHint").style.color = "var(--rose)";
      return;
    }
    if (!name) {
      if (advancedPanel.hidden) setAdvanced(true);
      $("#modelName").focus();
      $("#modelHint").textContent = "Enter the model name for your gateway.";
      $("#modelHint").style.color = "var(--rose)";
      return;
    }
    const payload = {
      ...cfg,
      modelUrl: url,
      launchedAt: new Date().toISOString(),
    };
    try {
      localStorage.setItem("pulsing-config", JSON.stringify(payload));
    } catch {
      /* private mode: the console will fall back to defaults */
    }
    button.classList.add("running");
    button.querySelector(".start-label").textContent = "Launching…";
    $$("#quickLaunch, #launch, [data-launch]").forEach((el) => { el.disabled = true; });
    const levels = levelsFor(cfg.task);
    const agents = Math.max(1, Math.round(Number(cfg.workers) || 0));
    // scale.html only holds the six measured bands → snap to the nearest band (log distance)
    const near = levels.reduce((a, b) =>
      Math.abs(Math.log(b) - Math.log(agents)) < Math.abs(Math.log(a) - Math.log(agents)) ? b : a, levels[0]);
    const target = SCALING_TASK[cfg.task]
      ? (cfg.task === "pulsing/science-scaling"
        ? `science.html?level=${agents}&agents=${agents}&live=1`
        : `scale.html?task=${SCALING_TASK[cfg.task]}&level=${near}`)
      : "console.html?launch=1";
    setTimeout(() => {
      location.href = target;
    }, 420);
  }

  $("#quickLaunch").addEventListener("click", () => launchRun($("#quickLaunch")));
  $("#launch").addEventListener("click", () => launchRun($("#launch")));
  $$("[data-launch]").forEach((button) => {
    button.addEventListener("click", () => launchRun(button));
  });

  refresh();
  if (query.get("advanced") === "1") setAdvanced(true);
})();
