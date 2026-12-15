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
  };

  const TASK_HINTS = {
    "commit0/sqlparse": "408/463 on the reference run · hidden acceptance suite",
    "programbench/tinycc": "422/2062 single-agent calibration · ProgramBench",
    "pulsing/interval_merge": "three defects in a 15-line function · fast demo",
  };

  const QUICK_TITLES = {
    "commit0/sqlparse": "SQL parser, as a team.",
    "programbench/tinycc": "TinyCC, as a team.",
    "pulsing/interval_merge": "Interval merge, as a team.",
  };

  const QUICK_REFS = {
    "commit0/sqlparse": "408/463 reference",
    "programbench/tinycc": "422/2062 calibration",
    "pulsing/interval_merge": "7/7 acceptance · fast demo",
  };

  /* Default model: Pulsing's own 30B (Qwen3-Coder-30B-A3B) on the P800 replica.
     A visitor can put their own gateway in the fields; if both are cleared, launch falls back to this. */
  const DEFAULT_MODEL = { modelUrl: "http://10.201.6.48:8717/v1", modelName: "qwen3-coder-30b" };

  const CASE = {
    task: "commit0/sqlparse",
    harness: "codex",
    modelUrl: DEFAULT_MODEL.modelUrl,
    modelName: DEFAULT_MODEL.modelName,
    strategy: "board",
    workers: 8,
    budget: "6h",
    planRequired: false,
    boardRequired: false,
  };

  const cfg = { ...CASE };

  const query = new URLSearchParams(location.search);
  if (query.get("strategy") && STRATEGIES[query.get("strategy")]) {
    cfg.strategy = query.get("strategy");
  }
  if (query.get("task")) cfg.task = query.get("task");
  cfg.workers = Math.max(2, Math.min(12, Number(cfg.workers) || 8));
  if (!["2h", "6h", "12h"].includes(cfg.budget)) cfg.budget = "6h";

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
      ? "留空 = 默认用 Pulsing 后台的 Qwen3-Coder-30B · 填自己的端点会覆盖 · 仅存本浏览器 (per-run codex-home config)"
      : "留空 = 默认用 Pulsing 后台的 Qwen3-Coder-30B · 填自己的端点会覆盖 · ANTHROPIC_BASE_URL per run";
  }

  function setTaskUi() {
    $$("#tasks button").forEach((button) => {
      button.classList.toggle("active", button.dataset.task === cfg.task);
    });
    $("#taskHint").textContent = TASK_HINTS[cfg.task] || "Custom task";
  }

  function setWorkerUi() {
    const slider = $("#workers");
    slider.value = String(cfg.workers);
    const min = Number(slider.min);
    const max = Number(slider.max);
    slider.style.setProperty("--fill", `${((cfg.workers - min) / (max - min)) * 100}%`);
    $("#workersVal").textContent = String(cfg.workers);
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
    const count = cfg.workers;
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
    $("#quickTitle").textContent = QUICK_TITLES[cfg.task] || "A team run.";
    $("#quickDesc").textContent = strategy.desc;
    $("#quickTask").textContent = cfg.task;
    $("#quickHarness").textContent = harnessLabel;
    const isDefaultModel = cfg.modelName === DEFAULT_MODEL.modelName && cfg.modelUrl === DEFAULT_MODEL.modelUrl;
    $("#quickModel").textContent = cfg.modelName
      ? (isDefaultModel ? `${cfg.modelName} · 默认` : cfg.modelName)
      : `默认 ${DEFAULT_MODEL.modelName}`;
    $("#quickTopology").textContent = strategy.label;
    $("#quickTeam").textContent = `${cfg.workers} agents`;
    $("#quickBudget").textContent = cfg.budget;
    $("#quickRef").textContent = QUICK_REFS[cfg.task] || "custom task";
    syncQuickSelect("task", cfg.task, cfg.task);
    syncQuickSelect("harness", cfg.harness, harnessLabel);
    syncQuickSelect("topology", cfg.strategy, strategy.label);
    syncQuickSelect("team", String(cfg.workers), `${cfg.workers} agents`);
    syncQuickSelect("budget", cfg.budget, cfg.budget);
    syncModelSelect();
  }

  function updatePreview() {
    const strategy = STRATEGIES[cfg.strategy] || STRATEGIES.board;
    $("#previewBadge").textContent = strategy.badge;
    $("#previewStrategy").textContent = strategy.label;
    $("#previewDesc").textContent = strategy.desc;
    $("#previewTask").textContent = cfg.task;
    $("#previewHarness").textContent = cfg.harness === "codex" ? "Codex" : "Claude Code";
    $("#previewModel").textContent = cfg.modelName
      ? (cfg.modelName === DEFAULT_MODEL.modelName && cfg.modelUrl === DEFAULT_MODEL.modelUrl ? `${cfg.modelName} · 默认` : cfg.modelName)
      : `默认 ${DEFAULT_MODEL.modelName}`;
    $("#previewTeam").textContent = `${cfg.workers} agents`;
    $("#previewBudget").textContent = cfg.budget;
    renderPreviewNodes();
    setQuickUi();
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
      setTaskUi();
      updatePreview();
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
      if (field === "task") cfg.task = value;
      else if (field === "harness") cfg.harness = value;
      else if (field === "topology") cfg.strategy = value;
      else if (field === "team") cfg.workers = Math.max(2, Math.min(12, Number(value) || 8));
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
  const advancedPanel = $("#advancedPanel");
  const toggleAdvanced = $("#toggleAdvanced");
  const morePanel = $("#morePanel");
  const toggleMore = $("#toggleMore");

  function setMore(open) {
    morePanel.hidden = !open;
    toggleMore.setAttribute("aria-expanded", String(open));
    toggleMore.classList.toggle("is-open", open);
    toggleMore.querySelector("b").textContent = open ? "Hide advanced settings" : "Advanced settings";
  }

  function setAdvanced(open) {
    advancedPanel.hidden = !open;
    $("#quickCase").hidden = open;
    toggleAdvanced.setAttribute("aria-expanded", String(open));
    toggleAdvanced.querySelector("span").textContent = open ? "Hide advanced setup" : "Customize this run";
    if (open) {
      setMore(false);
      requestAnimationFrame(() => advancedPanel.scrollIntoView({ behavior: "smooth", block: "start" }));
    } else {
      setMore(false);
      $("#quickCase").scrollIntoView({ behavior: "smooth", block: "start" });
    }
  }

  toggleAdvanced.addEventListener("click", () => setAdvanced(advancedPanel.hidden));
  $("#closeAdvanced").addEventListener("click", () => setAdvanced(false));
  toggleMore.addEventListener("click", () => setMore(morePanel.hidden));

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
    setTimeout(() => {
      location.href = "console.html?launch=1";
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
