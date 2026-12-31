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
        errors="replace",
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


def _preserve_list(value):
    if isinstance(value, (list, tuple)):
        return [str(v).strip() for v in value if str(v).strip()]
    text = str(value or "")
    for sep in (",", ";", ":"):
        text = text.replace(sep, " ")
    return [p.strip() for p in text.split() if p.strip()]


def prepare(repo, dest, preserve=""):
    """Copy `repo` to `dest` and make it a git repository with one baseline commit, so
    that `git diff HEAD` is the writer's change and the original is never touched.
    `preserve` lists relative paths to copy explicitly (e.g. a task's reference dir)
    even when the task repository ignores them; it is data from the task pack."""
    shutil.copytree(repo, dest, ignore=shutil.ignore_patterns(*IGNORED))
    for rel in _preserve_list(preserve):
        src_path = pathlib.Path(repo) / rel
        if src_path.exists():
            dst_path = pathlib.Path(dest) / rel
            dst_path.parent.mkdir(parents=True, exist_ok=True)
            subprocess.run(["sudo", "-n", "cp", "-a", str(src_path), str(dst_path)], check=True)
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
    for root, dirs, files in os.walk(worktree):
        if ".git" in dirs:
            dirs.remove(".git")
        for fn in files:
            p = os.path.join(root, fn)
            try:
                st = os.lstat(p)
                if not os.path.islink(p) and not (st.st_mode & 0o400):
                    os.chmod(p, st.st_mode | 0o400)
            except OSError:
                pass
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
