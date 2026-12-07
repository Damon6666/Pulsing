"""Which functions each attempt got right: per-function accuracy under the verdict.

    python bench_perfunction.py --matrix <runs> --task <task_dir> [--out <file.json>]

The verdict of a task is all-or-nothing: one wrong function fails the whole hidden
suite. This looks under it. Every module of a finished attempt is loaded on its own,
and its tests are run; the package's ``__init__`` is bypassed, so a broken export or a
merge marker does not hide which functions are right. For an isolated team the same is
done in every writer's own worktree, for the functions that writer owned: what the
writers got right on their own, next to what survived the merge.

One attempt is evaluated in one subprocess with a time limit: the modules are code the
model wrote.
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import math
import pathlib
import subprocess
import sys
import textwrap

import pytest

from bench_synthbank import BANK

TESTS = {entry.name: entry.tests for entry in BANK}


def _module(path, name):
    """The module at `path`, loaded under a name of its own: the package is not
    imported. None when it does not load."""
    spec = importlib.util.spec_from_file_location(f"perfunction_{name}", path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    try:
        spec.loader.exec_module(module)
    except BaseException:
        return None
    return module


def right(path, name):
    """Does the module at `path` pass the tests of function `name`?"""
    module = _module(path, name)
    function = getattr(module, name, None) if module else None
    if not callable(function):
        return False
    namespace = {name: function, "pytest": pytest, "isclose": math.isclose}
    try:
        exec(
            compile(textwrap.dedent(TESTS[name]), f"<{name} tests>", "exec"), namespace
        )
        return True
    except BaseException:
        return False


def owned_by(result, split):
    """The functions every writer owned, by writer name. The split prepared with the
    task says so, unless a session planned this attempt: then its plan does, by the
    files it gave each writer."""
    task_split = {
        subtask["name"]: subtask["functions"] for subtask in split["subtasks"]
    }
    if not result.get("planned"):
        return task_split
    module_of = {
        f"synthlib/{name}.py": name for names in task_split.values() for name in names
    }
    return {
        writer["name"]: [
            module_of[path] for path in writer.get("files") or [] if path in module_of
        ]
        for writer in result.get("workers") or []
    }


def evaluate(result_path, task_dir):
    """The per-function record of one attempt, read from its result.json."""
    result = json.loads(pathlib.Path(result_path).read_text(encoding="utf-8"))
    split = json.loads(
        (pathlib.Path(task_dir) / "split.json").read_text(encoding="utf-8")
    )
    owned = owned_by(result, split)
    every = sorted(
        {name for subtask in split["subtasks"] for name in subtask["functions"]}
    )
    worktree = pathlib.Path(result["worktree"])
    record = {
        "run": result["run"],
        "passed": bool(
            (result.get("acceptance") or {}).get("exit_code") == 0
            and not (result.get("acceptance") or {}).get("failed")
            and not (result.get("acceptance") or {}).get("errors")
        ),
        "merged": {
            name: right(worktree / "synthlib" / f"{name}.py", name) for name in every
        },
        "local": {},
    }
    if result.get("isolate"):
        for writer, names in owned.items():
            local = worktree.parent / "worktrees" / writer
            record["local"][writer] = {
                name: right(local / "synthlib" / f"{name}.py", name) for name in names
            }
    return record


def _mean(values):
    values = list(values)
    return round(sum(values) / len(values), 3) if values else 0.0


def collect(matrix, task_dir, limit):
    """Evaluate every finished attempt below `matrix`, one subprocess each."""
    records = {}
    for kind_dir in sorted(pathlib.Path(matrix).iterdir()):
        rows = []
        for path in sorted(kind_dir.glob("*/result.json")):
            if json.loads(path.read_text(encoding="utf-8")).get("unfinished"):
                continue
            out = subprocess.run(
                [sys.executable, __file__, "--evaluate", str(path), "--task", task_dir],
                capture_output=True,
                text=True,
                timeout=limit,
            )
            if out.returncode == 0 and out.stdout.strip():
                rows.append(json.loads(out.stdout))
            else:
                rows.append({"run": path.parent.name, "error": out.stderr[-400:]})
        if rows:
            records[kind_dir.name] = rows
    return records


def report(records):
    """Per kind: how much of the task each attempt gets right, on average, under the
    verdict; for isolated teams the same in the writers' own worktrees."""
    summary = {}
    for kind, rows in records.items():
        good = [row for row in rows if "error" not in row]
        merged = [row["merged"] for row in good]
        entry = {
            "runs": len(rows),
            "errors": len(rows) - len(good),
            "pass_rate": _mean(row["passed"] for row in good),
            "function_accuracy": _mean(_mean(flags.values()) for flags in merged),
        }
        local = [row["local"] for row in good if row.get("local")]
        if local:
            entry["writer_accuracy"] = _mean(
                _mean(flags.values()) for run in local for flags in run.values()
            )
            entry["lost_in_merge"] = round(
                entry["writer_accuracy"] - entry["function_accuracy"], 3
            )
        wrong = {}
        for flags in merged:
            for name, flag in flags.items():
                wrong[name] = wrong.get(name, 0) + (not flag)
        entry["most_wrong"] = sorted(
            ((name, count) for name, count in wrong.items() if count),
            key=lambda item: -item[1],
        )[:8]
        summary[kind] = entry
    return summary


def main():
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--matrix")
    parser.add_argument("--task")
    parser.add_argument("--out")
    parser.add_argument("--evaluate")
    parser.add_argument("--limit", type=float, default=180)
    args = parser.parse_args()
    if args.evaluate:
        print(json.dumps(evaluate(args.evaluate, args.task)))
        return
    if not (args.matrix and args.task):
        parser.error("--matrix and --task, or --evaluate with --task")
    records = collect(args.matrix, args.task, args.limit)
    summary = report(records)
    if args.out:
        pathlib.Path(args.out).write_text(
            json.dumps({"summary": summary, "records": records}, indent=1),
            encoding="utf-8",
        )
    print(
        f"{'kind':22s} {'runs':>4s} {'pass':>6s} {'func-acc':>8s} {'writer':>7s} {'lost':>6s}"
    )
    for kind, entry in summary.items():
        print(
            f"{kind:22s} {entry['runs']:>4d} {entry['pass_rate']:>6.2f} "
            f"{entry['function_accuracy']:>8.2f} "
            f"{entry.get('writer_accuracy', float('nan')):>7.2f} "
            f"{entry.get('lost_in_merge', float('nan')):>6.2f}"
        )
    for kind, entry in summary.items():
        if entry["most_wrong"]:
            print(kind, "most often wrong:", entry["most_wrong"])


if __name__ == "__main__":
    main()
