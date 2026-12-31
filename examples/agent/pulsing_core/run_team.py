"""One attempt of the write-review team on a task, in the shape the matrix reads.

This is the team the example is about: a director, one writer and the reviewers,
talking over Pulsing mailboxes -- and, when the team has a board, opening, claiming
and finishing work there -- with the acceptance check as the verdict and rounds of
send-back and repair when it fails. The writer is one session for the whole task:
this is the vertical team (verification and repair), not the decomposing one.

    python bench_pulsing.py --task <task> --config <team.toml> --out <runs>

An attempt runs in a process of its own, the way the example is deployed: the Pulsing
runtime of one team holds its mailboxes under fixed names, so two teams cannot share
one runtime. The matrix calls `attempt` with the config path and gets the child's
result back; `sessions=` runs the team here instead (the scripted tests do that).
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import os
import pathlib
import subprocess
import sys
import time

import pulsing as pul

from pulsing_core import acceptance, config, director, taskpack
from pulsing_core import worktree as worktree_mod
from pulsing_core.ledger import Ledger
from pulsing_core.mail import TeamMail
from pulsing_core.sessions import CodexSessions

_started = {"done": False}
_lock = None


async def _start(cfg):
    """The Pulsing runtime is one per process: `_attempt_here` runs one team."""
    global _lock
    if _started["done"]:
        return
    if _lock is None:
        _lock = asyncio.Lock()
    async with _lock:
        if not _started["done"]:
            if not pul.is_initialized():
                await pul.init(addr=cfg.get("addr"))
            _started["done"] = True


def _usage(session):
    """What a session used, when it is a session of a process (a scripted one is not)."""
    return getattr(session, "usage", None) if hasattr(session, "proc") else None


def _cap(cfg, timeout=None):
    """How long one attempt may take: the rounds' own timeouts, with a margin. The
    matrix's --timeout is applied as the writer cap before this is called, so the two
    numbers cannot drift apart."""
    rounds = max(1, cfg.get("max_rounds", 1))
    sessions = cfg.get("writer_timeout_secs", 900) + cfg.get("reviewer_timeout_secs", 600)
    return round(1.2 * rounds * sessions + cfg.get("acceptance_timeout_secs", 900))


async def attempt(
    task_dir,
    cfg,
    out_root,
    timeout=None,
    sessions=None,
    config_path=None,
    run_dir=None,
    writers=None,
    reviewers=None,
    plan=False,
):
    """One attempt: in a child process when this is a matrix call with a config path,
    here when the caller brings its own sessions (scripted) or its own runtime.
    `writers` > 1 decomposes the team: the parts come from the task's split.json, or,
    with `plan`, from the planner session's items. `reviewers` caps the review checks
    (and min_reviews with it)."""
    if timeout:
        cfg = dict(cfg, writer_timeout_secs=float(timeout))
    if sessions is None and config_path is not None:
        return await _in_child(
            task_dir, cfg, out_root, timeout, config_path, writers, reviewers, plan
        )
    if writers:
        cfg = dict(cfg, writers=int(writers))
    if plan:
        cfg = dict(cfg, decompose="plan", plan_required=True)
    if reviewers:
        cfg = dict(cfg, **review_limits(cfg, reviewers))
    return await _attempt_here(task_dir, cfg, out_root, timeout, sessions, run_dir)


def review_limits(cfg, reviewers):
    """How many review checks a team has, and the least that must answer: a team with
    one reviewer cannot need six replies. The built-in list is narrowed to the first
    `reviewers` checks; a task that names its own list keeps it, capped."""
    from pulsing_core.checklist import BUILTIN_ITEMS

    count = max(1, int(reviewers))
    spec = cfg.get("items")
    return {
        "max_items": count,
        "min_reviews": min(cfg.get("min_reviews", 1), count),
        "items": BUILTIN_ITEMS[:count] if spec == "builtin" else spec,
    }


async def _in_child(
    task_dir, cfg, out_root, timeout, config_path, writers=None, reviewers=None, plan=False
):
    task_dir = pathlib.Path(task_dir)
    out_root = pathlib.Path(out_root)
    run_dir = worktree_mod.new_run_dir(out_root, task_dir.name)
    args = [
        sys.executable,
        str(pathlib.Path(__file__).resolve()),
        "--task",
        str(task_dir),
        "--config",
        str(config_path),
        "--out",
        str(out_root),
        "--run-dir",
        str(run_dir),
    ]
    if writers:
        args += ["--writers", str(writers)]
    if reviewers:
        args += ["--reviewers", str(reviewers)]
    if plan:
        args += ["--plan"]
    if timeout:
        args += ["--writer-timeout", str(float(timeout))]
    log_path = run_dir / "team.log"
    log_path.parent.mkdir(parents=True, exist_ok=True)
    cap = _cap(cfg, timeout)
    started = time.monotonic()
    with log_path.open("wb") as log:
        try:
            completed = await asyncio.to_thread(
                subprocess.run, args, stdout=log, stderr=subprocess.STDOUT, timeout=cap
            )
        except subprocess.TimeoutExpired:
            return {
                "task": task_dir.name,
                "run": run_dir.name,
                "worktree": str(run_dir / "worktree"),
                "pulsing": True,
                "verdict": "timed out",
                "patch": False,
                "wall_seconds": round(time.monotonic() - started, 1),
                "agent_seconds": 0.0,
                "sessions": [],
                "tokens": {},
                "items": {},
                # the team was cut off from outside: not a verdict on it
                "unfinished": True,
                "untallied": 0,
                "acceptance": None,
            }
    result_path = run_dir / "result.json"
    if completed.returncode != 0 or not result_path.is_file():
        tail = ""
        try:
            tail = log_path.read_text(encoding="utf-8", errors="replace")[-600:]
        except OSError:
            pass
        return {
            "task": task_dir.name,
            "run": run_dir.name,
            "worktree": str(run_dir / "worktree"),
            "pulsing": True,
            "verdict": f"the team exited {completed.returncode}",
            "error": tail,
            "patch": False,
            "wall_seconds": round(time.monotonic() - started, 1),
            "agent_seconds": 0.0,
            "sessions": [],
            "tokens": {},
            "items": {},
            "unfinished": True,
            "untallied": 0,
            "acceptance": None,
        }
    return json.loads(result_path.read_text(encoding="utf-8"))


async def _attempt_here(task_dir, cfg, out_root, timeout=None, sessions=None, run_dir=None):
    task_dir = pathlib.Path(task_dir)
    run_dir = (
        pathlib.Path(run_dir)
        if run_dir is not None
        else worktree_mod.new_run_dir(out_root, task_dir.name)
    )
    run_dir.mkdir(parents=True, exist_ok=True)
    worktree = run_dir / "worktree"
    worktree_mod.prepare(task_dir / "repo", worktree, preserve=cfg.get("preserve_paths", ""))
    task = (task_dir / "TASK.md").read_text(encoding="utf-8")
    items = config.items_of(cfg)
    board = cfg["board"] if (cfg["mode"] in ("hybrid", "emergent") or cfg["board_tools"]) else None
    rivet = cfg.get("runtime") == "rivet"
    if not rivet:
        await _start(cfg)
    started = time.monotonic()
    if rivet:
        # `runtime = "rivet"`: the board and the mailboxes are RivetKit actors; no Pulsing node is started
        from pulsing_core.rivet_runtime import RivetMail

        mail = await RivetMail.start(
            run_dir, board=board, endpoint=(cfg.get("rivet_endpoint") or "").strip() or None
        )
    else:
        mail = await TeamMail.start(run_dir, board=board)
    if not rivet and cfg.get("mailbox_pr_ci"):
        try:
            (worktree / ".pulsing").mkdir(parents=True, exist_ok=True)
            (worktree / ".pulsing" / "mail_seed").write_text(str(mail.seed) + "\n", encoding="utf-8")
        except Exception:
            pass
    if sessions is None:
        sessions = CodexSessions(cfg, mail.seed, run_dir, worktree, board=board)
    elif callable(sessions):
        sessions = sessions(worktree)
    if os.environ.get("BENCH_DEBUG"):
        print(f"debug: sandbox={sessions.sandbox} python={sessions.sandbox_python}", flush=True)
        print(f"debug: sandbox_dirs={sessions.sandbox_dirs}", flush=True)
        print(f"debug: server_env={sessions.server_env('writer')}", flush=True)
        print(f"debug: sys.path={[p for p in sys.path if p.startswith('/data')]}", flush=True)
    ledger = Ledger(run_dir)
    try:
        res = await director.run_team(
            mail,
            sessions,
            cfg,
            task,
            worktree,
            ledger,
            items,
            state_path=run_dir / "state.json",
            mode="codex",
            run_dir=run_dir,
            task_dir=task_dir,
            acceptance_runner=acceptance.run,
        )
    finally:
        await sessions.stop_all()
    diff = worktree_mod.export_diff(worktree) or ""
    tokens, done = {}, {}
    for session in sessions.all:
        usage = _usage(session) or {}
        for key, value in (usage.get("tokens") or {}).items():
            tokens[key] = tokens.get(key, 0) + value
        for key, value in (usage.get("items") or {}).items():
            done[key] = done.get(key, 0) + value
    records = [
        {
            "role": session.role,
            "tag": session.tag,
            "seconds": session.seconds,
            "exit_code": session.exit_code,
            "answered": (_usage(session) or {}).get("answered"),
            "source": (_usage(session) or {}).get("source"),
        }
        for session in sessions.all
    ]
    processes = [session for session in sessions.all if hasattr(session, "proc")]
    writers = set(res.get("writers") or ["writer"])
    # a writer none of whose sessions got an answer from the model. With a second pass a
    # later session may have answered for a first one that was cut off.
    writer_missing = False
    for role in writers:
        mine = [
            (_usage(session) or {}).get("answered")
            for session in processes
            if session.role == role
        ]
        if mine and not any(mine):
            writer_missing = True
    # a failed turn that the session retried inside itself is not a verdict on the
    # team; a session that never got an answer is (writer_missing / res.error).
    failed_turns = any((_usage(session) or {}).get("failed_turns") for session in processes)
    result = {
        "task": task_dir.name,
        "run": run_dir.name,
        "worktree": str(worktree),
        "pulsing": not rivet,
        "runtime": cfg.get("runtime", "pulsing"),
        "board": board,
        "verdict": res.get("verdict"),
        "review_rounds": res.get("rounds"),
        "patch": bool(diff.strip()),
        "patch_bytes": len(diff.encode("utf-8")),
        "patch_sha": (
            hashlib.sha256(diff.encode("utf-8")).hexdigest()[:16] if diff else ""
        ),
        "wall_seconds": round(time.monotonic() - started, 1),
        "agent_seconds": round(sum(session.seconds for session in sessions.all), 1),
        "sessions": records,
        "tokens": tokens,
        "items": done,
        # the writer never got an answer from the model: not a verdict on the team;
        # a reviewer that stays silent is part of the protocol (min_reviews).
        # A failed turn that was retried inside its session does not discard the
        # attempt: the run reached a verdict, and that verdict is the sample.
        "unfinished": bool(res.get("error")) or writer_missing,
        "failed_turns": failed_turns,
        "writers": sorted(writers),
        "untallied": sum(
            1
            for session in processes
            if (_usage(session) or {}).get("answered")
            and not (_usage(session) or {}).get("source")
        ),
        "acceptance": res.get("acceptance"),
        # what the workers' loops and the director recorded on their own (v0.1.3): every
        # session's outcome and, for a dead one, its error and log tail; the passes, the
        # kept best of every unit and the delivery runs
        "writer_states": res.get("writer_states"),
        "worker_sessions": res.get("sessions"),
        "improve": res.get("improve"),
        "deliver": res.get("deliver"),
    }
    if result["acceptance"] is None and result["patch"]:
        result["acceptance"] = await acceptance.run(
            task_dir,
            worktree,
            cfg,
            timeout=cfg.get("acceptance_timeout_secs", 900),
        )
    (run_dir / "result.json").write_text(json.dumps(result, indent=1), encoding="utf-8")
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--task", required=True)
    parser.add_argument("--config", required=True)
    parser.add_argument("--out", required=True)
    parser.add_argument("--timeout", type=float, default=None)
    parser.add_argument(
        "--run-dir", default=None, help="the directory of this attempt, made by the caller"
    )
    parser.add_argument(
        "--writers", type=int, default=None, help="more than one decomposes the team"
    )
    parser.add_argument(
        "--reviewers", type=int, default=None, help="how many review checks the team has"
    )
    parser.add_argument(
        "--plan", action="store_true", help="the planner session writes the items"
    )
    parser.add_argument(
        "--writer-timeout",
        type=float,
        default=None,
        help="the per-writer cap the matrix asked for",
    )
    args = parser.parse_args()
    cfg = taskpack.apply(config.load(args.config), args.task)
    if args.writer_timeout:
        cfg = dict(cfg, writer_timeout_secs=args.writer_timeout)
    if args.writers:
        cfg = dict(cfg, writers=args.writers)
    if args.plan:
        cfg = dict(cfg, decompose="plan", plan_required=True)
    if args.reviewers:
        cfg = dict(cfg, **review_limits(cfg, args.reviewers))
    result = asyncio.run(
        _attempt_here(args.task, cfg, args.out, args.timeout, run_dir=args.run_dir)
    )
    print(json.dumps(result, indent=1))


if __name__ == "__main__":
    main()
