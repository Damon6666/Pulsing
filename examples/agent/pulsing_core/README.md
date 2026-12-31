# Pulsing Core v0.1.31

Generic multi-agent team runtime extracted from the v6-era Pulsing `write_review`
experiments. It keeps the **mechanisms** (mailboxes, board, split/units, leases,
gates, integrate reserve, budgets, resident app-server workers) and moves all
dataset-specific material to task packs.

## Layout

- `pulsing_core/` — the versioned generic package (imports never contain dataset names).
- `run_team.py` — generic runner (`--task <dir> --config <team.toml> --out ...`).
- `tasks/<task>/` — task data: `TASK.md`, optional `split.json`, optional `task.toml`.
- `configs/` — example team/model/budget profiles; no code changes per dataset.
- `tests/test_core.py` — regression tests for config/task hooks/prompt rendering, the
  respawn cap, the ratchet, the passes of a fixed-length run and the letters' content.

## Task-pack contract (`task.toml`, optional)

```toml
[task]
name = "my_task"
check_all_command = "bash check.sh all"       # full gate shown before integrate
feedback_command = "bash check.sh {unit}"     # unit gate; {unit} substituted by caller
check_hint = "some helpful gate usage"
contract_file = "CONTRACT.md"
contract_brief = "..."                         # optional override
protected_paths = "tests/, data/"              # shown in prompt, never edited
land_note = "..."                              # task-specific early-delivery advice
prompt_note = "..."                            # task-specific extra rules
spec_file = "SPEC.md"
improve_score_command = "python3 score.py {unit}"   # v0.1.2: prints a unit's score last; higher is better
```

## A fixed-length run (v0.1.2 – v0.1.3)

A team that is given three hours used to work for as long as the board had items and
then wait for the deadline. Four switches change that; all are off by default.

```toml
[team]
keep_improving = true            # nobody waits for the slowest unit: as soon as the board holds
                                 # less than the team can hold, a completed unit goes back on the list
improve_min_secs = 600           # ... while at least this much of the writers' budget is ahead
improve_score_command = "..."    # or in task.toml: scores one unit ({unit}); higher is better
deliver_command = "..."          # in task.toml: the task's delivery step, run by the director
```

- **`keep_improving`** -- a worker that hands in a pass finds its unit open again, or
  another one. The letter of a pass says that the work is complete and is to be made better
  by the task's own measure; a worker's `DONE` is a pause, not the end.
- **`improve_score_command`** -- the director keeps the best-scoring files of every unit
  and puts them back when a later pass scores lower (or never ended). That is the merge
  gate a shared working tree lacks: a pass can only improve a unit.
- **`deliver_command`** -- run on the tree after every kept pass and once at the end: the
  step that puts the team's best result where the task expects its answer. Without it,
  `integrate` is opened every `improve_integrate_secs` and may be claimed whenever it is open.
- **The board's record as shared context** -- the letters name `board_note` /
  `board_entries`, show what the board holds, carry the notes written since the worker's
  last letter, and ask for a note when a turn left nothing on the board.
- **`skip_contract`** -- emergent mode opens no `contract` item (a task that has no module
  boundaries to write down); **`improve_reopen_secs`** -- a unit goes back on the list again
  only this long after it was last put back, so nobody spins on one unit.

## v0.1.4

- The death record of a worker's app-server holds its real exit status: the reader of the
  session waits up to 5 s for it before it reports the exit, and says what it means (a
  signal, the `128 + n` form a wrapper such as bubblewrap gives, an exit code).
- When a session dies, the director puts its claims back at once, and the session that
  replaces it gets a restart letter: what happened, which items it held, that the files are
  as it left them and that it has to claim again. Before, the new session got the first
  letter again while the board still named the dead one as the owner, and without the
  claim's token it could neither finish nor renew what it worked on.

## v0.1.1

- A worker whose resident app-server dies is reopened at most `max_respawns` times.
- A dead session keeps its exit status, the turn's error and its log tail in the result.

## What became core (previously v6-specific)

- `worker_lifecycle = "resident"` is now the default (N agents = N long-lived
  `codex app-server` sessions; `oneshot` remains for legacy configs).
- Generic board lifecycle: split units, claims/renewals, unit gate template,
  integrate reserve, budget, stop/idle policies.
- Generic resident prompts and respawn cleanup (old app-server is stopped before a
  restart so a respawn cannot leave orphan processes).
- Generic task interface via `taskpack.py`; no `pandoc`, `.pbench`, or dataset path
  logic in the emergent prompt path.

## What stayed in task packs

- ProgramBench v6's second-sample wording, `check_pandoc_v6.sh`, `.pbench`/oracle
  instructions, protected tests: see `tasks/programbench_pandoc_v6/task.toml`.
- Einstein Hadamard-51 random-start task: see `tasks/einstein_hadamard/`.

## Run

```bash
PYTHONPATH=<pulsing deps>:/path/to/pulsing_core python3 run_team.py \
  --task tasks/einstein_hadamard --config configs/einstein_hadamard_team16_resident.toml \
  --out runs/ --run-dir runs/run1 --writers 16 --reviewers 1
```

Versioned baseline: `VERSION = 0.1.31`; tag/commit recorded in git.

## v0.1.5 – v0.1.31

After v0.1.4 the runtime grew the team-level mechanisms that make a 16-agent run
compound across the full budget:

- **Team space and mailbox (v0.1.5 – v0.1.12):** shared merged best under
  `.pulsing/main/`, a shared tools shelf, private branches per role, durable
  mailbox direct messages delivered as event wakes, live scoring, turn
  checkpoints, plateau notices and nudges.
- **Mailbox-native PR/CI and CAS (v0.1.17 – v0.1.29):** workers submit one-line
  proposals through `pulsing_pr.py`; the verifier stores candidate artifacts in
  content-addressed `.pulsing/objects/<sha256>`, runs the task's full CI in a
  real isolated git worktree/branch, and only then fast-forwards `pulsing-main`.
  Tools can carry a test command and pass through tool CI.
- **Self-organized task wall (v0.1.25 – v0.1.26):** workers propose and claim
  `research:<name>`, `tool:<name>` and `fix:<name>` items via the mailbox
  `router` actor; the director opens them on the board and wakes the proposer.
- **Diversity and portfolio control (v0.1.20 – v0.1.27):** score-band /
  program-hash diversity restarts, archive-based seed reset, portfolio bandit
  and UCB lanes, islands, auto-tasks and automatic PR wrapping for new team bests.
- **Shared-solution PR workspace (v0.1.30):** units own private
  `work/<worker>.json` + `.py` files; the team answer is one shared
  `solution.json` that grows only through verified PRs. `auto_pr` wraps each new
  team best into a mailbox PR, the verifier runs `bash check.sh pr` in a git
  worktree and the maintainer merges into the shared solution.
- **Late diversity explore (v0.1.31):** after the first 60 minutes, score-band
  duplicates are reset from the archive (or seed) as forced explorers while the
  rest of the team keeps exploiting; observed 16/16 worker contribution and 179
  merged PRs in a 3-hour Snake Q13 run (2923 edges, verified).
