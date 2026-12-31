"""Team configuration: what the director drives, and where a model may be chosen.

Everything the director does step by step is fixed in code. A ``team.toml`` only sets
the numbers (rounds, timeouts) and the workers (which Codex, which model, which checks).
"""

from __future__ import annotations

import os
import pathlib
import re

try:
    import tomllib
except ImportError:  # Python 3.10
    import tomli as tomllib

from .checklist import BUILTIN_ITEMS, sanitize_items

# Where nonet.so is built, next to this harness (nonet.c in the same directory).
# Off where it has not been built, so that a machine without a compiler is not
# blocked from running.
DEFAULT_NONET = str(pathlib.Path(__file__).resolve().parents[2] / "nonet")
if not os.path.isfile(os.path.join(DEFAULT_NONET, "nonet.so")):
    DEFAULT_NONET = ""

DEFAULTS = {
    "name": "write-review",
    # The Codex executable that runs every worker, and the model it is asked for. An
    # empty model means "whatever this Codex is configured with". Where a model is
    # served is Codex's own setting (model_providers in its config.toml), so any
    # provider Codex can talk to will do.
    "codex": "codex",
    "model": "",
    # Worker lifecycle. "oneshot" starts one `codex exec` per letter (legacy).
    # "resident" starts one long-lived `codex app-server` per worker and sends
    # event-driven turns into the same thread; N agents == N resident agents.
    "worker_lifecycle": "resident",
    # Model provider name in the Codex config.toml (used by resident app-server).
    "model_provider": "",
    # Reasoning effort sent with every resident turn.
    "reasoning_effort": "high",
    # Where the director's Pulsing node listens ("host:port"; port 0 picks a free one).
    # Workers join the mailboxes through it as their seed.
    "addr": "127.0.0.1:0",
    "max_rounds": 3,  # review rounds before the director gives up
    # Writers of one round. One is the vertical team: a single writer for the whole
    # task. More decomposes the team; this number is the cap on parts.
    "writers": 1,
    # Where the decomposition comes from. "split": the task directory's split.json.
    # "plan": the planner session writes the items (the planning gate must be on).
    "decompose": "split",
    "writer_timeout_secs": 1800,  # hard cap for one writer round, reminders included
    "reviewer_timeout_secs": 600,  # a reviewer silent longer than this is "no reply"
    "min_reviews": 1,  # fewer replies than this and the round cannot be judged
    # Whether missing reviews block a round. On by default. Off makes the review
    # advisory: a received NEEDS_FIX still sends the change back, but a silent or
    # unclear reviewer no longer voids a round the acceptance run can judge.
    "review_required": True,
    "items": "builtin",  # "builtin", or a path to a file of [[items]] name/focus
    "max_items": 8,
    "max_reminders": 2,  # reminders to the writer per run
    # Emergent mode: when a worker's session ends while an item can still be taken,
    # the role gets a continuation letter in a fresh session. This caps how often,
    # per worker; the writer's time still bounds the whole of it.
    "max_respawns": 6,
    "settle_secs": 60,  # after a reply: how long the worker gets to finish its letter
    "poll_secs": 0.5,  # how often the director looks at its own mailbox
    # The whole run's budget. 0 means "no budget"; the director checks both before every
    # letter and cuts every wait to what is left.
    "run_budget_secs": 0.0,
    "max_letters": 0,
    # A planning gate: a planner writes a plan first, and the writer does not start
    # without it. Off by default; turn it on per team.
    "plan_required": False,
    "plan_min_chars": 200,
    # Acceptance is the arbiter: the task's own tests, or a command, run by code on the
    # writer's working tree. An empty command means <task>/acceptance, if it exists.
    "acceptance_command": "",
    "acceptance_command_sandbox": "",
    "acceptance_timeout_secs": 900.0,
    "acceptance_required": False,
    # Run the acceptance command inside its own bwrap namespace: the worktree, the task
    # venv, no network, and the task's acceptance directory if it has one. The test.patch
    # is applied on the host by code before the sandbox starts and reverted after.
    "acceptance_sandbox": "none",
    # The project's own test command, given to the writer in every letter. It is not the
    # acceptance command: it runs the visible tests in the writer's environment, while
    # acceptance may apply hidden tests and is the verdict.
    "test_command": "",
    # What a writer is shown when acceptance fails: the output of checks it could have
    # run itself (never the acceptance command's own output, which may come from hidden
    # tests). Empty means test_command; empty there too means the letter names the
    # failure without any output.
    "feedback_command": "",
    "feedback_command_sandbox": "",
    # Emergent mode: the last part of the writers' budget is reserved for
    # `integrate`. When it starts, units still open or claimed are closed as
    # failed, so the board lets a worker claim the integration (0 = off).
    "integrate_reserve_secs": 0.0,
    # Emergent mode: a `unit:*` or `integrate` a worker marks completed is checked
    # on the worktree with feedback_command; a failure puts it back to open.
    "unit_gate": False,
    # Emergent mode: when the board is empty and the budget is not, the director opens
    # review items so the team keeps working to the deadline (the Agensh habit).
    "keep_working": False,
    # `integrate` is opened only when every unit is completed or failed, not with the
    # other items: an idle worker that takes it early "integrates" a tree that is not whole.
    "late_integrate": False,
    # A completed unit whose files still hold a stub (a definition whose whole body is
    # `raise NotImplementedError`) is put back on the list, naming the definitions.
    "stub_gate": False,
    # How long a claim lasts (the workers are told to claim for this long). A claim is
    # released when its worker's session ends, so the lease only has to outlive a
    # working session: the fixed 600 seconds cost the first run on mini3 most of its work.
    "lease_seconds": 600,
    # The stub gate counts only the definitions the task stubbed (the list in
    # `.<task dir>.targets.json` next to the task directory), not a base method that the
    # reference leaves as `raise NotImplementedError`.
    "stub_targets": False,
    # A claimed `unit:*` whose files were not edited once since its claim was first seen is put
    # back on the open list after this many seconds: a worker that took a unit and then worked on
    # something else must not block it until the lease runs out (0 = off).
    "stall_seconds": 0,
    # The board's MCP server refuses the finish of a `unit:*` while its files still hold a stub of the
    # task (the director writes the list of stubs next to the run and names it in the server's
    # environment): the worker gets the definitions that are left and the way to edit, not a finish.
    "finish_gate": False,
    # Every unit's brief ends with the way to edit a file (the edit tool of the sandbox; a shell write
    # cannot change the repository).
    "edit_hint": False,
    # With `finish_gate`: the finish of a unit (and of its review) is also refused while the evidence does
    # not name every definition of the unit -- one line per definition with an example and its output.
    "evidence_gate": False,
    # The edits are tools of the board's MCP server (edit_replace / edit_write / edit_append), in the tool
    # list of every request; they reach the tree through the same edit broker as the helper commands.
    "edit_tools": False,
    # With `evidence_gate`: a definition counts as shown only by a line that has `->` in it (`name: the
    # command -> its output`); a line that only names it (`name: implemented`) is refused.
    "evidence_arrow": False,
    # With `evidence_gate`: the unit briefs, the review briefs and the refusal of the board's MCP server say
    # what a line of evidence has to be (the command calls the definition), with a refused line and an accepted one.
    "evidence_examples": False,
    # The most bytes an artifact's `ref` may hold; 0 is the board's own limit (300). A test artifact carries its
    # command as the ref, and a real command is longer than that.
    "artifact_ref_max": 0,
    # With `finish_gate`: the gate is switched on inside the workers' sandboxes too. The board's MCP server
    # runs in there, and a sandbox starts without the harness's mounts and without its environment: without
    # this switch the server is told the host path of the gate file and of the tree, sees neither, and
    # refuses nothing (so it was in batches 5 to 9).
    "gate_in_sandbox": False,
    # With `finish_gate` and `evidence_gate`: before a finish is accepted, the board's MCP server runs the
    # command of every evidence line (`name: the command -> its output`) in the worker's tree and refuses
    # the finish while one fails, prints something else than the line says, or never calls the definition
    # it is written for (patch_ph14.py). The seconds per command and for one finish:
    "executable_evidence": False,
    "evidence_timeout_secs": 60,
    "evidence_budget_secs": 120,
    # With `executable_evidence`: the evidence must have depth -- two examples (two different commands) for
    # every definition of the unit, and no line whose output only says what an object is called
    # (`<... object at 0x...>`, `<function ...>`). In the twelfth batch on 12-13 a unit was finished with one
    # plain example per definition and a review whose lines only built the query objects (m3g1: 131 of 201).
    "evidence_depth": False,
    # With `finish_gate` and `evidence_gate`: the board's MCP server puts the artifacts of a finish into the
    # board's form (a list sent as a string, a file without its sha256, ...) and records the commands of the
    # evidence lines it ran as the test artifacts of a unit (patch_ph17.py). In m1p2 on 12-13 a worker lost
    # five of its twelve minutes to two finish calls thrown out for the form of an artifact.
    "lenient_artifacts": False,
    # The fast team (patch_ph18.py): no contract item; the claim's answer holds the unit's files; one
    # call (board_submit) applies the edits, runs the checks and finishes the unit. It needs the gates
    # and the switches it builds on, which `load` checks.
    "fast_team": False,
    # `fast_team` (patch_ph25.py): a unit's hand-in is thorough as well -- a check counts only when it asserts,
    # and a check that failed the same way three hand-ins running is set aside
    "fast_thorough": False,
    # Which actor runtime hosts the team's board and mailboxes. "pulsing": a node of the director's
    # process. "rivet": RivetKit actors (rivet/arm/*.ts: the rules of the board and of the mailboxes
    # written once more), reached through the bridge of the RivetKit node at `rivet_endpoint`. The
    # workers, the prompts, the tools and the gates are the same in both.
    "runtime": "pulsing",
    "rivet_endpoint": "",
    # Speed switches of the emergent mode (patch_ph12.py), each off by default. `stop_when_done`: the
    # round ends `stop_wait_secs` after the board is settled -- every unit and the integration
    # completed, nothing open or claimed, no second pass left -- instead of at the end of the
    # writers' budget. `one_claim_each`: the board's MCP server refuses a second claim to a worker
    # that holds one. `idle_stops`: a worker with nothing it may claim ends its session with the
    # line `IDLE` instead of polling the board; raise max_respawns with it, since every idle end
    # is followed by a new session.
    "stop_when_done": False,
    "stop_wait_secs": 60,
    "one_claim_each": False,
    "idle_stops": False,
    # `idle_reap` (patch_ph13.py): the director itself ends the session of a worker that holds no
    # item while nothing is claimable, after `idle_reap_secs` (the prompt of `idle_stops` asks the
    # worker to do that by itself, and the model does not always). The role gets a new session as
    # soon as an item can be taken.
    "idle_reap": False,
    "idle_reap_secs": 120,
    # Run the visible checks after a round's change and before the reviewers: a change
    # that fails them goes back to the writer, without reviewer sessions spent on it.
    "check_before_review": True,
    # How a worker session is isolated. "none" runs Codex directly in the worktree.
    # "bwrap" runs it in a bubblewrap namespace that mounts only the worktree, the Codex
    # home, this worker's mailbox directory and the import directories below; the rest
    # of the machine is not in the namespace. acceptance still runs on the host.
    "sandbox": "none",
    "bwrap": "bwrap",
    # A read-only task environment mounted at /opt/venv inside the sandbox, so a
    # container test_command can use /opt/venv/bin/python. Empty means not mounted.
    "sandbox_venv": "",
    # A host directory of helper commands, mounted read-only at /opt/mxbin and put
    # first on a bwrap session's PATH: the lab's editing helpers (mx_replace,
    # mx_edit, mx_append). Empty means not mounted.
    "sandbox_bin": "",
    # A directory with the team's edit-broker socket. When set, the workers get the
    # working tree read-only and their edit helper commands send every edit to the
    # broker (edit_broker.py), which applies it only for a file that belongs to an
    # item the worker holds. Empty: the tree is writable, as before.
    "sandbox_edit_socket": "",
    # Directories of the repository, relative to its root, that go on PYTHONPATH after
    # the root itself. A `src/` layout keeps its package under src/, and a test that
    # is to import it from the working tree needs that directory on the path.
    "pythonpath": [],
    # A Codex home to copy config.toml (and installation_id) from into <run>/codex-home.
    # The sessions then use that fresh home, not the shared one with its memories,
    # skills and earlier-run state. Empty means use HOME/CODEX_HOME as it is.
    "codex_home_template": "",
    # A team board beside the mailboxes: workers can open, claim and finish work with
    # evidence. Off by default; needs a pulsing build with pulsing.board.
    "board_tools": False,
    "board": "team",
    # Whether an unfinished board task blocks the round. Off by default: the board is
    # a record, not the arbiter. The pipeline's own artifacts (the diff, the replies,
    # the visible check, the acceptance run) decide; board states are kept in the round
    # log either way, so a run can still be audited for who recorded what.
    "board_required": False,
    # The protocol preset this example implements. directed = letters only;
    # hybrid = letters plus board claims and evidence. emergent = the board is the
    # work list: the director opens the items, the workers claim them (run_emergent).
    # Task-pack interface (generic core; no dataset hardcoding).
    "task_name": "",
    "check_all_command": "",
    "check_hint": "",
    "contract_file": "CONTRACT.md",
    "contract_brief": "",
    "protected_paths": "",
    "land_note": "",
    "prompt_note": "",
    "spec_file": "SPEC.md",
    "preserve_paths": "",
    "mode": "directed",
    # Paths a bwrap writer session sees as an empty tmpfs. Used to hide a
    # reference implementation of the task's library that the host happens to
    # have installed: the writers must work from the repository and SPEC.md.
    "sandbox_masks": [],
    # A hosts file bound over /etc/hosts inside a bwrap writer session, so the
    # sandbox cannot reach a package index or a code host. Empty means the
    # host's /etc/hosts as it is.
    "sandbox_hosts": "",
    # A directory with nonet.so and ld.so.preload, bound into every bwrap session so
    # that nothing in it can connect to anything but loopback. The session shares the
    # host's network (codex has to reach the model proxy on 127.0.0.1) and the hosts
    # file above only blocks names: a command that brings an address of its own (curl
    # --resolve, an IP literal) goes past it. On where nonet.so is built; empty is off.
    "sandbox_nonet": DEFAULT_NONET,
    # Start the writers in dependency stages derived from the repository's imports
    # (director.scheduled_writer_round). Off: every writer starts at once.
    "skeleton": False,
    # At most this many stages; each holds about as many units as the others.
    "schedule_stages": 2,
    # The timeout of a unit in every stage but the last. 0 is the writer timeout.
    # A short one drafts the early units; the rest of the team builds on the draft.
    "early_stage_secs": 0.0,
    # After a stage: every file compiles, and no unit holds more than this share of
    # the stubs it was given. What fails is sent back at most `gate_rework` times.
    "layer_gate": False,
    "stub_rework_ratio": 0.34,
    "gate_rework": 0,
    "gate_rework_secs": 900.0,
    # A unit that ran out of time may continue in a fresh session, on what is left
    # of the team's compute cap (all roles) after `review_reserve_secs` for the
    # reviews. The cap defaults to writer_timeout_secs x units: what the same number
    # of independent writers may spend.
    "continue_rounds": 0,
    "continue_floor_secs": 300.0,
    "compute_cap_secs": 0.0,
    "review_reserve_secs": 2400.0,
    # After a writer round, parts whose files got no change are retried
    # in a fresh session (same role, takeover letter). 0 disables.
    "reassign_missing": 0,
    "reassign_timeout_secs": 600.0,
    # A second pass on the integrated tree. After the writers' first pass every unit
    # ("all"), or only the units whose first session ran out of time or ended without
    # a reply ("unfinished"), gets one fresh session with its first letter again --
    # behind how that session ended, the visible check on the tree as it stands, and
    # the replies of its peers that name its files. By then the code a unit depends on
    # is there; during the first pass it may still have been a stub. "" is off.
    "second_pass": "",
    "second_pass_secs": 900.0,
    # No reviewer sessions: what the writers leave goes to the acceptance run as it is.
    # For a team whose review round produced nothing the flow could act on.
    "skip_review": False,
    # Names of packages to hide inside every import directory mounted at
    # /opt/pulsing: the task library may be vendored in one of them.
    # A fixed-length run does not wind down on a settled board. With `keep_improving`, while
    # more than `improve_min_secs` of the writers' budget is left and nothing is open or
    # claimed, every unit goes back on the list for another pass over what is already there;
    # the integration follows once the units settle again. The letters of such a run say so,
    # and a worker's DONE is a pause: it waits for the next pass instead of leaving.
    "keep_improving": False,
    "improve_min_secs": 600.0,
    # With `keep_improving`: the command that scores one unit -- `{unit}` is replaced -- and
    # prints the score on its last line; higher is better. The director keeps the best-scoring
    # files of every unit and puts them back when a later pass scores lower, so a pass can
    # only improve a unit ("" = the finish gate alone stands between the passes).
    "improve_score_command": "",
    "improve_score_timeout_secs": 120.0,
    # With `keep_improving` and no `deliver_command`: how often `integrate` is opened for another
    # run, whatever the state of the units -- a fixed-length run never has a moment where every
    # unit has just landed.
    "improve_integrate_secs": 900.0,
    # The task's delivery step (it belongs in task.toml): run by the director on the tree after
    # every pass the ratchet kept and once more at the end -- the step that puts the team's best
    # result where the task's answer is expected ("" = none; `integrate` does it).
    "deliver_command": "",
    # With `keep_improving`: a unit goes back on the list again only this long after it was put
    # back the last time, so a worker that hands a pass in at once, unchanged, cannot spin on it.
    "improve_reopen_secs": 120.0,
    # v0.1.6: live scoring -- while a pass is still running, every `live_score_secs` the
    # director scores the unit files that changed since the last look and keeps a better
    # result at once (0 = off; a lower or invalid intermediate state changes nothing).
    "live_score_secs": 0.0,
    # v0.1.6: write every new team best onto the board as a NOTICE entry (`board_entries`),
    # so a worker that reads the board learns what to beat without waiting for a new letter.
    "team_broadcast": True,
    # v0.1.6 focus switch (explore -> exploit): once, copy the kept result files of the best
    # unit into the other units (never their programs, see `focus_skip_suffixes`), so the
    # team goes on from the best instead of from N private starts. Trigger: at
    # `focus_after_frac` of the writers' budget, or at `focus_after_secs`, or when the team
    # best has not moved for `focus_plateau_secs` after `focus_min_secs`. Never if less
    # than `focus_min_left_secs` is left before the integrate reserve.
    "focus_after_frac": 0.0,
    "focus_after_secs": 0.0,
    "focus_plateau_secs": 0.0,
    "focus_min_secs": 0.0,
    "focus_min_left_secs": 0.0,
    # How many units other than the best one keep their own files (explorers).
    "focus_explorers": 0,
    # File suffixes the focus switch does not copy: the result is shared, the program is not.
    "focus_skip_suffixes": ".py,.sh,.bash,.pl,.rb,.js,.ts,.c,.cc,.cpp,.h,.hpp,.rs,.go,.java",
    # v0.1.7: diversity-preserving focus. With a margin > 0 the focus switch copies the best
    # only into units whose best is below `top - margin`; units that are already close keep
    # their own result, so distinct near-best shapes stay in the tree for recombination.
    "focus_keep_margin": 0.0,
    # v0.1.7: units named here are explorer lanes (comma-separated unit names): their brief
    # says not to copy the team best, and the focus switch never writes into them.
    "explorer_units": "",
    # v0.1.7: a TEAM BEST NOTICE is written only when the best is at least this much above
    # the last broadcast score (0 = every improvement, as in v0.1.6).
    "broadcast_min_gain": 0.0,
    # v0.1.7: when the team best has not moved for `plateau_notice_secs` (at the earliest
    # `plateau_min_secs` into the run), post a PLATEAU NOTICE, at most once per
    # `plateau_notice_secs` (0 = off).
    "plateau_notice_secs": 0.0,
    "plateau_min_secs": 0.0,
    # v0.1.8: cap a resident worker's turn at this many seconds; when it fires the turn is
    # interrupted, the claim is kept, and the worker gets a checkpoint letter with the current
    # board state (TEAM BEST, archive, notes since its last letter). 0 = off.
    "turn_checkpoint_secs": 0.0,
    # v0.1.8: keep the top `archive_k` distinct results (by result-file content) in the tree
    # under `.pulsing/archive/`; 0 = off. A suffix in `archive_skip_suffixes` is treated as a
    # program file, not a result file.
    "archive_k": 0,
    "archive_skip_suffixes": ".py,.sh,.bash,.pl,.rb,.js,.ts,.c,.cc,.cpp,.h,.hpp,.rs,.go,.java",
    # v0.1.9: Agensh-style turn model in code. With `yield_after_finish`, a resident worker's
    # turn is ended (interrupted) as soon as it no longer holds a unit it had claimed (it
    # finished its pass), and the next letter with the current board state is sent at once;
    # the board is checked every `yield_check_secs`. The timer checkpoint stays as a cap.
    "yield_after_finish": False,
    "yield_check_secs": 1.5,
    # v0.1.9: nudge a claimed unit's owner when its best has not improved for
    # `nudge_stagnant_secs` (at the earliest `nudge_min_secs` into the run) and it is more
    # than `nudge_gap` behind the team best. A queued nudge wakes a mid-turn worker with a
    # fresh letter (`shared["wake"][role]`). 0 = off; at most once per period per unit.
    "nudge_stagnant_secs": 0.0,
    "nudge_min_secs": 0.0,
    "nudge_gap": 0.0,
    # v0.1.10: team space (Agensh's compounding mechanisms, file-level)
    # `teamspace`: create `.pulsing/main` (shared merged best), `.pulsing/tools` (shared tool
    # shelf), `.pulsing/branches/<role>` (private branch dirs) and the two helper CLIs
    # `pulsing_main.py` / `pulsing_msg.py`; the watchdog snapshots the best unit into main on
    # every verified improvement and delivers worker messages as nudge wakes.
    "teamspace": False,
    "shared_tools_dir": ".pulsing/tools",
    # With `teamspace`: also copy the unit's program files into the archive entry (the digest
    # used for distinctness is still computed from the result files only).
    "archive_include_programs": False,
    # v0.1.10: nudge every claimed lane when the team best has not moved for this long (after
    # `plateau_min_secs`; at most once per period) -- fixes v0.1.9's gap>20 blind spot on a
    # uniform plateau. 0 = off.
    "plateau_nudge_secs": 0.0,
    # v0.1.10: nudge the owner of a claimed unit it has held for longer than this (at most
    # once per period per unit) to write its best result, finish the pass and yield.
    "publish_nudge_secs": 0.0,
    # v0.1.11: watch the mailbox actor event log for worker-to-worker message.delivered
    # events and deliver them as nudge wakes (the native mailbox replaces .pulsing/msgs for
    # direct messages; pulsing_msg.py stays as a file fallback).
    "mailbox_dm_watch": False,
    # v0.1.13: split lanes into this many islands (lane number % island_count) until
    # `focus_after_frac`, so early winner-take-all copying cannot lock all 16 lanes into the
    # first construction family. 1 = disabled (old team-wide behaviour).
    "island_count": 1,
    # v0.1.17: merge completed `tool:<name>` board items whose file artifact passes a syntax
    # CI check into the shared tools shelf and reopen failing ones.
    "tool_ci_merge": False,
    # v0.1.18: mailbox-native PR/CI. Workers send JSON proposals to the registered
    # `verifier` mailbox; the director stores the candidate in `.pulsing/objects/<sha256>`,
    # runs the task CI on an isolated copy, and only then merges into the shared tree.
    "mailbox_pr_ci": False,
    "pr_ci_command": "",
    "pr_ci_timeout_secs": 180.0,
    # v0.1.20: candidate-generation diversity controller
    "diversity_restart": False,
    "diversity_min_dup": 6,
    "diversity_restart_count": 4,
    "diversity_min_secs": 1200.0,
    "diversity_gap_secs": 1500.0,
    "diversity_max_waves": 2,
    "diversity_score_band_frac": 0.0,
    # v0.1.23: continuous best program+result broadcast to lagging lanes
    "program_broadcast": False,
    "program_broadcast_min_secs": 600.0,
    "program_broadcast_gap_secs": 240.0,
    "program_broadcast_lanes": 4,
    "program_broadcast_min_gain": 1.0,
    # v0.1.25: real git worktree PR/full CI, auto task router, portfolio bandit
    "pr_full_ci_command": "",
    "pr_tool_ci_command": "",
    "auto_tasks": False,
    "portfolio_bandit": False,
    "bandit_c": 1.0,
    # v0.1.26: worker task proposals through mailbox router actor
    "mailbox_task_router": False,
    # v0.1.27: automatic mailbox PR wrapping + archive-based diversity reset
    "auto_pr": False,
    "auto_pr_gap_secs": 30.0,
    "auto_pr_min_gain": 1.0,
    "auto_pr_team_best_only": False,
    "auto_pr_target": "",
    "diversity_use_archive": False,
    # v0.1.11b: after repeated session deaths, wait respawn_backoff_secs * respawn_count
    # (capped 60 s) before starting the next app-server -- avoids crash/restart storms.
    "respawn_backoff_secs": 0.0,
    # v0.1.11b: a plateau nudge goes to at most this many claimed lanes per period
    # (rotating over the claimed owners; 0 = all).
    "plateau_nudge_roles": 0,
    # Emergent mode opens no `contract` item and the letter does not list it: for a task that
    # has no module boundaries to write down (a search, an optimisation), the item is only
    # minutes of one worker spent on a document nobody reads.
    "skip_contract": False,
    "sandbox_mount_masks": [],
}
_INT_KEYS = (
    "max_rounds",
    "min_reviews",
    "max_items",
    "max_reminders",
    "max_letters",
    "plan_min_chars",
    "schedule_stages",
    "gate_rework",
    "continue_rounds",
    "max_respawns",
    "focus_explorers",
    "archive_k",
    "plateau_nudge_roles",
    "island_count",
    "diversity_min_dup",
    "diversity_restart_count",
    "diversity_max_waves",
    "program_broadcast_lanes",
)
_FLOAT_KEYS = (
    "early_stage_secs",
    "stub_rework_ratio",
    "gate_rework_secs",
    "continue_floor_secs",
    "compute_cap_secs",
    "review_reserve_secs",
    "second_pass_secs",
    "writer_timeout_secs",
    "reviewer_timeout_secs",
    "settle_secs",
    "poll_secs",
    "run_budget_secs",
    "acceptance_timeout_secs",
    "stop_wait_secs",
    "idle_reap_secs",
    "improve_min_secs",
    "improve_score_timeout_secs",
    "improve_integrate_secs",
    "improve_reopen_secs",
    "live_score_secs",
    "focus_after_frac",
    "focus_after_secs",
    "focus_plateau_secs",
    "focus_min_secs",
    "focus_min_left_secs",
    "focus_keep_margin",
    "broadcast_min_gain",
    "plateau_notice_secs",
    "plateau_min_secs",
    "turn_checkpoint_secs",
    "yield_check_secs",
    "nudge_stagnant_secs",
    "nudge_min_secs",
    "nudge_gap",
    "plateau_nudge_secs",
    "publish_nudge_secs",
    "respawn_backoff_secs",
    "diversity_min_secs",
    "diversity_gap_secs",
    "program_broadcast_min_secs",
    "program_broadcast_gap_secs",
    "program_broadcast_min_gain",
    "bandit_c",
    "auto_pr_gap_secs",
    "auto_pr_min_gain",
)


