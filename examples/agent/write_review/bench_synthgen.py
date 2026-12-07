"""Build a synthetic task of a chosen size from the function bank.

    python bench_synthgen.py --out tasks_synth32 --count 32 --writers 4

The task has one module per function, a hidden test file (``test.patch``) that covers
all of them, a few visible tests, the task statement, and a split that gives each
writer about the same amount of code together with a brief holding only its own part
of the specification. Tasks built with the same ``--seed`` are nested: the functions of
the smaller one are the first functions of the larger one. Nothing is written unless
the reference implementation passes every hidden test and the stubs do not.

``--coupling shared-init`` leaves ``synthlib/__init__.py`` without imports, so every
writer has to add the imports and ``__all__`` entries of its own functions to a file
the other writers edit too: a file-level coupling that a split into disjoint files
cannot remove.
"""

from __future__ import annotations

import argparse
import json
import pathlib
import random
import shutil
import subprocess

from bench_synthbank import BANK

TEST_HEADER = "import pytest\nfrom math import isclose\n\n\nfrom synthlib import (\n"
# The `__init__` of the shared-init coupling: an import block and an `__all__` list,
# with room between the two so that they are two places to edit and not one.
EMPTY_INIT = '''"""One module per function. The public names are imported below."""

# Imports: one `from .<name> import <name>` line per public function.


# `__all__` lists the same names. Nothing else lives in this file. The order of the
# names does not matter to the tests; what matters is that every public function is
# both imported and listed.

__all__ = [
    # one `"<name>",` entry per public function
]
'''
CONFIG = """[team]
codex = "{codex}"
model = "{model}"
board_tools = true
board = "synth"
items = "builtin"
max_items = 8
min_reviews = 6
max_rounds = 2
writer_timeout_secs = 1200
reviewer_timeout_secs = 600
settle_secs = 30
test_command = "/opt/venv/bin/python -m pytest tests/test_visible.py -q -p no:cacheprovider"
acceptance_command = "{venv}/bin/python -m pytest tests/test_hidden.py -q"
acceptance_command_sandbox = "/opt/venv/bin/python -m pytest tests/test_hidden.py -q"
acceptance_timeout_secs = 300
acceptance_required = true
acceptance_sandbox = "bwrap"
sandbox = "bwrap"
bwrap = "{bwrap}"
sandbox_venv = "{venv}"
codex_home_template = "{codex_home}"
"""
SHARED_INIT_TASK = (
    "`synthlib/__init__.py` imports nothing yet: every public function has to be "
    "imported there, as `from .<name> import <name>` under the import comment, and "
    'listed in `__all__` as `"<name>",` under the comment inside the list. The hidden '
    "tests import the names from `synthlib`, so a function that is not re-exported "
    "counts as missing.\n\n"
)
SHARED_INIT_BRIEF = (
    "Each writer also adds its own functions to `synthlib/__init__.py`, a file the "
    "other writers edit as well: `from .<name> import <name>` under the import "
    'comment, and `"<name>",` under the comment inside `__all__`. Do not add the '
    "functions of other writers, and change nothing else in that file.\n\n"
)


def _imports(entries):
    names = "".join(f"    {entry.name},\n" for entry in entries)
    return f"{TEST_HEADER}{names})\n\n\n"


def _hidden(entries):
    return _imports(entries) + "\n\n".join(entry.test() for entry in entries)


def _visible(entries, count):
    """A few of the hidden tests, each cut to its first plain assertions: what the
    writers may run, and a sign of what the hidden tests look like."""
    chosen = []
    for step in range(count):
        index = round(step * (len(entries) - 1) / max(count - 1, 1))
        entry = entries[index]
        assertions = []
        for line in entry.tests.splitlines():
            if line.startswith(("    with", "    for")) or len(assertions) == 2:
                break
            if line.startswith("    assert"):
                assertions.append(line)
        if assertions:
            chosen.append((entry, assertions))
    text = _imports([entry for entry, _ in chosen])
    text += "\n\n".join(
        f"def test_{entry.name}():\n" + "\n".join(assertions) + "\n"
        for entry, assertions in chosen
    )
    return text


def _task(entries, coupling):
    bullets = "\n".join(f"- {entry.spec}" for entry in entries)
    layout = (
        "`synthlib/__init__.py` already imports and re-exports every public name: do "
        "not change it, and keep the public names and the module layout.\n\n"
        if coupling == "none"
        else SHARED_INIT_TASK
    )
    return (
        "# Implement synthlib\n\n"
        f"Implement the {len(entries)} functions of the `synthlib` package. Every "
        "function lives in its own module and is a stub that raises "
        "`NotImplementedError`; the docstring of each stub repeats its specification. "
        "Keep the public names and the module layout. " + layout + f"{bullets}\n\n"
        "The visible tests (`tests/test_visible.py`) cover a few of the functions; the "
        "hidden tests cover all of them, including the edge cases above. Nothing here "
        "needs a third-party package.\n"
    )


def _brief(entries, total, coupling):
    layout = (
        "and `synthlib/__init__.py` already imports and re-exports every public "
        "name: do not change it. "
        if coupling == "none"
        else SHARED_INIT_BRIEF
    )
    return (
        f"The `synthlib` package holds {total} small, independent utility functions, "
        "one module per function. Every module is a stub that raises "
        f"`NotImplementedError`. {layout}Other writers own the other "
        f"{total - len(entries)} modules. You own these {len(entries)}; each "
        "specification is also the docstring of its module:\n\n"
        + "\n".join(f"- {entry.spec}" for entry in entries)
        + "\n"
    )


