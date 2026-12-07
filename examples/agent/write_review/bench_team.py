"""A decomposing team attempt: several writers own disjoint files, then their work is merged.

The team shape here is C-decompose. ``split.json`` in the task directory gives each
writer a name, the files it owns and, when the task has it, a brief that holds only the
part of the specification that concerns it (``--scope``). The writers run in parallel.
In the shared mode they edit one worktree and see each other's work. In the isolated
mode (``--isolate``) each writer has a worktree of its own and the coordinator merges
the writer branches with git, so a file two writers changed becomes a merge conflict
for the merger to resolve instead of one writer's version silently replacing the
other's. With ``--union`` the conflicting hunks are resolved there and then, both
sides kept, which is what a list of imports needs and nothing more. The union is the
submission; acceptance is the verdict.

With ``--planner`` the split is not the one the task directory holds: one session
reads the task and the repository and writes the plan (the files of every writer and
its brief), which is what a team has to do when nobody prepared the decomposition in
advance. Its cost is the team's.

    python bench_team.py --task <task> --config <team.toml> --out <runs> --isolate --scope
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import pathlib
import shutil
import time

from write_review import acceptance, config
from write_review import worktree as worktree_mod
from write_review.sessions import CodexSessions, unfinished

HEAD = (
    "You are one writer in a decomposing team. Implement only the files listed "
    "below; do not edit any other file and do not edit existing test files. Your "
    "peers own the rest of the package, so a visible test may fail on a function "
    "you do not own: that is expected. Use apply_patch; if it is not on PATH, "
    "rewrite files with a small Python script. Do not ask questions. Stay inside "
    "the repository; do not install packages; do not look for the hidden tests. "
    "Stop when your files are done."
)


PLAN = "plan/split.json"
PLANNER = (
    "You are the planner of a decomposing team. Read the task and the layout of the "
    "repository (list the files and read what the task refers to), then split the "
    "work into at most {workers} parts that can be written in parallel, one writer "
    "per part, each writer seeing only its own part. Give every file that has to "
    "change to the writer of its part, and a file that two writers both have to "
    "change to both. Write the plan to the file `{plan}` and to nothing else, as "
    "JSON:\n\n"
    '{{"subtasks": [{{"name": "w0", "files": ["path/inside/the/repository"], '
    '"brief": "what this writer has to know, and only that"}}, ...]}}\n\n'
    "The brief carries the part of the task this writer owns, in its own words, with "
    "the names and interfaces it shares with the other parts. Do not edit any other "
    "file. Use apply_patch; if it is not on PATH, write the file with a small Python "
    "script. Do not ask questions. Stop when the plan is written.\n\n# Task\n{task}"
)


def _diff(worktree, against="HEAD"):
    return worktree_mod.export_diff(worktree, against) or ""


async def _run_to_end(sessions, role, prompt, read_only, tag, timeout):
    """Start one session and wait for its end or for `timeout`; the session is stopped
    either way. What comes back is its record, without what it wrote."""
    started = time.monotonic()
    session = await sessions.start(role, prompt, read_only=read_only, tag=tag)
    while session.running and time.monotonic() < started + timeout:
        await asyncio.sleep(1)
    timed_out = session.running
    await session.stop()
    return {
        "timed_out": timed_out,
        "seconds": session.seconds,
        "exit_code": session.exit_code,
        "usage": session.usage,
    }


def _check_plan(plan, repo, limit):
    """The plan as the writers need it, or a ValueError that says what is wrong with
    it. Every part has a name of its own and files of the repository (a new file is
    allowed where its directory exists), and there are at most `limit` parts."""
    if not isinstance(plan, dict) or not isinstance(plan.get("subtasks"), list):
        raise ValueError("the plan has no list of subtasks")
    parts = plan["subtasks"]
    if not 1 <= len(parts) <= (limit or len(parts)):
        raise ValueError(f"the plan has {len(parts)} parts, not 1 to {limit}")
    root = pathlib.Path(repo)
    names, checked = set(), []
    for part in parts:
        if not isinstance(part, dict):
            raise ValueError("a part of the plan is not an object")
        name, files = part.get("name"), part.get("files")
        if not isinstance(name, str) or not name or name in names:
            raise ValueError("a part of the plan has no name of its own")
        if not isinstance(files, list) or not files:
            raise ValueError(f"part {name} has no files")
        for path in files:
            pure = pathlib.PurePosixPath(path) if isinstance(path, str) else None
            inside = (
                pure is not None and not pure.is_absolute() and ".." not in pure.parts
            )
            if not inside or not (
                (root / path).is_file() or (root / path).parent.is_dir()
            ):
                raise ValueError(
                    f"part {name} names {path!r}, which is not in the repository"
                )
        if not isinstance(part.get("brief", ""), str):
            raise ValueError(f"the brief of part {name} is not text")
        names.add(name)
        checked.append(
            {"name": name, "files": list(files), "brief": part.get("brief", "")}
        )
    return checked


async def _run_planner(cfg, run_dir, repo, task, limit, timeout):
    """One session that reads the task and the repository and writes the split: the
    files of every writer and its brief. The record holds the plan when there is one,
    and `error` when there is not."""
    worktree = pathlib.Path(run_dir) / "plan"
    worktree_mod.prepare(repo, worktree)
    sessions = CodexSessions(
        cfg,
        "127.0.0.1:0",
        pathlib.Path(run_dir) / "agents" / "planner",
        worktree,
        plain=True,
    )
    record = await _run_to_end(
        sessions,
        "planner",
        PLANNER.format(workers=limit, plan=PLAN, task=task),
        read_only=False,
        tag="planner",
        timeout=timeout,
    )
    path = worktree / PLAN
    try:
        plan = json.loads(path.read_text(encoding="utf-8")) if path.is_file() else None
        record["subtasks"] = _check_plan(plan, repo, limit)
    except (ValueError, OSError) as error:
        record["error"] = str(error)
    return record


def _subtasks(task_dir):
    path = pathlib.Path(task_dir) / "split.json"
    if not path.is_file():
        raise SystemExit(f"{path} is missing; add the file groups for this task")
    data = json.loads(path.read_text(encoding="utf-8"))
    subtasks = data.get("subtasks") or []
    if not subtasks:
        raise SystemExit("split.json has no subtasks")
    return subtasks


def _test_note(cfg):
    command = (cfg.get("test_command") or "").strip()
    return f"\n\n# Test command\n```\n{command}\n```" if command else ""


def _writer_prompt(task, subtask, scope, cfg):
    owned = "\n".join(f"- {path}" for path in subtask["files"])
    brief = subtask.get("brief") if scope else None
    body = f"# Brief\n{brief}" if brief else f"# Task\n{task}"
    return f"{HEAD}\n\n# Your files\n{owned}\n\n{body}{_test_note(cfg)}"


async def _run_writer(cfg, run_dir, worktree, task, subtask, timeout, scope):
    name = subtask["name"]
    prompt = _writer_prompt(task, subtask, scope, cfg)
    agent_dir = pathlib.Path(run_dir) / "agents" / name
    sessions = CodexSessions(cfg, "127.0.0.1:0", agent_dir, worktree, plain=True)
    record = await _run_to_end(
        sessions, name, prompt, read_only=False, tag=name, timeout=timeout
    )
    return {
        "name": name,
        "files": subtask["files"],
        "scoped": bool(scope and subtask.get("brief")),
        **record,
        "patch": _diff(worktree),
        "worktree": str(worktree),
    }


def _commit(worktree, branch, message):
    """Put the working tree on `branch` in one commit. False when there is nothing to
    commit."""
    worktree_mod.git(worktree, "checkout", "-q", "-b", branch)
    worktree_mod.git(worktree, "add", "-A")
    committed = worktree_mod.git(
        worktree, *worktree_mod.AUTHOR, "commit", "-q", "--no-gpg-sign", "-m", message
    )
    return committed.returncode == 0


MARKER = "<<<<<<< "


def _union(worktree, conflicts):
    """Resolve the conflicts of a merge that stopped without a model: for every file
    both sides changed, keep both versions of each conflicting hunk, the lines merged
    so far first (`git merge-file --union`). Returns the files it could not resolve;
    those keep their markers."""
    scratch = worktree / ".git" / "merge-union"
    scratch.mkdir(parents=True, exist_ok=True)
    unresolved = []
    for path in conflicts:
        sides = {}
        for stage, label in ((1, "base"), (2, "ours"), (3, "theirs")):
            shown = worktree_mod.git(worktree, "show", f":{stage}:{path}")
            if shown.returncode != 0:
                break
            (scratch / label).write_text(shown.stdout, encoding="utf-8")
            sides[label] = scratch / label
        if len(sides) == 3:
            merged = worktree_mod.git(
                worktree,
                "merge-file",
                "--union",
                str(sides["ours"]),
                str(sides["base"]),
                str(sides["theirs"]),
            )
            text = sides["ours"].read_text(encoding="utf-8")
            if merged.returncode >= 0 and MARKER not in text:
                (worktree / path).write_text(text, encoding="utf-8")
                continue
        unresolved.append(path)
    shutil.rmtree(scratch, ignore_errors=True)
    return unresolved


def _merge(worktree, result, union=False):
    """Merge one writer's branch into `worktree`. A conflicting merge is concluded at
    once, so the next merge can go on: with `union` the conflicting hunks keep both
    sides, the rest keep their markers for the merger. `conflicts` is the list of the
    files that conflicted with what was merged before, `unresolved` the list of those
    still carrying markers."""
    name = result["name"]
    branch = f"w-{name}"
    source = pathlib.Path(result.pop("worktree"))
    if not result.pop("committed"):
        result["merge"] = "empty"
        return
    fetched = worktree_mod.git(
        worktree, "fetch", "-q", str(source), f"{branch}:{branch}"
    )
    if fetched.returncode != 0:
        result["merge"] = "fetch_failed"
        result["merge_error"] = fetched.stderr[-500:]
        return
    merged = worktree_mod.git(
        worktree, *worktree_mod.AUTHOR, "merge", "--no-edit", "--no-gpg-sign", branch
    )
    conflicts, unresolved = [], []
    if merged.returncode != 0:
        listed = worktree_mod.git(worktree, "diff", "--name-only", "--diff-filter=U")
        conflicts = [line for line in listed.stdout.splitlines() if line.strip()]
        if not conflicts:
            # git stopped without a conflict to list (two histories with no common
            # ancestor, for one): nothing of this writer reached the tree
            result["merge"] = "failed"
            result["merge_error"] = merged.stderr[-500:]
            return
        unresolved = _union(worktree, conflicts) if union else conflicts
        worktree_mod.git(worktree, "add", "-A")
        worktree_mod.git(
            worktree,
            *worktree_mod.AUTHOR,
            "commit",
            "-q",
            "--no-gpg-sign",
            "-m",
            f"merge {branch}" + (" with conflicts" if unresolved else ""),
        )
    result["merge"] = (
        "clean" if not conflicts else "conflict" if unresolved else "union"
    )
    result["conflicts"] = conflicts
    result["unresolved"] = unresolved


async def _run_merger(cfg, run_dir, worktree, task, timeout, conflicts):
    if conflicts:
        state = (
            "These files still contain conflict markers (`<<<<<<<`, `=======`, "
            "`>>>>>>>`): " + ", ".join(f"`{path}`" for path in conflicts) + ". Resolve "
            "every marker so that both sides' intent is kept."
        )
    else:
        state = "No file conflicted."
    prompt = (
        "You are the merger of a decomposing team. The working tree holds your peers' "
        f"edits, merged with git. {state} Make the package import, keep the public API "
        "consistent with the task, and fix only what is needed to integrate the work. "
        "Do not rewrite your peers' modules, do not edit existing test files, do not "
        "install packages, and do not look for the hidden tests. Use apply_patch; if it "
        "is not on PATH, rewrite files with a small Python script. Do not ask "
        f"questions. Stop when the tree is integrated.\n\n# Task\n{task}"
        f"{_test_note(cfg)}"
    )
    agent_dir = pathlib.Path(run_dir) / "agents" / "merger"
    sessions = CodexSessions(cfg, "127.0.0.1:0", agent_dir, worktree, plain=True)
    return await _run_to_end(
        sessions, "merger", prompt, read_only=False, tag="merger", timeout=timeout
    )


def _totals(sessions):
    """Agent-seconds, tokens and completed items of a list of session records."""
    tokens, items = {}, {}
    for record in sessions:
        usage = record.get("usage") or {}
        for key, value in (usage.get("tokens") or {}).items():
            tokens[key] = tokens.get(key, 0) + value
        for key, value in (usage.get("items") or {}).items():
            items[key] = items.get(key, 0) + value
    return {
        "agent_seconds": round(sum(s["seconds"] for s in sessions), 1),
        "tokens": tokens,
        "items": items,
        # a session that never reached the model: not a verdict on the team
        "unfinished": unfinished(sessions),
        # the sessions the model answered whose tokens could not be read
        "untallied": sum(
            1
            for s in sessions
            if (s.get("usage") or {}).get("answered")
            and not (s.get("usage") or {}).get("source")
        ),
    }


WRITERS = 4  # writers of a plan for a task that has no split saying how many


async def attempt(
    task_dir,
    cfg,
    out_root,
    workers,
    timeout,
    merger="never",
    isolate=False,
    scope=False,
    union=False,
    planner=False,
):
    task_dir = pathlib.Path(task_dir)
    run_dir = worktree_mod.new_run_dir(out_root, task_dir.name)
    task = (task_dir / "TASK.md").read_text(encoding="utf-8")
    subtasks = []
    if not planner:
        subtasks = _subtasks(task_dir)
        if workers:
            subtasks = subtasks[:workers]
    started = time.monotonic()
    planner_result = None
    if planner:
        # The split comes from a session that read the task and the repository. A split
        # prepared with the task only says how many writers there are; a task without
        # one, such as a real issue, gets `workers` writers, or WRITERS.
        limit = workers or (
            len(_subtasks(task_dir)) if (task_dir / "split.json").is_file() else WRITERS
        )
        planner_result = await _run_planner(
            cfg, run_dir, task_dir / "repo", task, limit, timeout
        )
        subtasks = planner_result.get("subtasks") or []
    conflicts, unresolved = [], []
    if isolate:
        # Each writer sees only its own worktree; the coordinator merges the branches.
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
                    scope,
                )
                for subtask in subtasks
            )
        )
        worktree = run_dir / "worktree"
        worktree_mod.prepare(task_dir / "repo", worktree)
        # the merged branches are commits: the submission is what they made together,
        # read against the commit the tree started from
        base = worktree_mod.head(worktree)
        patches = run_dir / "patches"
        patches.mkdir()
        for result in results:
            patch = result.pop("patch", "")
            result["patch_bytes"] = len(patch.encode("utf-8"))
            (patches / f"{result['name']}.diff").write_text(patch, encoding="utf-8")
            result["committed"] = bool(patch.strip()) and _commit(
                result["worktree"], f"w-{result['name']}", result["name"]
            )
        for result in results:
            _merge(worktree, result, union)
            conflicts.extend(result.get("conflicts") or [])
            unresolved.extend(result.get("unresolved") or [])
    else:
        worktree = run_dir / "worktree"
        worktree_mod.prepare(task_dir / "repo", worktree)
        base = "HEAD"
        results = await asyncio.gather(
            *(
                _run_writer(cfg, run_dir, worktree, task, subtask, timeout, scope)
                for subtask in subtasks
            )
        )
        for result in results:
            patch = result.pop("patch", "")
            result["patch_bytes"] = len(patch.encode("utf-8"))
    merger_result = None
    if merger == "always" or (merger == "conflict" and unresolved):
        merger_result = await _run_merger(
            cfg, run_dir, worktree, task, timeout, sorted(set(unresolved))
        )
    diff = _diff(worktree, base)
    sessions = list(results) + [s for s in (merger_result, planner_result) if s]
    result = {
        "task": task_dir.name,
        "run": run_dir.name,
        "worktree": str(worktree),
        "isolate": isolate,
        "scoped": scope,
        "union": union,
        "planned": planner,
        "planner": planner_result,
        "workers": results,
        "merger": merger_result,
        "conflicts": sorted(set(conflicts)),
        "unresolved": sorted(set(unresolved)),
        "patch": bool(diff.strip()),
        "patch_bytes": len(diff.encode("utf-8")),
        "patch_sha": (
            hashlib.sha256(diff.encode("utf-8")).hexdigest()[:16] if diff else ""
        ),
        "wall_seconds": round(time.monotonic() - started, 1),
        **_totals(sessions),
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
    parser.add_argument("--workers", type=int, default=0)
    parser.add_argument("--timeout", type=float, default=600)
    parser.add_argument(
        "--merger",
        choices=("never", "conflict", "always"),
        default="never",
        help="run a merger session always, only when files conflicted, or never",
    )
    parser.add_argument("--isolate", action="store_true")
    parser.add_argument("--scope", action="store_true")
    parser.add_argument(
        "--union",
        action="store_true",
        help="resolve conflicting hunks without a model, keeping both sides",
    )
    parser.add_argument(
        "--planner",
        action="store_true",
        help="let a session read the task and write the split, instead of split.json",
    )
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
            scope=args.scope,
            union=args.union,
            planner=args.planner,
        )
    )
    print(json.dumps(result, indent=1))


if __name__ == "__main__":
    main()
