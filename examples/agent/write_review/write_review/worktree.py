"""The writer's working tree: a copy of the repository with one baseline commit."""

from __future__ import annotations

import os
import pathlib
import shutil
import subprocess
import time

# Never copied from the source repository
IGNORED = (
    ".git",
    "__pycache__",
    ".pytest_cache",
    ".mypy_cache",
    ".ruff_cache",
    ".venv",
    "venv",
    "node_modules",
)
# Never part of the change under review, whatever the repository's own .gitignore says
EXCLUDED = "__pycache__/\n*.pyc\n.pytest_cache/\n.mypy_cache/\n.ruff_cache/\n"
AUTHOR = ("-c", "user.name=write-review", "-c", "user.email=write-review@localhost")
# The baseline commit is dated with this fixed time, so two worktrees prepared from one
# repository have the very same baseline commit. The branches made in them then share
# that ancestor, which is what a three-way merge needs; dated with the time of the
# `prepare` call, they would be histories with nothing in common, and git refuses to
# merge those.
BASELINE_DATE = "2000-01-01T00:00:00+00:00"


def git(repo, *args, env=None):
    return subprocess.run(
        ["git", "-C", str(repo), *args],
        capture_output=True,
        text=True,
        env=env,
        input=None,
        check=False,
    )


def new_run_dir(out_root, name):
    """A directory for one attempt on a task, named by the time and the task. Attempts
    that start in the same second get a serial number, so a matrix never collides."""
    stamp = time.strftime("%Y%m%d-%H%M%S")
    base = f"{stamp}-{name}"
    for serial in range(1, 1000):
        run_dir = pathlib.Path(out_root) / (f"{base}-{serial}" if serial > 1 else base)
        try:
            run_dir.mkdir(parents=True)
        except FileExistsError:
            continue
        return run_dir
    raise RuntimeError(f"{out_root} has too many attempts named {stamp}-{name}")


def prepare(repo, dest):
    """Copy `repo` to `dest` and make it a git repository with one baseline commit, so
    that `git diff HEAD` is the writer's change and the original is never touched."""
    shutil.copytree(repo, dest, ignore=shutil.ignore_patterns(*IGNORED))
    if git(dest, "init", "-q", "-b", "main").returncode != 0:
        raise RuntimeError(f"git init failed in {dest}")
    git(dest, "add", "-A")
    committed = git(
        dest,
        *AUTHOR,
        "commit",
        "-q",
        "--allow-empty",
        "--no-gpg-sign",
        "-m",
        "baseline",
        env=dict(
            os.environ, GIT_AUTHOR_DATE=BASELINE_DATE, GIT_COMMITTER_DATE=BASELINE_DATE
        ),
    )
    if committed.returncode != 0:
        raise RuntimeError(f"the baseline commit failed: {committed.stderr.strip()}")
    exclude = dest / ".git" / "info" / "exclude"
    exclude.parent.mkdir(parents=True, exist_ok=True)
    exclude.write_text(EXCLUDED, encoding="utf-8")
    return dest


def export_diff(worktree, against="HEAD"):
    """`git diff` of the working tree against `against`, HEAD by default, new files
    included, read through a temporary index so the repository's own index and files
    are not touched. A tree that holds commits of its own (the merged branches of a
    team) is compared with the commit it started from. None on error."""
    index = pathlib.Path(worktree) / ".git" / "write-review-index"
    env = dict(os.environ, GIT_INDEX_FILE=str(index))
    try:
        if git(worktree, "read-tree", against, env=env).returncode != 0:
            return None
        git(worktree, "add", "-A", env=env)
        out = git(worktree, "diff", "--cached", "--binary", against, env=env)
        return out.stdout if out.returncode == 0 else None
    finally:
        index.unlink(missing_ok=True)


def head(worktree):
    """The commit a worktree is at."""
    return git(worktree, "rev-parse", "HEAD").stdout.strip()
