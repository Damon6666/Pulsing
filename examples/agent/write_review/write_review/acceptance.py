"""The acceptance check: the task's own tests, run by code on the writer's working tree.

It is the arbiter, not a report. The command runs in the working tree, its exit code is
the verdict, and the output hash is what the ledger records. The tests live outside the
repository the writer changes, so the writer never sees them.

When the task directory has a ``test.patch``, it is applied to the working tree before
the command runs (so that the hidden fail-to-pass tests are in place) and reverted after.
"""

from __future__ import annotations

import asyncio
import hashlib
import os
import pathlib
import re
import shlex
import subprocess
import sys
import time

from . import config

TAIL = 1500  # characters of output kept in the result and in a send-back


def _git(worktree, *args):
    """A git command in the working tree, captured; returncode 0 on success."""
    return subprocess.run(
        ["git", "-C", str(worktree), *args],
        capture_output=True,
        text=True,
        check=False,
    )


_PATCH_FILE = re.compile(r"^diff --git a/(.+?) b/(.+?)$", re.M)


def _patched_files(patch_path):
    """The files a patch touches, in order, as the repository paths it names."""
    text = pathlib.Path(patch_path).read_text(encoding="utf-8", errors="replace")
    names = []
    for left, right in _PATCH_FILE.findall(text):
        for name in (left, right):
            if name not in names:
                names.append(name)
    return names


def _is_test_path(name):
    """Whether a patch path is a test file (the hidden tests' own domain)."""
    parts = pathlib.PurePosixPath(name).parts
    return (
        "tests" in parts
        or "test" in parts
        or pathlib.PurePosixPath(name).name.startswith("test_")
    )


def _restore_patched_files(worktree, patch_path):
    """The hidden tests own every test file the test patch names.

    A writer that edited one of those files (a test it decided to adjust) must not be
    able to stop the patch from applying, and must not be judged against tests it
    changed. Each test file the patch names goes back to HEAD before the apply; a file
    the patch adds is removed if a writer happened to create one with the same name.
    Source files are left alone: the patch is expected to touch tests only."""
    for name in _patched_files(patch_path):
        if not _is_test_path(name):
            continue
        exists = _git(worktree, "cat-file", "-e", f"HEAD:{name}")
        if exists.returncode == 0:
            _git(worktree, "checkout", "HEAD", "--", name)
        else:
            path = pathlib.Path(worktree) / name
            if path.is_file():
                path.unlink()


def _apply_test_patch(worktree, patch_path):
    """Apply the hidden test patch. Returns True on success."""
    _restore_patched_files(worktree, patch_path)
    result = _git(worktree, "apply", str(patch_path))
    if result.returncode != 0:
        # Already applied (e.g. after a resume): an empty apply is fine.
        check = _git(worktree, "apply", "--check", str(patch_path))
        if check.returncode != 0 and b"Already applied" not in result.stderr.encode():
            return False
    return True


def _revert_test_patch(worktree, patch_path):
    """Revert the hidden test patch so the writer never sees the hidden tests."""
    _git(worktree, "apply", "--reverse", str(patch_path))


def _system_binds():
    """The read-only system directories the acceptance sandbox needs."""
    args = []
    if os.path.isdir("/usr"):
        args += ["--ro-bind", "/usr", "/usr"]
    if os.path.isdir("/etc"):
        args += ["--ro-bind", "/etc", "/etc"]
    for link in ("/bin", "/sbin", "/lib", "/lib64"):
        if os.path.islink(link):
            args += ["--symlink", os.readlink(link), link]
        elif os.path.isdir(link):
            args += ["--ro-bind", link, link]
    return args


def _sandbox_argv(cfg, root, argv, tests=None):
    """Run the acceptance command in a network-less bubblewrap namespace.

    The worktree is the only writable mount; the task venv is read-only at /opt/venv;
    the acceptance tests, if they are a directory, are read-only at /acceptance. The
    host's task directory is never mounted, and --unshare-net keeps the code from
    reaching the network."""
    args = [
        (cfg.get("bwrap") or "bwrap"),
        "--unshare-all",
        "--unshare-net",
        "--die-with-parent",
        "--clearenv",
        "--proc",
        "/proc",
        "--dev",
        "/dev",
        "--tmpfs",
        "/tmp",
    ]
    args += _system_binds()
    args += ["--bind", str(pathlib.Path(root).resolve()), "/repo"]
    venv = (cfg.get("sandbox_venv") or "").strip()
    if venv:
        args += ["--ro-bind", venv, "/opt/venv"]
    if tests is not None and pathlib.Path(tests).is_dir():
        args += ["--ro-bind", str(pathlib.Path(tests).resolve()), "/acceptance"]
    args += [
        "--chdir",
        "/repo",
        "--setenv",
        "HOME",
        "/tmp",
        "--setenv",
        "PATH",
        "/usr/local/bin:/usr/bin:/bin",
        "--setenv",
        "PYTHONPATH",
        config.import_path(cfg, "/repo"),
        "--setenv",
        "TMPDIR",
        "/tmp",
        "--setenv",
        "PYTHONDONTWRITEBYTECODE",
        "1",
        "--",
    ]
    return args + argv


