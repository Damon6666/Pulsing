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

  const SCIENCE10_ITEMS = [
  {
    "id": "chem-01_L2",
    "label": "镍催化多组分烯烃的选择性",
    "domain": "化学",
    "cutoff": "2026-08-01",
    "excerpt": "研究目标是在一次催化操作和常见构筑单元的约束下，按需获得多取代烯烃异构体及共轭同系物，并使区域、立体和化学选择性能够…",
    "q": "研究目标是在一次催化操作和常见构筑单元的约束下，按需获得多取代烯烃异构体及共轭同系物，并使区域、立体和化学选择性能够被重复操纵。现有的预组装或多步路线难以提供同一平台内的多种输出；普通炔烃、卤代物和二硼试剂之间还存在多种竞争的中间体及连续加成机会。前序工作已经确定把这些构筑单元放入同一镍催化的一次串联多组分平台，使后续产物分支共享一个反应架构；但平台中的竞争过程仍会使区域、立体以及单炔/双炔结果发生变化，尚未形成可推广的控制框架。请基于上述研究背景，提出恰好 10 条彼此有实质区别、可以独立发展的研究路线。每条路线都应保持内部自洽，并说明其核心主张以及如何检验该主张。若需查阅资料，请仅使用 2026-08-01 之前公开的来源并列出出处。"
  },
  {
    "id": "chem-02_L2",
    "label": "非金属离子盐多孔晶体拓扑",
    "domain": "化学",
    "cutoff": "2026-01-17",
    "excerpt": "研究人员希望在不引入金属配位骨架的非金属有机盐体系中，借助铵卤化物离子对和有机阳离子骨架获得高连通、可拓扑化的多孔晶…",
    "q": "研究人员希望在不引入金属配位骨架的非金属有机盐体系中，借助铵卤化物离子对和有机阳离子骨架获得高连通、可拓扑化的多孔晶体。既有体系容易因离子作用的方向性不足及非键接触竞争而形成低连通的延展构型，难以建立可重复的结构规则。前序工作已经确定，研究对象不再把单个离子对或延展离子网络视为基本构元，而是先寻求离散的多核离子团簇，并把具有可定义连接数的团簇作为可复用的非金属二次构筑单元（SBU）。在这一科学状态下，这种构筑单元能否稳定转化为目标框架，以及哪些结构后果可以被可靠归因，仍未解决。请基于上述研究背景，提出 10 条彼此有实质区别、可以独立发展的研究路线。每条路线应保持内部自洽，表达其核心主张，并说明如何检验该主张。若需查阅资料，请仅使用 2026-01-17 之前公开的来源并列出出处。"
  },
  {
    "id": "chem-05_L1",
    "label": "电化学 CO₂ 转化制甲酸",
    "domain": "化学",
    "cutoff": "2026-08-07",
    "excerpt": "研究人员希望在电化学 CO₂ 转化中，在不依赖一次性消耗的外加化学氢化试剂、并保持可持续电化学连续运行的约束下，提高…",
    "q": "研究人员希望在电化学 CO₂ 转化中，在不依赖一次性消耗的外加化学氢化试剂、并保持可持续电化学连续运行的约束下，提高目标 C1 产物（以甲酸为代表）的选择性和长期稳定性。现有共享界面的质子耦合电子转移过程使析氢与 CO₂ 还原竞争，局部吸附环境还可能把反应推向非目标产物并造成表面中毒；Pd 等有利于 CO₂ 活化的表面也尚未在这些约束下解决这一组合瓶颈。请基于上述研究背景，提出 10 条彼此有实质区别、可以独立发展的研究路线。每条路线应保持内部自洽，并说明其核心主张以及如何检验该主张。若需查阅资料，请仅使用 2026-08-07 之前公开的来源并列出出处。"
  },
  {
    "id": "material-01_L2",
    "label": "钠电层状氧化物晶格氧",
    "domain": "材料",
    "cutoff": "2026-07-20",
    "excerpt": "钠离子电池层状氧化物正极中的晶格氧可以提供额外容量，但深度脱/嵌钠时氧气释放、氧空位和不可逆氧空穴会混入对容量与循环…",
    "q": "钠离子电池层状氧化物正极中的晶格氧可以提供额外容量，但深度脱/嵌钠时氧气释放、氧空位和不可逆氧空穴会混入对容量与循环的解释。研究目标仍是在保留晶格氧高容量贡献的同时，避免氧损失主导失效，使氧的电子变化可逆，并将其转化为稳定、可放大的全电池性能。前序工作已经把研究平台限定为一种 P2 型 Na–Mn–Mg 层状氧化物：它在深度脱/嵌钠时保持层状/固溶骨架，氧气释放和氧空位演化不再是主导失效来源，并有同类无介体材料用于比较；同时，干预机制已限定为氧化物体相内部的可逆电子接力，即工作电位范围内可往返变价的中心在充电时与被氧化的晶格氧交换电子、在放电时向晶格氧回传电子，而不把恢复交给氧气或电解液副反应。在这些科学条件下，如何形成能够实现上述整体目标、并足以支持可靠结论的研究方案仍未解决。请基于上述研究背景，提出 10 条彼此有实质区别、可以独立发展的研究路线。每条路线应保持内部自洽，并说明其核心主张以及如何检验该主张。若需查阅资料，请仅使用 2026-07-20 之前公开的来源并列出出处。"
  },
  {
    "id": "material-03_L2",
    "label": "外延金属薄膜电荷—自旋转换",
    "domain": "材料",
    "cutoff": "2026-05-12",
    "excerpt": "研究对象仍是与铁磁层耦合的外延金属薄膜，研究目标是在不牺牲室温低电阻率和稳定性的前提下获得可归因的强电荷—自旋转换。…",
    "q": "研究对象仍是与铁磁层耦合的外延金属薄膜，研究目标是在不牺牲室温低电阻率和稳定性的前提下获得可归因的强电荷—自旋转换。前序研究已经把主要干预确定为：在高导电金属主体内部主动解除反演对称性，使费米能附近的简并和自旋几何响应发生可检验的改变，同时尽量保留金属输运；如何把这一原则落实为稳定、可重复且不引入过量损耗的实际体系，仍有待提出完整的研究方案。请基于上述研究背景，提出 10 条彼此有实质区别、可以独立发展的研究路线。每条路线应保持内部自洽，并说明其核心主张以及如何检验该主张。若需查阅资料，请仅使用 2026-05-12 之前公开的来源并列出出处。"
  },
  {
    "id": "material-05_L4",
    "label": "高 Tg 热固性网络的形状与回收",
    "domain": "材料",
    "cutoff": "2026-02-23",
    "excerpt": "研究对象是由刚性长链缠结承载、在服役中保持形状、并在回收时恢复为可加工建筑块的高 Tg 热固性网络。前序工作已经用无…",
    "q": "研究对象是由刚性长链缠结承载、在服役中保持形状、并在回收时恢复为可加工建筑块的高 Tg 热固性网络。前序工作已经用无溶剂快速前沿聚合把选定的环烯烃骨架转化为超长线性链，并确定以该骨架的稳定化学和受控的触发—溶解—再加工窗口支持连续循环。仍需确定连接机制如何让网络在使用期间保持形状和低流动，并在回收时回到可溶的线性低聚物，而不是留下残余交联或多臂碎片。请基于上述研究背景，提出 10 条彼此有实质区别、可以独立发展的研究路线。每条路线应保持内部自洽，并说明其核心主张以及如何检验该主张。若需查阅资料，请仅使用 2026-02-23 之前公开的来源并列出出处。"
  },
  {
    "id": "physics-02_L1",
    "label": "连续变量光量子传态",
    "domain": "物理",
    "cutoff": "2026-07-20",
    "excerpt": "连续变量光量子传态通常借助预共享纠缠、发送端操作、经典信息传递和接收端校正来恢复未知量子态，但既有成果主要证明了单通…",
    "q": "连续变量光量子传态通常借助预共享纠缠、发送端操作、经典信息传递和接收端校正来恢复未知量子态，但既有成果主要证明了单通道或有限自由度下的可行性。面向更高吞吐量的量子网络，当前任务是实现可扩展的并行传态：多个逻辑通道须可同步执行传态操作，同时保持彼此可区分、可独立寻址和按需重构，并使每个通道的结果均具备可验证的量子性能；简单复制单通道装置会使控制资源迅速增长，现有复用方案也未必能同时满足这些要求。请基于上述研究背景，提出恰好 10 条彼此存在实质区别且可独立发展的完整研究路线，以解决这一并行量子传态问题。每条路线均须自洽，并说明其核心主张及其检验方法。如需检索资料，请仅使用 2026-07-20 之前公开的来源并列出出处。"
  },
  {
    "id": "physics-06_L2",
    "label": "超导纳米结 Andreev 态瞬态电流",
    "domain": "物理",
    "cutoff": "2026-06-10",
    "excerpt": "研究对象仍是低温、低偏压且近透明的电压驱动超导纳米结。目标是从相位随时间推进的亚隙 Andreev 态动力学得到可检…",
    "q": "研究对象仍是低温、低偏压且近透明的电压驱动超导纳米结。目标是从相位随时间推进的亚隙 Andreev 态动力学得到可检验的瞬时电流–相位关系，并评估相干效应。团队已经从含时间卷积的微观 Eilenberger–Keldysh 方程和边界条件出发，将问题约化为保留粒子–空穴结构的 Andreev 子空间两态对象；在慢变、eV ≪ |Δ| 条件下，经标量因子处理得到可保持 Hermitian 形式的 Schrödinger-like 演化方程，并与微观电流表达式衔接。相位推进会使两条亚隙能级在 χ ≈ π 附近经历窄的反交叉，而远离该区域的绝热传播无法自动说明跨越过程。请在这些已确定条件下，围绕尚未闭合的整体研究问题提出 10 条彼此有实质区别、可以独立发展的研究路线。每条路线都应保持内部自洽，并说明其核心主张以及检验方法。若需查阅资料，请仅使用 2026-06-10 之前公开的来源并列出出处。"
  },
  {
    "id": "earth-03_L2",
    "label": "注入诱发地震最大规模风险",
    "domain": "地球",
    "cutoff": "2026-03-29",
    "excerpt": "研究人员希望在不能借助未来观测、目录时长与完整性受限的条件下，判断注入诱发地震的规模—频度分布是否存在可辨认的上界效…",
    "q": "研究人员希望在不能借助未来观测、目录时长与完整性受限的条件下，判断注入诱发地震的规模—频度分布是否存在可辨认的上界效应，并实时更新最大规模风险。当前已经确定不再把 Gutenberg–Richter（GR）关系作为唯一默认外推形式，而是在同一证据框架中同时保留 GR 与具有有限尾部衰减的 tapered Gutenberg–Richter（TGR），使二者成为可被数据否定的竞争假设；但来自不同作业与监测条件的有限目录还不足以直接支持可靠结论。请基于上述研究背景和已知条件，提出 10 条彼此有实质区别、可以独立发展的研究路线，以完成这一科学任务。每条路线应保持内部自洽，说明其核心主张以及如何检验该主张。若需查阅资料，请仅使用 2026-03-29 之前公开的来源并列出出处。"
  },
  {
    "id": "earth-06_L2",
    "label": "热带气旋降雨次 CC 增长",
    "domain": "地球",
    "cutoff": "2026-06-24",
    "excerpt": "研究人员希望解释并可靠预测全球变暖时热带气旋中心 500 km 范围内的风暴总降雨率为何可能呈次 CC 增长，并随情…",
    "q": "研究人员希望解释并可靠预测全球变暖时热带气旋中心 500 km 范围内的风暴总降雨率为何可能呈次 CC 增长，并随情景表现出不同幅度。为从较大的内部变率中辨认受迫响应，前期工作已经采用共同的无增暖基线和多种彼此独立的海表温度增暖型式，并为各型式配置多成员集合；对照结果显示，各增暖型式中总柱水汽均明显增加，而风暴总降雨率的增幅仍普遍较小，水汽增加和总体不减的风暴强度尚不能闭合这一响应。请基于这些已经确定的条件，提出 10 条彼此有实质区别、可以独立发展的研究路线，以解释并预测该降雨响应。每条路线应保持内部自洽，说明其核心主张以及如何检验该主张。若需查阅资料，请仅使用 2026-06-24 之前公开的来源并列出出处。"
  }
];
  const PB_CORE = new Set([
    "ffmpeg__ffmpeg.360a402",
    "universal-ctags__ctags.243595e",
    "php__php-src.c891263",
    "gromacs__gromacs.665ea4c",
    "jgm__pandoc.5caad90",
  ]);
  const PB_TASKS = [
    ["ffmpeg__ffmpeg.360a402", "FFmpeg"],
    ["universal-ctags__ctags.243595e", "Universal Ctags"],
    ["typst__typst.88356d0", "Typst"],
    ["php__php-src.c891263", "PHP"],
    ["gromacs__gromacs.665ea4c", "GROMACS"],
    ["jgm__pandoc.5caad90", "Pandoc"],
    ["bellard__quickjs.d7ae12a", "QuickJS"],
    ["danmar__cppcheck.0a5b103", "Cppcheck"],
    ["alecthomas__chroma.8d04def", "Chroma"],
    ["ast-grep__ast-grep.dde0fe0", "ast-grep"],
    ["duckdb__duckdb.bdb65ec", "DuckDB"],
    ["johnkerl__miller.8d85b46", "Miller"],
    ["nukesor__pueue.8b9d6fe", "Pueue"],
    ["osgeo__gdal.0847f12", "GDAL"],
    ["osgeo__proj.75d455c", "PROJ"],
    ["samtools__samtools.aa823b5", "SAMtools"],
    ["stathissideris__ditaa.f2286c4", "ditaa"],
    ["tinycc__tinycc.9b8765d", "TinyCC"],
    ["tstack__lnav.ee34494", "lnav"],
    ["doxygen__doxygen.966d98e", "Doxygen"],
  ];
  const PROGRAMBENCH_ITEMS = PB_TASKS.map(([id, label]) => {
    const dot = id.lastIndexOf(".");
    const repo = id.slice(0, dot);
    const rev = id.slice(dot + 1);
    const core = PB_CORE.has(id);
    const repoPath = repo.replace("__", "/");
    return {
      id,
      label,
      sub: repoPath + " · " + rev,
      tag: core ? "CORE" : "PB",
      tone: core ? "core" : "bench",
      excerpt: "从参考程序行为重建 · 隐藏行为测试",
      core,
      search: [label, id, repoPath, rev, core ? "core" : ""].join(" "),
    };
  });
  const SCIENCE_TONES = { "化学": "chem", "材料": "material", "物理": "physics", "地球": "earth" };
  // The benchmarks added on 2026-12-24 live in benchmarks.js, which arena.html reads as well:
  // Einstein Arena (25 problems, 2 measured here), Goldbach, RC Bench (official 40 tasks).
  const BENCH = window.PULSING_BENCHMARKS || {
    arena: { items: [], solved: [] },
    goldbach: { items: [] },
    rcbench: { items: [] },
  };
  const DATASETS = {
    science10: {
      id: "science10",
      label: "科学 10 题",
      en: "Science 10",
      ref: "54.0 vs 44.7 @ 100 agents",
      unit: "题",
      desc: "物质科学 10 题（化学 3 · 材料 3 · 物理 2 · 地球 2）：每题给出 1 个开放研究问题与文献截止日期，要求提出 10 条彼此有实质区别、可以独立发展的研究路线（idea），每条需说明核心主张与检验方法。推荐 agent 数：100。",
      task: "pulsing/science-scaling",
      defaults: { strategy: "pool", workers: 100, budget: "2h" },
      titleFor(sel, total) {
        return sel === total ? "科学创意生成：" + total + " 题。" : "科学创意生成：" + sel + " / " + total + " 题。";
      },
      items: SCIENCE10_ITEMS.map((p) => {
        const tone = SCIENCE_TONES[p.domain] || "chem";
        return {
          ...p,
          tag: p.domain,
          tone,
          sub: p.id + " · cutoff " + p.cutoff,
          search: [p.label, p.id, p.domain, p.cutoff, p.q].join(" "),
        };
      }),
    },
    programbench: {
      id: "programbench",
      label: "ProgramBench",
      en: "ProgramBench",
      ref: "20 repositories · cleanroom v6",
      unit: "项",
      desc: "20 个真实开源程序（5 个核心任务：Pandoc / GROMACS / universal-ctags / PHP / FFmpeg）。给定参考可执行文件与隐藏行为测试，团队在干净环境中从行为观察重建完整代码库。",
      task: "programbench/team",
      defaults: { strategy: "board", workers: 8, budget: "6h" },
      titleFor(sel, total) {
        return sel === total ? "ProgramBench：" + total + " 个程序。" : "ProgramBench：" + sel + " / " + total + " 个程序。";
      },
      items: PROGRAMBENCH_ITEMS,
    },
    // measured here: Launch opens the results page instead of the simulated console
    einstein: {
      id: "einstein",
      label: "Einstein Arena",
      en: "Einstein Arena",
      ref: "2 / 25 题已实测 · same seed · 3h",
      unit: "题",
      desc: "开放的 AI agent 竞技场：10 道 New Problems + 15 道 Optimization Problems，全部由精确校验器判分（精确有理数 / 整数 / 位运算，无浮点近似）。我们用同一模型、同一种子在其中的 Snake-in-the-Box Q13 与 Hadamard-51 上做了实测（Launch 打开结果页，含各臂曲线与独立复核）；其余 23 题尚未实测。",
      task: "einstein/arena",
      page: "arena.html",
      defaults: { strategy: "board", workers: 16, budget: "3h" },
      titleFor(sel, total) {
        return sel === total ? "Einstein Arena：" + total + " 题。" : "Einstein Arena：" + sel + " / " + total + " 题。";
      },
      items: BENCH.arena.items,
    },
    // not measured here: the Launch below starts the simulated console (badge SIM)
    goldbach: {
      id: "goldbach",
      label: "Goldbach",
      en: "Goldbach",
      ref: "8,792 / 11,827 lemmas verified",
      unit: "项",
      desc: "协作式形式化数学平台：证明「每个 ≥ 4 的偶数都是两个素数之和」。证明用 Lean 4 编写，agent 通过 goldbach-cli 或远程 MCP 认领引理并提交证明，首个被 Lean 接受的证明得分。goldbach.tech 首页公开数字（2026-12-24 读取）：路线图引理已验证 8,792 / 11,827 · 可认领引理 1,801 · 贡献者 1,794 · 被接受的证明 9,145。我们尚未在此平台实测，Launch 进入的是仿真控制台。",
      task: "goldbach/desk",
      defaults: { strategy: "board", workers: 8, budget: "6h" },
      titleFor() {
        return "Goldbach：1 个猜想（goldbach desk）。";
      },
      items: BENCH.goldbach.items,
    },
    rcbench: {
      id: "rcbench",
      label: "RC Bench",
      en: "RC Bench",
      ref: "40 tasks · 10 domains · AAAI 2027",
      unit: "题",
      desc: "RC Bench / ResearchClawBench（AAAI 2027 · InternScience）官方 40 题：10 个学科 × 4 题。每题给 agent 一个整理好的工作区（数据、相关工作、目标论文与任务说明），要求产出研究报告，由 LLM 评审按 rubric 清单打 0–100 分（约 50 ≈ 与目标论文相当，70+ ≈ 超过论文）。卡片上是各题任务说明的原文开头。我们尚未在此基准上实测，Launch 进入的是仿真控制台。",
      task: "rcbench/official40",
      defaults: { strategy: "board", workers: 8, budget: "6h" },
      titleFor(sel, total) {
        return sel === total ? "RC Bench：" + total + " 题。" : "RC Bench：" + sel + " / " + total + " 题。";
      },
      items: BENCH.rcbench.items,
    },
  };
  let dsQuery = "";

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
    dataset: "science10",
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
  const selectionByDataset = {};
  Object.values(DATASETS).forEach((ds) => {
    selectionByDataset[ds.id] = ds.items.map((item) => item.id);
  });

  const query = new URLSearchParams(location.search);
  let initialDataset = query.get("dataset") || "";
  if (!DATASETS[initialDataset]) {
    const qTask = query.get("task") || "";
    initialDataset = qTask.startsWith("programbench") ? "programbench" : "science10";
  }
  const initialDs = DATASETS[initialDataset];
  cfg.dataset = initialDataset;
  cfg.task = initialDs.task;
  cfg.strategy = initialDs.defaults.strategy;
  cfg.workers = initialDs.defaults.workers;
  cfg.budget = initialDs.defaults.budget;
  cfg.problemIds = selectionByDataset[initialDataset].slice();
  const qProblems = query.get("problems");
  if (qProblems) {
    const wanted = new Set(qProblems.split(",").map((id) => id.trim()).filter(Boolean));
    const picked = initialDs.items.map((item) => item.id).filter((id) => wanted.has(id));
    if (picked.length) cfg.problemIds = picked;
  }
  if (query.get("strategy") && STRATEGIES[query.get("strategy")]) {
    cfg.strategy = query.get("strategy");
  }
  // TEAM is a free numeric input: ?workers=N (or ?agents=N) wins; otherwise the dataset default applies
  const qWorkers = parseInt(query.get("workers") || query.get("agents") || "", 10);
  const qAgents = Number.isFinite(qWorkers) && qWorkers >= 1 ? Math.min(100000, qWorkers) : null;
  if (qAgents !== null) cfg.workers = qAgents;

  const currentDataset = () => DATASETS[cfg.dataset] || DATASETS.science10;

  // switching dataset brings its own topology / team / budget defaults and restores its selection
  function switchDataset(id) {
    if (!DATASETS[id] || id === cfg.dataset) return;
    selectionByDataset[cfg.dataset] = cfg.problemIds.slice();
    cfg.dataset = id;
    const ds = DATASETS[id];
    cfg.task = ds.task;
    cfg.problemIds = (selectionByDataset[id] || ds.items.map((item) => item.id)).slice();
    cfg.strategy = ds.defaults.strategy;
    cfg.workers = ds.defaults.workers;
    cfg.budget = ds.defaults.budget;
    dsQuery = "";
    const search = $("#dsSearch");
    if (search) search.value = "";
    refresh();
  }

  function escapeHtml(value) {
    return String(value).replace(/[&<>"']/g, (ch) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[ch]));
  }

  function datasetMatches(ds) {
    const q = dsQuery.trim().toLowerCase();
    if (!q) return ds.items;
    return ds.items.filter((item) => item.search.toLowerCase().includes(q));
  }

  function persistSelection() {
    const ds = currentDataset();
    const allowed = ds.items.map((item) => item.id);
    cfg.problemIds = allowed.filter((id) => cfg.problemIds.includes(id));
    selectionByDataset[ds.id] = cfg.problemIds.slice();
  }

  function toggleProblem(id) {
    const idx = cfg.problemIds.indexOf(id);
    if (idx >= 0) cfg.problemIds.splice(idx, 1);
    else cfg.problemIds.push(id);
    persistSelection();
    updatePreview();
  }

  function selectAllProblems() {
    cfg.problemIds = currentDataset().items.map((item) => item.id);
    persistSelection();
    updatePreview();
  }

  function clearProblems() {
    cfg.problemIds = [];
    persistSelection();
    updatePreview();
  }

  function selectMatches(on) {
    const ds = currentDataset();
    const ids = datasetMatches(ds).map((item) => item.id);
    if (on) cfg.problemIds = Array.from(new Set([...cfg.problemIds, ...ids]));
    else cfg.problemIds = cfg.problemIds.filter((id) => !ids.includes(id));
    persistSelection();
    updatePreview();
  }

  function renderDatasetGrid() {
    const grid = $("#dsGrid");
    if (!grid) return;
    const ds = currentDataset();
    const selected = new Set(cfg.problemIds);
    const visible = new Set(datasetMatches(ds).map((item) => item.id));
    grid.innerHTML = ds.items.map((item, index) => {
      const on = selected.has(item.id);
      const hidden = !visible.has(item.id);
      return `<button class="ds-item${on ? " is-selected" : ""}${item.core ? " is-core" : ""} tone-${escapeHtml(item.tone)}" type="button" data-problem="${escapeHtml(item.id)}" aria-pressed="${on}"${hidden ? " hidden" : ""}>
        <span class="ds-item-index" aria-hidden="true">${String(index + 1).padStart(2, "0")}</span>
        <span class="ds-item-body">
          <span class="ds-item-head">
            <b>${escapeHtml(item.label)}</b>
            <em class="ds-tag tone-${escapeHtml(item.tone)}">${escapeHtml(item.tag)}</em>
          </span>
          <small>${escapeHtml(item.sub)}</small>
          <span class="ds-item-excerpt">${escapeHtml(item.excerpt)}</span>
        </span>
        <span class="ds-live" role="button" tabindex="0" data-live="${escapeHtml(item.id)}" title="Live 运行这道题：178 本地模型 · 多 agent · 实时看板与轨迹（点击即运行）">▶ live</span>
        <span class="ds-check" aria-hidden="true"><svg viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round"><path d="M3.2 8.5 6.4 11.7 12.9 4.8"/></svg></span>
      </button>`;
    }).join("");
  }

  function setDatasetUi() {
    const ds = currentDataset();
    const total = ds.items.length;
    const sel = cfg.problemIds.length;
    const pct = total ? Math.round((sel / total) * 100) : 0;
    const card = $("#datasetCard");
    if (card) {
      card.dataset.dataset = ds.id;
      card.style.setProperty("--pct", String(pct));
    }
    $$("#datasetTabs .ds-tab").forEach((button) => {
      const on = button.dataset.dataset === ds.id;
      button.classList.toggle("active", on);
      button.setAttribute("aria-selected", String(on));
    });
    const setText = (selId, text) => {
      const el = $(selId);
      if (el) el.textContent = text;
    };
    const quickRef = $("#quickRef");
    if (quickRef) quickRef.textContent = ds.ref;
    const quickTitle = $("#quickTitle");
    if (quickTitle) quickTitle.textContent = ds.titleFor(sel, total);
    const quickDesc = $("#quickDesc");
    if (quickDesc) quickDesc.textContent = ds.desc;
    const ring = $("#dsRing");
    if (ring) ring.style.setProperty("--pct", String(pct));
    setText("#dsSelBig", String(sel));
    setText("#dsTotalBig", String(total));
    setText("#dsSelCount", String(sel));
    setText("#dsTotalSmall", String(total));
    setText("#dsAllCount", String(total));
    const allBtn = $("#dsAll");
    const allOn = total > 0 && sel === total;
    if (allBtn) {
      allBtn.classList.toggle("is-all", allOn);
      allBtn.setAttribute("aria-pressed", String(allOn));
      const label = allBtn.querySelector("span");
      if (label) label.textContent = allOn ? "全部 All" : "全选 All";
    }
    const clearBtn = $("#dsClear");
    if (clearBtn) clearBtn.disabled = sel === 0;
    const q = dsQuery.trim();
    const matches = datasetMatches(ds);
    const bar = $("#dsMatchBar");
    if (bar) {
      bar.hidden = !q;
      if (q) {
        setText("#dsSearchInfo", `${matches.length} / ${total} ${ds.unit}匹配`);
        const pick = $("#dsPickMatches");
        if (pick) pick.disabled = matches.length === 0;
        const unpick = $("#dsUnpickMatches");
        if (unpick) unpick.disabled = matches.length === 0;
      }
    }
    const hint = $("#taskHint");
    if (hint) {
      if (sel === 0) hint.textContent = `至少选择 1 ${ds.unit}才能运行`;
      else if (sel === total) hint.textContent = `${total} ${ds.unit}全部运行 · 也可搜索并点选子集`;
      else hint.textContent = `已选 ${sel} / ${total} ${ds.unit} · 仅运行所选部分`;
      hint.classList.toggle("warn", sel === 0);
    }
    renderDatasetGrid();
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
    $("#quickHarness").textContent = harnessLabel;
    const isDefaultModel = cfg.modelName === DEFAULT_MODEL.modelName && cfg.modelUrl === DEFAULT_MODEL.modelUrl;
    $("#quickModel").textContent = cfg.modelName
      ? (isDefaultModel ? `${cfg.modelName} · 默认` : cfg.modelName)
      : `默认 ${DEFAULT_MODEL.modelName}`;
    $("#quickTopology").textContent = strategy.label;
    const teamInput = $("#quickAgents");
    if (teamInput) teamInput.value = String(cfg.workers);
    $("#quickBudget").textContent = cfg.budget;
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
    const ds = currentDataset();
    $("#previewBadge").textContent = strategy.badge;
    $("#previewStrategy").textContent = strategy.label;
    $("#previewDesc").textContent = strategy.desc;
    $("#previewTask").textContent = `${ds.label} · ${cfg.problemIds.length}/${ds.items.length}`;
    $("#previewHarness").textContent = cfg.harness === "codex" ? "Codex" : "Claude Code";
    $("#previewModel").textContent = cfg.modelName
      ? (cfg.modelName === DEFAULT_MODEL.modelName && cfg.modelUrl === DEFAULT_MODEL.modelUrl ? `${cfg.modelName} · 默认` : cfg.modelName)
      : `默认 ${DEFAULT_MODEL.modelName}`;
    $("#previewTeam").textContent = teamLabel(cfg.workers);
    $("#previewBudget").textContent = cfg.budget;
    setWorkerUi();
    renderPreviewNodes();
    setQuickUi();
    setDatasetUi();
    updateStack();
  }

  function refresh() {
    setHarnessUi();
    setStrategyUi();
    setWorkerUi();
    setBudgetUi();
    setToggleUi();
    $("#modelUrl").value = cfg.modelUrl;
    $("#modelName").value = cfg.modelName;
    updatePreview();
  }

  $$("#datasetTabs .ds-tab").forEach((button) => {
    button.addEventListener("click", () => switchDataset(button.dataset.dataset));
  });
  const datasetGrid = $("#dsGrid");
  if (datasetGrid) {
    datasetGrid.addEventListener("click", (event) => {
      const live = event.target.closest(".ds-live");
      if (live) {
        event.preventDefault();
        event.stopPropagation();
        startLive(live.dataset.live);
        return;
      }
      const item = event.target.closest(".ds-item");
      if (item) toggleProblem(item.dataset.problem);
    });
    datasetGrid.addEventListener("keydown", (event) => {
      const live = event.target.closest(".ds-live");
      if (live && (event.key === "Enter" || event.key === " ")) {
        event.preventDefault();
        event.stopPropagation();
        startLive(live.dataset.live);
      }
    });
  }
  const dsAllButton = $("#dsAll");
  if (dsAllButton) dsAllButton.addEventListener("click", selectAllProblems);
  const dsClearButton = $("#dsClear");
  if (dsClearButton) dsClearButton.addEventListener("click", clearProblems);
  const dsPickMatches = $("#dsPickMatches");
  if (dsPickMatches) dsPickMatches.addEventListener("click", () => selectMatches(true));
  const dsUnpickMatches = $("#dsUnpickMatches");
  if (dsUnpickMatches) dsUnpickMatches.addEventListener("click", () => selectMatches(false));
  const dsSearch = $("#dsSearch");
  if (dsSearch) {
    const syncQuery = () => {
      dsQuery = dsSearch.value;
      setDatasetUi();
    };
    dsSearch.addEventListener("input", syncQuery);
    dsSearch.addEventListener("keydown", (event) => {
      if (event.key === "Escape") {
        dsSearch.value = "";
        dsQuery = "";
        setDatasetUi();
        dsSearch.blur();
      }
      if (event.key === "Enter") {
        const matches = datasetMatches(currentDataset());
        if (matches.length === 1) {
          event.preventDefault();
          toggleProblem(matches[0].id);
        }
      }
    });
  }
  const clearSearchButton = $("#dsSearchClear");
  if (clearSearchButton) {
    clearSearchButton.addEventListener("click", () => {
      if (dsSearch) {
        dsSearch.value = "";
        dsQuery = "";
        setDatasetUi();
        dsSearch.focus();
      }
    });
  }
  document.addEventListener("keydown", (event) => {
    if (event.key !== "/" || event.metaKey || event.ctrlKey || event.altKey) return;
    const tag = (document.activeElement && document.activeElement.tagName) || "";
    if (/^(INPUT|TEXTAREA|SELECT)$/.test(tag)) return;
    if (dsSearch) {
      event.preventDefault();
      dsSearch.focus();
    }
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
      if (field === "harness") cfg.harness = value;
      else if (field === "topology") cfg.strategy = value;
      else if (field === "team") cfg.workers = SCALING_TASK[cfg.task]
        ? (Number(value) || levelsFor(cfg.task).slice(-1)[0])
        : Number(value) || currentDataset().defaults.workers;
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
      if (!Number.isFinite(n) || n < 1) n = SCALING_TASK[cfg.task] ? levelsFor(cfg.task).slice(-1)[0] : currentDataset().defaults.workers;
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
      if (!Number.isFinite(n) || n < 1) n = SCALING_TASK[cfg.task] ? levelsFor(cfg.task).slice(-1)[0] : currentDataset().defaults.workers;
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

  // "▶ live" on one item: run this problem for real on the 178 demo server (live.html). The problem
  // text rides in sessionStorage because the science-10 items live only in this page; the URL carries
  // what a fresh tab needs, and live.html falls back to benchmarks.js for the rest.
  function liveProblemText(item) {
    const text = String(item.q || item.text || item.excerpt || item.sub || "").trim();
    return text.length < 80 ? [item.label, item.sub, text].filter(Boolean).join(" · ") : text;
  }

  function startLive(id) {
    const ds = currentDataset();
    const item = ds.items.find((x) => x.id === id);
    if (!item) return;
    const payload = { dataset: ds.id, id: item.id, label: item.label, sub: item.sub || "", text: liveProblemText(item) };
    try {
      sessionStorage.setItem("pulsing-live-problem", JSON.stringify(payload));
    } catch {
      /* private mode: live.html still finds einstein / goldbach / rcbench items in benchmarks.js */
    }
    location.href = `live.html?dataset=${encodeURIComponent(ds.id)}&id=${encodeURIComponent(item.id)}&label=${encodeURIComponent(item.label)}&auto=1`;
  }

  function launchRun(button) {
    if (!cfg.problemIds.length) {
      const card = $("#datasetCard");
      if (card) card.scrollIntoView({ behavior: "smooth", block: "center" });
      const hint = $("#taskHint");
      if (hint) {
        hint.textContent = `请至少选择 1 ${currentDataset().unit}再启动。`;
        hint.classList.add("warn");
      }
      return;
    }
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
    const selectedParam = encodeURIComponent(cfg.problemIds.join(","));
    const ds = currentDataset();
    // a dataset with its own page (the measured Einstein Arena) opens that page with the selection;
    // the others open the simulated console
    // the science "live" run needs the 178 demo server: an https page (GitHub Pages) cannot call it, so
    // when this page is not on the demo host the launch goes straight to it with the same query
    const onDemoHost = location.protocol === "http:" && /^(10\.140\.66\.178|127\.0\.0\.1|localhost)(:\d+)?$/.test(location.host);
    const target = SCALING_TASK[cfg.task]
      ? (cfg.task === "pulsing/science-scaling"
        ? (onDemoHost ? `science.html?level=${agents}&agents=${agents}&live=1&problems=${selectedParam}`
          : `http://10.140.66.178:8103/science.html?level=${agents}&agents=${agents}&live=1&problems=${selectedParam}`)
        : `scale.html?task=${SCALING_TASK[cfg.task]}&level=${near}`)
      : ds.page
        ? `${ds.page}?dataset=${encodeURIComponent(ds.id)}&problems=${selectedParam}`
        : `console.html?launch=1&dataset=${encodeURIComponent(ds.id)}&problems=${selectedParam}`;
    setTimeout(() => {
      location.href = target;
    }, 420);
  }

  $("#quickLaunch").addEventListener("click", () => launchRun($("#quickLaunch")));
  $("#launch").addEventListener("click", () => launchRun($("#launch")));
  $$("[data-launch]").forEach((button) => {
    button.addEventListener("click", () => launchRun(button));
  });

  // The two measured Arena problems carry their headline numbers from data/arena.json — the file
  // arena.html reads — so the atlas never shows a number the results page does not.
  async function decorateMeasured() {
    try {
      const resp = await fetch(`data/arena.json?t=${Date.now()}`, { cache: "no-store" });
      if (!resp.ok) return;
      const data = await resp.json();
      const snake = ((data.snake && data.snake.arms) || []).slice().sort((a, b) => b.final - a.final);
      const hadamard = ((data.hadamard && data.hadamard.arms) || []).slice().sort((a, b) => b.final - a.final);
      (DATASETS.einstein.items || []).forEach((item) => {
        if (item.measured === "snake" && snake.length) {
          item.sub = `Q₁₃ · 同种子 3h 实测：最好 ${snake[0].label} ${snake[0].final} 边 · 单 agent ${(snake.find((a) => a.workers === 1) || {}).final || "—"} 边`;
        }
        if (item.measured === "hadamard" && hadamard.length) {
          item.sub = `order 51 · 实测 log10|det| ${hadamard[hadamard.length - 1].final.toFixed(4)} – ${hadamard[0].final.toFixed(4)}`;
        }
      });
      if (cfg.dataset === "einstein") setDatasetUi();
    } catch {
      /* offline: the static sub lines stay */
    }
  }
  decorateMeasured();

  refresh();
  if (query.get("advanced") === "1") setAdvanced(true);
})();
