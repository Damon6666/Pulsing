"""A decomposing team attempt: several writers own disjoint files in one worktree.

The team shape here is C-decompose. One worktree is prepared once; each writer gets the
task statement and a list of files it owns, and all writers run in parallel. The union of
their edits is the submission; acceptance is the verdict. A merger session can then
check integration and fix only what is needed.

    python bench_team.py --task <task> --config <team.toml> --out <runs> --workers 4
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import pathlib
import subprocess
import time

from write_review import acceptance, config
from write_review import worktree as worktree_mod
from write_review.sessions import CodexSessions


def _diff(worktree):
    return worktree_mod.export_diff(worktree) or ""


def _subtasks(task_dir):
    path = pathlib.Path(task_dir) / "split.json"
    if not path.is_file():
        raise SystemExit(f"{path} is missing; add the file groups for this task")
    data = json.loads(path.read_text(encoding="utf-8"))
    subtasks = data.get("subtasks") or []
    if not subtasks:
        raise SystemExit("split.json has no subtasks")
    return subtasks


async def _run_writer(cfg, run_dir, worktree, task, subtask, timeout):
    name = subtask["name"]
    files = subtask["files"]
    owned = "\n".join(f"- {path}" for path in files)
    prompt = (
        "You are one writer in a decomposing team. Implement only the files listed "
        "below; do not edit other files and do not edit existing test files. The full "
        "task describes every function, but your peers own the rest. Use apply_patch; "
        "if it is not on PATH, rewrite files with a small Python script. Do not ask "
        "questions. Stay inside the repository; do not install packages.\n\n"
        f"# Your files\n{owned}\n\n# Task\n{task}"
    )
    agent_dir = pathlib.Path(run_dir) / "agents" / name
    sessions = CodexSessions(cfg, "127.0.0.1:0", agent_dir, worktree, plain=True)
    started = time.monotonic()
    session = await sessions.start(name, prompt, read_only=False, tag=name)
    deadline = started + timeout
    while session.running and time.monotonic() < deadline:
        await asyncio.sleep(1)
    timed_out = session.running
    await session.stop()
    return {
        "name": name,
        "files": files,
        "timed_out": timed_out,
        "seconds": round(time.monotonic() - started, 1),
        "exit_code": session.exit_code,
        "patch": _diff(worktree),
    }


async def _run_merger(cfg, run_dir, worktree, task, timeout):
    prompt = (
        "You are the merger of a decomposing team. The working tree contains your "
        "peers' edits. Check that the files import and that the public API is "
        "consistent; fix only what is needed. Do not edit existing test files and do "
        "not install packages. Use apply_patch. Do not ask questions.\n\n"
        f"# Task\n{task}"
    )
    agent_dir = pathlib.Path(run_dir) / "agents" / "merger"
    sessions = CodexSessions(cfg, "127.0.0.1:0", agent_dir, worktree, plain=True)
    started = time.monotonic()
    session = await sessions.start("merger", prompt, read_only=False, tag="merger")
    deadline = started + timeout
    while session.running and time.monotonic() < deadline:
        await asyncio.sleep(1)
    timed_out = session.running
    await session.stop()
    return {
        "timed_out": timed_out,
        "seconds": round(time.monotonic() - started, 1),
        "exit_code": session.exit_code,
    }


async def attempt(task_dir, cfg, out_root, workers, timeout, merger, isolate=False):
    task_dir = pathlib.Path(task_dir)
    stamp = time.strftime("%Y%m%d-%H%M%S")
    run_dir = pathlib.Path(out_root) / f"{stamp}-{task_dir.name}"
    run_dir.mkdir(parents=True, exist_ok=True)
    task = (task_dir / "TASK.md").read_text(encoding="utf-8")
    subtasks = _subtasks(task_dir)
    if workers:
        subtasks = subtasks[:workers]
    started = time.monotonic()
    if isolate:
        # Each writer sees only its own worktree; the coordinator merges the patches.
        for subtask in subtasks:
            worktree_mod.prepare(
                task_dir / "repo", run_dir / "worktrees" / subtask["name"]
            )
        results = await asyncio.gather(
            *(
                _run_writer(
                    cfg,
                    run_dir,
                    run_dir / "worktrees" / subtask["name"],
                    task,
                    subtask,
                    timeout,
                )
                for subtask in subtasks
            )
        )
        worktree = run_dir / "worktree"
        worktree_mod.prepare(task_dir / "repo", worktree)
        patches = run_dir / "patches"
        patches.mkdir()
        for result in results:
            patch = result.pop("patch", "")
            result["patch_bytes"] = len(patch.encode("utf-8"))
            if not patch.strip():
                result["applied"] = False
                continue
            patch_path = patches / f"{result['name']}.diff"
            patch_path.write_text(patch, encoding="utf-8")
            applied = subprocess.run(
                ["git", "-C", str(worktree), "apply", str(patch_path)],
                capture_output=True,
                text=True,
                check=False,
            )
            result["applied"] = applied.returncode == 0
            if applied.returncode != 0:
                result["apply_error"] = applied.stderr[-500:]
    else:
        worktree = run_dir / "worktree"
        worktree_mod.prepare(task_dir / "repo", worktree)
        results = await asyncio.gather(
            *(
                _run_writer(cfg, run_dir, worktree, task, subtask, timeout)
                for subtask in subtasks
            )
        )
    merger_result = None
    if merger:
        merger_result = await _run_merger(cfg, run_dir, worktree, task, timeout)
    diff = _diff(worktree)
    patch_bytes = len(diff.encode("utf-8"))
    result = {
        "task": task_dir.name,
        "run": run_dir.name,
        "worktree": str(worktree),
        "isolate": isolate,
        "workers": results,
        "merger": merger_result,
        "patch": bool(diff.strip()),
        "patch_bytes": patch_bytes,
        "patch_sha": (
            hashlib.sha256(diff.encode("utf-8")).hexdigest()[:16] if diff else ""
        ),
        "wall_seconds": round(time.monotonic() - started, 1),
        "acceptance": None,
    }
    if result["patch"]:
        result["acceptance"] = await acceptance.run(
            task_dir,
            worktree,
            cfg,
            timeout=cfg.get("acceptance_timeout_secs", 900),
        )
    (run_dir / "result.json").write_text(
        json.dumps(result, indent=1), encoding="utf-8"
    )
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--task", required=True)
    parser.add_argument("--config", required=True)
    parser.add_argument("--out", required=True)
    parser.add_argument("--workers", type=int, default=0)
    parser.add_argument("--timeout", type=float, default=600)
    parser.add_argument("--merger", action="store_true")
    parser.add_argument("--isolate", action="store_true")
    args = parser.parse_args()
    cfg = config.load(args.config)
    result = asyncio.run(
        attempt(
            args.task,
            cfg,
            args.out,
            args.workers,
            args.timeout,
            args.merger,
            isolate=args.isolate,
        )
    )
    print(json.dumps(result, indent=1))


if __name__ == "__main__":
    main()