def _split(entries, writers, coupling="none"):
    """Give each writer about the same number of reference lines: the largest pieces
    go first, each to the writer with the least code so far."""
    loads = {f"w{index}": [] for index in range(writers)}
    size = dict.fromkeys(loads, 0)
    position = {entry.name: index for index, entry in enumerate(entries)}
    for entry in sorted(entries, key=lambda item: -item.lines()):
        name = min(size, key=size.get)
        loads[name].append(entry)
        size[name] += entry.lines()
    subtasks = []
    for name, owned in loads.items():
        owned.sort(key=lambda item: position[item.name])
        files = [f"synthlib/{entry.name}.py" for entry in owned]
        if coupling == "shared-init":
            files.append("synthlib/__init__.py")
        subtasks.append(
            {
                "name": name,
                "files": files,
                "functions": [entry.name for entry in owned],
                "lines": size[name],
                "brief": _brief(owned, len(entries), coupling),
            }
        )
    return {"subtasks": subtasks, "coupling": coupling}


def _init(entries):
    lines = [f"from .{entry.name} import {entry.name}" for entry in entries]
    body = "".join(f'    "{entry.name}",\n' for entry in entries)
    return "\n".join(lines) + f"\n\n__all__ = [\n{body}]\n"


def _hidden_patch(text):
    lines = text.splitlines()
    body = "\n".join("+" + line for line in lines)
    return (
        "diff --git a/tests/test_hidden.py b/tests/test_hidden.py\n"
        "new file mode 100644\n"
        "--- /dev/null\n"
        "+++ b/tests/test_hidden.py\n"
        f"@@ -0,0 +1,{len(lines)} @@\n"
        f"{body}\n"
    )


def _write_package(root, entries, gold, init=None):
    package = root / "synthlib"
    package.mkdir(parents=True, exist_ok=True)
    (package / "__init__.py").write_text(
        _init(entries) if init is None else init, encoding="utf-8"
    )
    for entry in entries:
        (package / f"{entry.name}.py").write_text(
            entry.gold if gold else entry.stub(), encoding="utf-8"
        )


def _pytest(root, venv, args):
    return subprocess.run(
        [f"{venv}/bin/python", "-m", "pytest", *args, "-q", "-p", "no:cacheprovider"],
        cwd=root,
        capture_output=True,
        text=True,
    )


def build(
    out,
    count,
    writers,
    seed,
    visible,
    venv,
    codex,
    model,
    bwrap,
    codex_home,
    coupling="none",
):
    if coupling not in ("none", "shared-init"):
        raise SystemExit(f"unknown coupling {coupling!r}: none or shared-init")
    order = list(BANK)
    random.Random(seed).shuffle(order)
    entries = order[:count]
    hidden = _hidden(entries)
    shown = _visible(entries, visible)
    full = _init(entries)

    # The reference implementation passes everything; the stubs do not.
    check = pathlib.Path(out).with_name(pathlib.Path(out).name + ".check")
    shutil.rmtree(check, ignore_errors=True)
    _write_package(check, entries, gold=True, init=full)
    (check / "tests").mkdir()
    (check / "tests" / "test_hidden.py").write_text(hidden, encoding="utf-8")
    (check / "tests" / "test_visible.py").write_text(shown, encoding="utf-8")
    good = _pytest(check, venv, ["tests"])
    summary = good.stdout.strip().splitlines()[-1] if good.stdout.strip() else ""
    if good.returncode != 0:
        print(good.stdout[-4000:])
        raise SystemExit(f"the reference implementation fails: {summary}")
    _write_package(
        check, entries, gold=False, init=full if coupling == "none" else EMPTY_INIT
    )
    bad = _pytest(check, venv, ["tests"])
    shutil.rmtree(check, ignore_errors=True)
    if bad.returncode == 0:
        raise SystemExit("the stubs pass the tests")

    out = pathlib.Path(out)
    shutil.rmtree(out, ignore_errors=True)
    _write_package(
        out / "repo",
        entries,
        gold=False,
        init=full if coupling == "none" else EMPTY_INIT,
    )
    (out / "repo" / "tests").mkdir()
    (out / "repo" / "tests" / "test_visible.py").write_text(shown, encoding="utf-8")
    _write_package(out / "gold", entries, gold=True, init=full)
    (out / "TASK.md").write_text(_task(entries, coupling), encoding="utf-8")
    (out / "test.patch").write_text(_hidden_patch(hidden), encoding="utf-8")
    split = _split(entries, writers, coupling)
    (out / "split.json").write_text(json.dumps(split, indent=1), encoding="utf-8")
    (out / "team.toml").write_text(
        CONFIG.format(
            venv=venv, codex=codex, model=model, bwrap=bwrap, codex_home=codex_home
        ),
        encoding="utf-8",
    )
    print(f"{out}: {summary} on the reference implementation; stubs: {bad.returncode}")
    for subtask in split["subtasks"]:
        print(
            f"  {subtask['name']}: {len(subtask['functions'])} functions, "
            f"{subtask['lines']} lines"
        )
    return out


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", required=True)
    parser.add_argument("--count", type=int, default=32)
    parser.add_argument("--writers", type=int, default=4)
    parser.add_argument("--seed", type=int, default=7)
    parser.add_argument("--visible", type=int, default=4)
    parser.add_argument("--coupling", default="none", choices=("none", "shared-init"))
    parser.add_argument("--venv", required=True)
    parser.add_argument("--codex", default="codex")
    parser.add_argument("--model", default="")
    parser.add_argument("--bwrap", default="bwrap")
    parser.add_argument("--codex-home", default="")
    args = parser.parse_args()
    build(
        args.out,
        args.count,
        args.writers,
        args.seed,
        args.visible,
        args.venv,
        args.codex,
        args.model,
        args.bwrap,
        args.codex_home,
        coupling=args.coupling,
    )


if __name__ == "__main__":
    main()
