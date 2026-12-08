"""One attempt of the write-review team on a task, in the shape the matrix reads.

This is the team the example is about: a director, one writer and the reviewers,
talking over Pulsing mailboxes -- and, when the team has a board, opening, claiming
and finishing work there -- with the acceptance check as the verdict and rounds of
send-back and repair when it fails. The writer is one session for the whole task:
this is the vertical team (verification and repair), not the decomposing one.

    python bench_pulsing.py --task <task> --config <team.toml> --out <runs>

The attempt is judged and costed like the others: the acceptance is the verdict, and
the cost is every session the team ran -- writer, reviewers, planner -- with their
tokens, read the same way as a single agent's.
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import pathlib
import time

import pulsing as pul

from write_review import acceptance, config, director
from write_review import worktree as worktree_mod
from write_review.ledger import Ledger
from write_review.mail import TeamMail
from write_review.sessions import CodexSessions, unfinished

_started = {"done": False}
_lock = None


async def _start(cfg):
    """The Pulsing runtime is one per process: a matrix runs several attempts at once."""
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


async def attempt(task_dir, cfg, out_root, timeout=None, sessions=None):
    task_dir = pathlib.Path(task_dir)
    run_dir = worktree_mod.new_run_dir(out_root, task_dir.name)
    worktree = run_dir / "worktree"
    worktree_mod.prepare(task_dir / "repo", worktree)
    task = (task_dir / "TASK.md").read_text(encoding="utf-8")
    items = config.items_of(cfg)
    board = cfg["board"] if (cfg["mode"] == "hybrid" or cfg["board_tools"]) else None
    await _start(cfg)
    started = time.monotonic()
    mail = await TeamMail.start(run_dir, board=board)
    if sessions is None:
        sessions = CodexSessions(cfg, mail.seed, run_dir, worktree, board=board)
    elif callable(sessions):
        sessions = sessions(worktree)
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
    writer_missing = any(
        session.role == "writer" and not (_usage(session) or {}).get("answered")
        for session in processes
    )
    result = {
        "task": task_dir.name,
        "run": run_dir.name,
        "worktree": str(worktree),
        "pulsing": True,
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
        # a reviewer that stays silent is part of the protocol (min_reviews)
        "unfinished": bool(res.get("error"))
        or writer_missing
        or unfinished([{"usage": _usage(session)} for session in processes]),
        "untallied": sum(
            1
            for session in processes
            if (_usage(session) or {}).get("answered")
            and not (_usage(session) or {}).get("source")
        ),
        "acceptance": res.get("acceptance"),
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
    args = parser.parse_args()
    cfg = config.load(args.config)
    result = asyncio.run(attempt(args.task, cfg, args.out, args.timeout))
    print(json.dumps(result, indent=1))


if __name__ == "__main__":
    main()
