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


def _repair_prompt(feedback):
    """The letter of a second round: the checks the agent could have run itself, and
    only those. The acceptance command's output is never shown."""
    tail = ((feedback or {}).get("output_tail") or "").strip()
    return (
        "The project's own checks fail on what you wrote. The change in your working "
        "tree is still there. Fix what these checks report, run them again, then "
        "stop.\n\n```\n" + tail + "\n```"
    )


async def attempt(task_dir, cfg, out_root, timeout, rounds=1):
    """One agent on the task, optionally with `rounds` repair rounds: after a round,
    the project's visible tests are run, and if they fail the next round is told what
    they reported. The hidden acceptance is the verdict at the end and is never shown."""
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
    started = time.monotonic()
    done = []
    feedback = None
    for round_no in range(1, max(1, rounds) + 1):
        sessions = CodexSessions(cfg, "127.0.0.1:0", run_dir, worktree, plain=True)
        tag = "agent" if round_no == 1 else f"agent{round_no}"
        session = await sessions.start("agent", prompt, read_only=False, tag=tag)
        deadline = time.monotonic() + timeout
        while session.running and time.monotonic() < deadline:
            await asyncio.sleep(1)
        timed_out = session.running
        await session.stop()
        usage = session.usage
        done.append(
            {
                "round": round_no,
                "seconds": session.seconds,
                "timed_out": timed_out,
                "exit_code": session.exit_code,
                "usage": usage,
            }
        )
        if round_no == max(1, rounds) or not test_command:
            break
        feedback = await acceptance.run(
            task_dir,
            worktree,
            cfg,
            timeout=cfg.get("acceptance_timeout_secs", 900),
            command=test_command,
            command_sandbox=cfg.get("feedback_command_sandbox") or "",
        )
        if feedback is None or (
            feedback.get("exit_code") == 0 and not feedback.get("timed_out")
        ):
            break  # the checks it can see pass: no reason for another round
        prompt = _repair_prompt(feedback)
    seconds = round(time.monotonic() - started, 1)
    diff = _diff(worktree)
    patch_bytes = len(diff.encode("utf-8"))
    patch_sha = hashlib.sha256(diff.encode("utf-8")).hexdigest()[:16] if diff else ""
    tokens, items = {}, {}
    for record in done:
        usage = record.get("usage") or {}
        for key, value in (usage.get("tokens") or {}).items():
            tokens[key] = tokens.get(key, 0) + value
        for key, value in (usage.get("items") or {}).items():
            items[key] = items.get(key, 0) + value
        record["source"] = usage.get("source")
        record["answered"] = bool(usage.get("answered"))
    result = {
        "task": task_dir.name,
        "run": run_dir.name,
        "worktree": str(worktree),
        "patch": bool(diff.strip()),
        "patch_bytes": patch_bytes,
        "patch_sha": patch_sha,
        "timed_out": done[-1]["timed_out"],
        "session_seconds": seconds,
        "session_exit": done[-1]["exit_code"],
        "rounds": done,
        "feedback": feedback
        and {
            "exit_code": feedback.get("exit_code"),
            "timed_out": feedback.get("timed_out"),
            "seconds": feedback.get("seconds"),
            "output_sha": feedback.get("output_sha"),
        },
        "tokens": tokens,
        "items": items,
        # a session that never reached the model: not a verdict on the agent
        "unfinished": unfinished([{"usage": record.get("usage")} for record in done]),
        # the model answered, and its tokens could not be read
        "untallied": sum(
            1 for record in done if record["answered"] and not record["source"]
        ),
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
    parser.add_argument(
        "--rounds",
        type=int,
        default=1,
        help="repair rounds, each after the project's visible tests failed",
    )
    args = parser.parse_args()
    cfg = config.load(args.config)
    result = asyncio.run(attempt(args.task, cfg, args.out, args.timeout, args.rounds))
    print(json.dumps(result, indent=1))


if __name__ == "__main__":
    main()