def load(path=None, **overrides):
    """Read team.toml over the defaults, apply `overrides` (None is ignored) and validate."""
    cfg = dict(DEFAULTS)
    base = pathlib.Path.cwd()
    if path is not None and pathlib.Path(path).exists():
        data = tomllib.loads(pathlib.Path(path).read_text(encoding="utf-8"))
        data = data.get("team", {})
        unknown = set(data) - set(DEFAULTS)
        if unknown:
            raise ValueError(f"unknown [team] keys: {sorted(unknown)}")
        cfg.update(data)
        base = pathlib.Path(path).resolve().parent
    cfg.update({k: v for k, v in overrides.items() if v is not None})
    for key in _INT_KEYS:
        cfg[key] = int(cfg[key])
    for key in _FLOAT_KEYS:  # timeouts may be fractions of a second
        cfg[key] = float(cfg[key])
    if not isinstance(cfg["codex"], str) or not cfg["codex"].strip():
        raise ValueError("codex must be the Codex executable")
    if not isinstance(cfg["model"], str):
        raise ValueError("model must be a model name, or empty")
    if cfg["worker_lifecycle"] not in ("oneshot", "resident"):
        raise ValueError("worker_lifecycle must be oneshot or resident")
    if not isinstance(cfg["model_provider"], str):
        raise ValueError("model_provider must be a string")
    if not isinstance(cfg["reasoning_effort"], str) or not cfg["reasoning_effort"].strip():
        raise ValueError("reasoning_effort must be a non-empty string")
    if not re.fullmatch(r"[A-Za-z0-9.:-]+", cfg["addr"]):
        raise ValueError("addr must be host:port")
    for _key in ("task_name", "check_all_command", "check_hint", "contract_file",
                 "contract_brief", "protected_paths", "land_note", "prompt_note", "spec_file", "preserve_paths"):
        if not isinstance(cfg[_key], str):
            raise ValueError(_key + " must be a string")
    if not cfg["contract_file"].strip():
        raise ValueError("contract_file must be a non-empty path")
    if cfg["max_rounds"] < 1 or cfg["max_items"] < 1:
        raise ValueError("max_rounds and max_items must be at least 1")
    if not isinstance(cfg["writers"], int) or not 1 <= cfg["writers"] <= 128:
        raise ValueError("writers must be between 1 and 128")
    if cfg["decompose"] not in ("split", "plan"):
        raise ValueError("decompose must be split or plan")
    if cfg["decompose"] == "plan" and cfg["writers"] < 2:
        raise ValueError("decompose = plan needs more than one writer")
    if cfg["decompose"] == "plan" and not cfg["plan_required"]:
        raise ValueError("decompose = plan needs the planning gate (plan_required)")
    if not 1 <= cfg["min_reviews"] <= cfg["max_items"]:
        raise ValueError("min_reviews must be between 1 and max_items")
    if cfg["max_reminders"] < 0:
        raise ValueError("max_reminders must not be negative")
    if cfg["max_respawns"] < 0:
        raise ValueError("max_respawns must not be negative")
    if (
        min(cfg["writer_timeout_secs"], cfg["reviewer_timeout_secs"], cfg["poll_secs"])
        <= 0
    ):
        raise ValueError("timeouts and poll_secs must be positive")
    if cfg["settle_secs"] < 0:
        raise ValueError("settle_secs must not be negative")
    if cfg["runtime"] not in ("pulsing", "rivet"):
        raise ValueError("runtime must be pulsing or rivet")
    if not isinstance(cfg["rivet_endpoint"], str):
        raise ValueError("rivet_endpoint must be the address of the RivetKit bridge, or empty")
    for key in ("stop_when_done", "one_claim_each", "idle_stops"):  # patch_ph12.py
        if not isinstance(cfg[key], bool):
            raise ValueError(key + " must be true or false")
    if not isinstance(cfg["stop_wait_secs"], (int, float)) or isinstance(cfg["stop_wait_secs"], bool) \
            or cfg["stop_wait_secs"] < 0:
        raise ValueError("stop_wait_secs must be a number of at least 0")
    if not isinstance(cfg["idle_reap"], bool):  # patch_ph13.py
        raise ValueError("idle_reap must be true or false")
    if not isinstance(cfg["idle_reap_secs"], (int, float)) or isinstance(cfg["idle_reap_secs"], bool) \
            or cfg["idle_reap_secs"] <= 0:
        raise ValueError("idle_reap_secs must be a number greater than 0")
    if not isinstance(cfg["plan_required"], bool):
        raise ValueError("plan_required must be true or false")
    if not isinstance(cfg["review_required"], bool):
        raise ValueError("review_required must be true or false")
    if not isinstance(cfg["acceptance_required"], bool):
        raise ValueError("acceptance_required must be true or false")
    if cfg["run_budget_secs"] < 0 or cfg["max_letters"] < 0:
        raise ValueError("run_budget_secs and max_letters must not be negative")
    if cfg["plan_min_chars"] < 1:
        raise ValueError("plan_min_chars must be at least 1")
    if cfg["acceptance_timeout_secs"] <= 0:
        raise ValueError("acceptance_timeout_secs must be positive")
    if not isinstance(cfg["acceptance_command"], str):
        raise ValueError("acceptance_command must be a string")
    if not isinstance(cfg["acceptance_command_sandbox"], str):
        raise ValueError("acceptance_command_sandbox must be a string")
    if cfg["acceptance_sandbox"] not in ("none", "bwrap"):
        raise ValueError("acceptance_sandbox must be none or bwrap")
    if not isinstance(cfg["test_command"], str):
        raise ValueError("test_command must be a string")
    if not isinstance(cfg["feedback_command"], str):
        raise ValueError("feedback_command must be a string")
    if not isinstance(cfg["feedback_command_sandbox"], str):
        raise ValueError("feedback_command_sandbox must be a string")
    if not isinstance(cfg["integrate_reserve_secs"], (int, float)) or isinstance(
        cfg["integrate_reserve_secs"], bool
    ) or cfg["integrate_reserve_secs"] < 0:
        raise ValueError("integrate_reserve_secs must be a number >= 0")
    if not isinstance(cfg["unit_gate"], bool):
        raise ValueError("unit_gate must be true or false")
    if not isinstance(cfg["keep_working"], bool):
        raise ValueError("keep_working must be true or false")
    if not isinstance(cfg["late_integrate"], bool):
        raise ValueError("late_integrate must be true or false")
    if not isinstance(cfg["keep_improving"], bool):     # v0.1.2
        raise ValueError("keep_improving must be true or false")
    for key in ("improve_min_secs", "improve_score_timeout_secs", "improve_integrate_secs",
                "improve_reopen_secs"):
        if not isinstance(cfg[key], (int, float)) or isinstance(cfg[key], bool) or cfg[key] < 0:
            raise ValueError(key + " must be a number >= 0")
    for key in ("live_score_secs", "focus_after_frac", "focus_after_secs", "focus_plateau_secs",
                "focus_min_secs", "focus_min_left_secs"):     # v0.1.6
        if not isinstance(cfg[key], (int, float)) or isinstance(cfg[key], bool) or cfg[key] < 0:
            raise ValueError(key + " must be a number >= 0")
    if not isinstance(cfg["team_broadcast"], bool):
        raise ValueError("team_broadcast must be true or false")
    if not 0 <= cfg["focus_explorers"] <= 128:
        raise ValueError("focus_explorers must be between 0 and 128")
    if not isinstance(cfg["focus_skip_suffixes"], str):
        raise ValueError("focus_skip_suffixes must be a string")
    for key in ("focus_keep_margin", "broadcast_min_gain", "plateau_notice_secs",
                "plateau_min_secs"):     # v0.1.7
        if not isinstance(cfg[key], (int, float)) or isinstance(cfg[key], bool) or cfg[key] < 0:
            raise ValueError(key + " must be a number >= 0")
    if not isinstance(cfg["explorer_units"], str):
        raise ValueError("explorer_units must be a string")
    if not isinstance(cfg["turn_checkpoint_secs"], (int, float)) \
            or isinstance(cfg["turn_checkpoint_secs"], bool) or cfg["turn_checkpoint_secs"] < 0:
        raise ValueError("turn_checkpoint_secs must be a number >= 0")
    if not 0 <= cfg["archive_k"] <= 64:
        raise ValueError("archive_k must be between 0 and 64")
    if not isinstance(cfg["archive_skip_suffixes"], str):
        raise ValueError("archive_skip_suffixes must be a string")
    if not isinstance(cfg["yield_after_finish"], bool):      # v0.1.9
        raise ValueError("yield_after_finish must be true or false")
    for key in ("yield_check_secs", "nudge_stagnant_secs", "nudge_min_secs", "nudge_gap"):
        if not isinstance(cfg[key], (int, float)) or isinstance(cfg[key], bool) or cfg[key] < 0:
            raise ValueError(key + " must be a number >= 0")
    if not isinstance(cfg["teamspace"], bool):              # v0.1.10
        raise ValueError("teamspace must be true or false")
    if not isinstance(cfg["shared_tools_dir"], str):
        raise ValueError("shared_tools_dir must be a string")
    if not isinstance(cfg["archive_include_programs"], bool):
        raise ValueError("archive_include_programs must be true or false")
    for key in ("plateau_nudge_secs", "publish_nudge_secs"):
        if not isinstance(cfg[key], (int, float)) or isinstance(cfg[key], bool) or cfg[key] < 0:
            raise ValueError(key + " must be a number >= 0")
    if not isinstance(cfg["mailbox_dm_watch"], bool):        # v0.1.11
        raise ValueError("mailbox_dm_watch must be true or false")
    if not isinstance(cfg["tool_ci_merge"], bool):            # v0.1.17
        raise ValueError("tool_ci_merge must be true or false")
    if not isinstance(cfg["diversity_restart"], bool):       # v0.1.20
        raise ValueError("diversity_restart must be true or false")
    if not isinstance(cfg["program_broadcast"], bool):       # v0.1.23
        raise ValueError("program_broadcast must be true or false")
    if not isinstance(cfg["auto_tasks"], bool):              # v0.1.25
        raise ValueError("auto_tasks must be true or false")
    if not isinstance(cfg["mailbox_task_router"], bool):
        raise ValueError("mailbox_task_router must be true or false")
    if not isinstance(cfg["auto_pr"], bool):
        raise ValueError("auto_pr must be true or false")
    if not isinstance(cfg["auto_pr_team_best_only"], bool):
        raise ValueError("auto_pr_team_best_only must be true or false")
    if not isinstance(cfg["diversity_use_archive"], bool):
        raise ValueError("diversity_use_archive must be true or false")
    if not isinstance(cfg["portfolio_bandit"], bool):
        raise ValueError("portfolio_bandit must be true or false")
    if not 1 <= int(cfg["program_broadcast_lanes"]) <= 32:
        raise ValueError("program_broadcast_lanes must be between 1 and 32")
    if not isinstance(cfg["diversity_score_band_frac"], (int, float)) or cfg["diversity_score_band_frac"] < 0:
        raise ValueError("diversity_score_band_frac must be >= 0")
    if not 1 <= int(cfg["diversity_min_dup"]) <= 64:
        raise ValueError("diversity_min_dup must be between 1 and 64")
    if not 1 <= int(cfg["diversity_restart_count"]) <= 32:
        raise ValueError("diversity_restart_count must be between 1 and 32")
    if not 0 <= int(cfg["diversity_max_waves"]) <= 10:
        raise ValueError("diversity_max_waves must be between 0 and 10")
    if not isinstance(cfg["mailbox_pr_ci"], bool):           # v0.1.18
        raise ValueError("mailbox_pr_ci must be true or false")
    if not isinstance(cfg["pr_ci_timeout_secs"], (int, float)) or cfg["pr_ci_timeout_secs"] <= 0:
        raise ValueError("pr_ci_timeout_secs must be a number > 0")
    if not 1 <= int(cfg.get("island_count", 1)) <= 64:        # v0.1.13
        raise ValueError("island_count must be between 1 and 64")
    if not isinstance(cfg["respawn_backoff_secs"], (int, float)) \
            or isinstance(cfg["respawn_backoff_secs"], bool) or cfg["respawn_backoff_secs"] < 0:
        raise ValueError("respawn_backoff_secs must be a number >= 0")
    if not 0 <= cfg["plateau_nudge_roles"] <= 128:
        raise ValueError("plateau_nudge_roles must be between 0 and 128")
    if not isinstance(cfg["improve_score_command"], str):
        raise ValueError("improve_score_command must be a string")
    if not isinstance(cfg["deliver_command"], str):     # v0.1.3
        raise ValueError("deliver_command must be a string")
    if not isinstance(cfg["skip_contract"], bool):
        raise ValueError("skip_contract must be true or false")
    if not isinstance(cfg["stub_gate"], bool):
        raise ValueError("stub_gate must be true or false")
    if not isinstance(cfg["lease_seconds"], int) or isinstance(cfg["lease_seconds"], bool) \
            or cfg["lease_seconds"] < 60:
        raise ValueError("lease_seconds must be an integer of at least 60")
    if not isinstance(cfg["stub_targets"], bool):
        raise ValueError("stub_targets must be true or false")
    if not isinstance(cfg["stall_seconds"], int) or isinstance(cfg["stall_seconds"], bool) \
            or cfg["stall_seconds"] < 0:
        raise ValueError("stall_seconds must be an integer of at least 0 (0 = off)")
    for key in ("finish_gate", "edit_hint", "evidence_gate", "edit_tools", "evidence_arrow",
                "evidence_examples", "gate_in_sandbox", "executable_evidence"):
        if not isinstance(cfg[key], bool):
            raise ValueError(key + " must be true or false")
    for key in ("evidence_timeout_secs", "evidence_budget_secs"):  # patch_ph14.py
        if not isinstance(cfg[key], (int, float)) or isinstance(cfg[key], bool) or cfg[key] <= 0:
            raise ValueError(key + " must be a number greater than 0")
    if cfg["executable_evidence"] and not (cfg["finish_gate"] and cfg["evidence_gate"]):
        raise ValueError("executable_evidence needs finish_gate and evidence_gate")
    if cfg["executable_evidence"] and cfg["sandbox"] == "bwrap" and not cfg["gate_in_sandbox"]:
        # a server in a sandbox that is not given the gate file reads none of it and refuses nothing
        raise ValueError("executable_evidence needs gate_in_sandbox when the sessions run in a sandbox")
    if not isinstance(cfg["evidence_depth"], bool):  # patch_ph15.py
        raise ValueError("evidence_depth must be true or false")
    if cfg["evidence_depth"] and not cfg["executable_evidence"]:
        raise ValueError("evidence_depth needs executable_evidence")
    if not isinstance(cfg["lenient_artifacts"], bool):  # patch_ph17.py
        raise ValueError("lenient_artifacts must be true or false")
    if cfg["lenient_artifacts"] and not (cfg["finish_gate"] and cfg["evidence_gate"]):
        raise ValueError("lenient_artifacts needs finish_gate and evidence_gate")
    if cfg["lenient_artifacts"] and cfg["sandbox"] == "bwrap" and not cfg["gate_in_sandbox"]:
        # the server that completes the artifacts runs the commands of the evidence lines in the worker's tree
        raise ValueError("lenient_artifacts needs gate_in_sandbox when the sessions run in a sandbox")
    if not isinstance(cfg["fast_team"], bool):  # patch_ph18.py
        raise ValueError("fast_team must be true or false")
    if cfg["fast_team"]:
        missing = [key for key in ("late_integrate", "stub_gate", "finish_gate", "evidence_gate", "edit_tools",
                                   "executable_evidence", "lenient_artifacts", "stop_when_done", "idle_stops")
                   if not cfg.get(key)]
        if missing:
            raise ValueError("fast_team needs " + ", ".join(missing))
        if cfg["sandbox"] == "bwrap" and not (cfg.get("gate_in_sandbox") and cfg.get("sandbox_edit_socket")):
            # the server that applies the edits and runs the checks sits in the worker's sandbox
            raise ValueError("fast_team needs gate_in_sandbox and sandbox_edit_socket when the sessions run in a sandbox")
    if not isinstance(cfg["fast_thorough"], bool):  # patch_ph25.py
        raise ValueError("fast_thorough must be true or false")
    if cfg["fast_thorough"] and not cfg["fast_team"]:
        raise ValueError("fast_thorough needs fast_team")
    if not isinstance(cfg["artifact_ref_max"], int) or isinstance(cfg["artifact_ref_max"], bool) \
            or not 0 <= cfg["artifact_ref_max"] <= 1000:
        raise ValueError("artifact_ref_max must be an integer from 0 to 1000 (0 = the board's own limit)")
    if not isinstance(cfg["check_before_review"], bool):
        raise ValueError("check_before_review must be true or false")
    if cfg["sandbox"] not in ("none", "bwrap"):
        raise ValueError("sandbox must be none or bwrap")
    if not isinstance(cfg["bwrap"], str) or not cfg["bwrap"]:
        raise ValueError("bwrap must be the bubblewrap executable")
    if not isinstance(cfg["sandbox_venv"], str):
        raise ValueError("sandbox_venv must be a path, or empty")
    if not isinstance(cfg["sandbox_bin"], str):
        raise ValueError("sandbox_bin must be a path, or empty")
    if cfg["sandbox"] == "bwrap" and cfg["sandbox_bin"] and not pathlib.Path(
        cfg["sandbox_bin"]
    ).is_dir():
        raise ValueError("sandbox_bin must be a directory")
    if not isinstance(cfg["sandbox_edit_socket"], str):
        raise ValueError("sandbox_edit_socket must be a path, or empty")
    if not isinstance(cfg["sandbox_masks"], list) or any(
        not isinstance(entry, str) or not entry.startswith("/")
        for entry in cfg["sandbox_masks"]
    ):
        raise ValueError("sandbox_masks must be a list of absolute paths")
    if not isinstance(cfg["sandbox_hosts"], str):
        raise ValueError("sandbox_hosts must be a path, or empty")
    if not isinstance(cfg["sandbox_nonet"], str):
        raise ValueError("sandbox_nonet must be a directory, or empty")
    if cfg["sandbox"] == "bwrap" and cfg["sandbox_nonet"]:
        for name in ("nonet.so", "ld.so.preload"):
            if not pathlib.Path(cfg["sandbox_nonet"], name).is_file():
                raise ValueError(
                    f"sandbox_nonet has no {name}: build it from nonet.c, or set it empty"
                )
    if not isinstance(cfg["skeleton"], bool) or not isinstance(cfg["layer_gate"], bool):
        raise ValueError("skeleton and layer_gate must be true or false")
    if cfg["schedule_stages"] < 1:
        raise ValueError("schedule_stages must be at least 1")
    if not 0 <= cfg["stub_rework_ratio"] <= 1:
        raise ValueError("stub_rework_ratio must be between 0 and 1")
    if cfg["gate_rework"] < 0 or cfg["continue_rounds"] < 0:
        raise ValueError("gate_rework and continue_rounds must be non-negative integers")
    for key in (
        "early_stage_secs",
        "continue_floor_secs",
        "compute_cap_secs",
        "review_reserve_secs",
    ):
        if cfg[key] < 0:
            raise ValueError(f"{key} must not be negative")
    if cfg["gate_rework_secs"] <= 0:
        raise ValueError("gate_rework_secs must be positive")
    if not isinstance(cfg["reassign_missing"], int) or cfg["reassign_missing"] < 0:
        raise ValueError("reassign_missing must be a non-negative integer")
    if not isinstance(cfg["reassign_timeout_secs"], (int, float)) or cfg["reassign_timeout_secs"] <= 0:
        raise ValueError("reassign_timeout_secs must be positive")
    if cfg["second_pass"] not in ("", "all", "unfinished"):
        raise ValueError("second_pass must be empty, all or unfinished")
    if cfg["second_pass"] and cfg["second_pass_secs"] <= 0:
        raise ValueError("second_pass_secs must be positive")
    if not isinstance(cfg["skip_review"], bool):
        raise ValueError("skip_review must be true or false")
    if cfg["skip_review"] and cfg["review_required"]:
        raise ValueError("skip_review needs review_required = false: no review will come")
    if not isinstance(cfg["sandbox_mount_masks"], list) or any(
        not isinstance(name, str) or not name or "/" in name
        for name in cfg["sandbox_mount_masks"]
    ):
        raise ValueError("sandbox_mount_masks must be a list of package names")
    if not isinstance(cfg["pythonpath"], list) or any(
        not isinstance(entry, str)
        or not entry
        or entry.startswith("/")
        or ".." in pathlib.PurePosixPath(entry).parts
        for entry in cfg["pythonpath"]
    ):
        raise ValueError("pythonpath must be a list of directories inside the repository")
    if not isinstance(cfg["codex_home_template"], str):
        raise ValueError("codex_home_template must be a path, or empty")
    if not isinstance(cfg["board_tools"], bool):
        raise ValueError("board_tools must be true or false")
    if not isinstance(cfg["board_required"], bool):
        raise ValueError("board_required must be true or false")
    if not isinstance(cfg["board"], str) or not cfg["board"]:
        raise ValueError("board must be a board name")
    if cfg["mode"] not in ("directed", "hybrid", "emergent"):
        raise ValueError("mode must be directed, hybrid or emergent")
    cfg["_base"] = base
    return cfg


def import_path(cfg, root):
    """PYTHONPATH for a working tree at `root`: the tree, then its `pythonpath`
    directories."""
    tree = str(root).rstrip("/")
    return os.pathsep.join(
        [tree] + [f"{tree}/{entry}" for entry in cfg.get("pythonpath") or []]
    )


def items_of(cfg):
    """The review checks of this team: the built-in list, a file of [[items]], or the
    list itself (a team narrowed to some of the built-in checks)."""
    spec = cfg["items"]
    if isinstance(spec, (list, tuple)):
        return sanitize_items(list(spec), cfg["max_items"])
    if spec == "builtin":
        return sanitize_items(BUILTIN_ITEMS, cfg["max_items"])
    path = pathlib.Path(spec)
    if not path.is_absolute():
        path = cfg["_base"] / path
    data = tomllib.loads(path.read_text(encoding="utf-8"))
    return sanitize_items(data.get("items"), cfg["max_items"])
