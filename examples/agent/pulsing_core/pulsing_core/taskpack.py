"""Task-pack adapter for Pulsing Core.

A task directory is data, not core code: TASK.md (prompt), split.json (units),
watch/check scripts, and an optional task.toml describing the task's gate commands
and generic prompt hooks.  This module reads that manifest; it contains no dataset
names or paths.
"""
from __future__ import annotations

import pathlib

try:
    import tomllib
except ImportError:  # Python 3.10
    import tomli as tomllib

TASK_KEYS = {
    "name": "task_name",
    "check_all_command": "check_all_command",
    "feedback_command": "feedback_command",
    "check_hint": "check_hint",
    "contract_file": "contract_file",
    "contract_brief": "contract_brief",
    "protected_paths": "protected_paths",
    "land_note": "land_note",
    "prompt_note": "prompt_note",
    "spec_file": "spec_file",
    "preserve_paths": "preserve_paths",
    "improve_score_command": "improve_score_command",
    "deliver_command": "deliver_command",
}


def load_task_config(task_dir):
    path = pathlib.Path(task_dir) / "task.toml"
    if not path.is_file():
        return {}
    data = tomllib.loads(path.read_text(encoding="utf-8"))
    task = data.get("task") or {}
    unknown = set(task) - set(TASK_KEYS)
    if unknown:
        raise ValueError(f"unknown [task] keys in {path}: {sorted(unknown)}")
    out = {}
    for key, value in task.items():
        if not isinstance(value, str):
            raise ValueError(f"[task] {key} in {path} must be a string")
        out[TASK_KEYS[key]] = value
    return out


def apply(cfg, task_dir):
    """Return a copy of cfg with task manifest defaults merged in."""
    base = dict(cfg)
    for key, value in load_task_config(task_dir).items():
        if not base.get(key):
            base[key] = value
    return base
