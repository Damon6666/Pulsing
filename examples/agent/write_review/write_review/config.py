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

DEFAULTS = {
    "name": "write-review",
    # The Codex executable that runs every worker, and the model it is asked for. An
    # empty model means "whatever this Codex is configured with". Where a model is
    # served is Codex's own setting (model_providers in its config.toml), so any
    # provider Codex can talk to will do.
    "codex": "codex",
    "model": "",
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
    # hybrid = letters plus board claims and evidence. emergent is a protocol preset
    # covered by the board tests, not by this fixed write-review pipeline.
    "mode": "directed",
}
_INT_KEYS = (
    "max_rounds",
    "min_reviews",
    "max_items",
    "max_reminders",
    "max_letters",
    "plan_min_chars",
)
_FLOAT_KEYS = (
    "writer_timeout_secs",
    "reviewer_timeout_secs",
    "settle_secs",
    "poll_secs",
    "run_budget_secs",
    "acceptance_timeout_secs",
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
    if not re.fullmatch(r"[A-Za-z0-9.:-]+", cfg["addr"]):
        raise ValueError("addr must be host:port")
    if cfg["max_rounds"] < 1 or cfg["max_items"] < 1:
        raise ValueError("max_rounds and max_items must be at least 1")
    if not isinstance(cfg["writers"], int) or not 1 <= cfg["writers"] <= 64:
        raise ValueError("writers must be between 1 and 64")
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
    if (
        min(cfg["writer_timeout_secs"], cfg["reviewer_timeout_secs"], cfg["poll_secs"])
        <= 0
    ):
        raise ValueError("timeouts and poll_secs must be positive")
    if cfg["settle_secs"] < 0:
        raise ValueError("settle_secs must not be negative")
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
    if not isinstance(cfg["check_before_review"], bool):
        raise ValueError("check_before_review must be true or false")
    if cfg["sandbox"] not in ("none", "bwrap"):
        raise ValueError("sandbox must be none or bwrap")
    if not isinstance(cfg["bwrap"], str) or not cfg["bwrap"]:
        raise ValueError("bwrap must be the bubblewrap executable")
    if not isinstance(cfg["sandbox_venv"], str):
        raise ValueError("sandbox_venv must be a path, or empty")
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