def _sandbox_form(cfg, command, command_sandbox, sandbox):
    """`command` as it runs in the acceptance sandbox: its sandbox form when the task
    names one, or the same command with the task venv at its sandbox mount."""
    if not sandbox:
        return command
    if command_sandbox:
        return command_sandbox
    venv = (cfg.get("sandbox_venv") or "").strip()
    if venv and command.startswith(venv):
        return "/opt/venv" + command[len(venv) :]
    return command


async def run(task_dir, worktree, cfg, timeout=None, command=None, command_sandbox=None):
    """Run the task's acceptance tests, or `acceptance_command`, on a working tree.

    With `command`, the caller's own checks run instead and the hidden test patch is
    neither applied nor looked at: that form is for showing a writer what it could have
    run itself. The result is a claim about the working tree, not about the model's
    description of it: the caller records its exit code and the hash of its output.
    None when the task has neither.
    """
    root = pathlib.Path(worktree)
    sandbox = cfg.get("acceptance_sandbox") == "bwrap"
    own = (command or "").strip()
    command = _sandbox_form(
        cfg,
        own or (cfg.get("acceptance_command") or "").strip(),
        (command_sandbox or "").strip()
        if own
        else (cfg.get("acceptance_command_sandbox") or "").strip(),
        sandbox,
    )
    tests = pathlib.Path(task_dir) / "acceptance" if task_dir is not None else None
    patch_path = pathlib.Path(task_dir) / "test.patch" if task_dir is not None else None
    has_patch = not own and patch_path is not None and patch_path.is_file()

    if command:
        argv = shlex.split(command)
        if not argv:
            return None
    elif tests is not None and tests.is_dir():
        argv = [
            sys.executable,
            "-m",
            "pytest",
            "-c",
            os.devnull,  # never a pytest configuration from a directory above the task
            "/acceptance" if sandbox else str(tests),
            "-q",
            "-p",
            "no:cacheprovider",
        ]
    else:
        return None
    command_text = " ".join(argv)
    if sandbox:
        argv = _sandbox_argv(cfg, root, argv, tests=tests)

    # Apply the hidden test patch so the fail-to-pass tests are in place.
    patched = False
    if has_patch:
        patched = _apply_test_patch(root, patch_path)
        if not patched:
            return {
                "command": command_text,
                "passed": 0,
                "failed": 0,
                "errors": 0,
                "exit_code": -2,
                "timed_out": False,
                "seconds": 0.0,
                "output_sha": "",
                "output_tail": "test.patch apply failed",
            }

    # The working tree is what gets imported. Do not inherit the runner's PYTHONPATH: it
    # may carry the harness's own pytest plugins, which are not the task's environment.
    env = dict(os.environ)
    env["PYTHONPATH"] = config.import_path(cfg, root)
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    t0 = time.monotonic()
    proc = await asyncio.create_subprocess_exec(
        *argv,
        cwd=str(root),
        env=env,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.STDOUT,
    )
    timed_out = False
    try:
        out, _ = await asyncio.wait_for(proc.communicate(), timeout)
    except asyncio.TimeoutError:
        timed_out = True
        proc.kill()
        out, _ = await proc.communicate()
    text = out.decode("utf-8", errors="replace")

    # Revert the hidden test patch so the writer never sees the hidden tests.
    if patched:
        _revert_test_patch(root, patch_path)

    def count(word):
        found = re.search(rf"(\d+) {word}\b", text)
        return int(found.group(1)) if found else 0

    return {
        "command": command_text,
        "passed": count("passed"),
        "failed": count("failed"),
        "errors": count("errors?"),
        "exit_code": proc.returncode,
        "timed_out": timed_out,
        "seconds": round(time.monotonic() - t0, 1),
        "output_sha": hashlib.sha256(text.encode("utf-8")).hexdigest()[:16],
        "output_tail": text[-TAIL:],
    }
