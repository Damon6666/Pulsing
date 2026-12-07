"""One model attempt on a task, with the patch captured from the worktree.

This is the single-agent baseline for the collaboration experiments. It deliberately
does not use the mailbox or the board: the artifact is `git diff HEAD`, and the verdict is
the task's acceptance command. A session that ends without a reply still counts if it left
a patch.

    python bench_single.py --task <task> --config <team.toml> --out <runs>
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import pathlib
import time

from write_review import acceptance, config
from write_review import worktree as worktree_mod
from write_review.sessions import CodexSessions, unfinished


def _diff(worktree):
    return worktree_mod.export_diff(worktree) or ""


async def attempt(task_dir, cfg, out_root, timeout):
    task_dir = pathlib.Path(task_dir)
    run_dir = worktree_mod.new_run_dir(out_root, task_dir.name)
    worktree = run_dir / "worktree"
    worktree_mod.prepare(task_dir / "repo", worktree)
    task = (task_dir / "TASK.md").read_text(encoding="utf-8")
    test_command = (cfg.get("test_command") or "").strip()
    prompt = (
        "You are a coding agent. Implement the task in the current repository. "
        "Use apply_patch; if it is not on PATH, rewrite files with a small Python "
        "script. Do not ask questions. Stay inside the repository; do not install "
        "packages; do not edit existing test files. There is no upstream patch or "
        "hidden test in this environment; work from the task and the repository. Stop "
        "when the change is complete.\n\n# Task\n" + task
    )
    if test_command:
        prompt += "\n\n# Test command\n```\n" + test_command + "\n```"
    sessions = CodexSessions(cfg, "127.0.0.1:0", run_dir, worktree, plain=True)
    started = time.monotonic()
    session = await sessions.start("agent", prompt, read_only=False, tag="agent")
    deadline = started + timeout
    while session.running and time.monotonic() < deadline:
        await asyncio.sleep(1)
    timed_out = session.running
    await session.stop()
    seconds = round(time.monotonic() - started, 1)
    diff = _diff(worktree)
    patch_bytes = len(diff.encode("utf-8"))
    patch_sha = hashlib.sha256(diff.encode("utf-8")).hexdigest()[:16] if diff else ""
    usage = session.usage
    result = {
        "task": task_dir.name,
        "run": run_dir.name,
        "worktree": str(worktree),
        "patch": bool(diff.strip()),
        "patch_bytes": patch_bytes,
        "patch_sha": patch_sha,
        "timed_out": timed_out,
        "session_seconds": seconds,
        "session_exit": session.exit_code,
        "tokens": (usage or {}).get("tokens") or {},
        "items": (usage or {}).get("items") or {},
        # a session that never reached the model: not a verdict on the agent
        "unfinished": unfinished([{"usage": usage}]),
        # the model answered, and its tokens could not be read
        "untallied": int(bool(usage and usage["answered"]) and not usage["source"]),
        "acceptance": None,
    }
    if result["patch"]:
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
    parser.add_argument("--timeout", type=float, default=900)
    args = parser.parse_args()
    cfg = config.load(args.config)
    result = asyncio.run(attempt(args.task, cfg, args.out, args.timeout))
    print(json.dumps(result, indent=1))


if __name__ == "__main__":
    main()
