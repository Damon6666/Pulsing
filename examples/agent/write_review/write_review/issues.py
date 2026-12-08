"""The planner's work items: a decomposition a session wrote, validated by code.

The planner answers with a short architecture note and one fenced JSON block:

    {"items": [{"name": "login", "intent": "what this item changes and why",
                "files": ["src/login.py"], "done": "what is true when it is finished",
                "check": "pytest tests/test_login.py -q"}]}

`parse_issues` finds that block, checks what a writer needs -- a name of its own,
files inside the repository, a "done" statement and a visible check -- and returns the
items together with the note, the block removed. What the model wrote is the plan; what
the code accepts is the contract.
"""

from __future__ import annotations

import json
import pathlib
import re

BLOCK = re.compile(r"```(?:json)?\s*(\{.*?\})\s*```", re.S)


def _name(raw):
    """A writer's role name: lowercase, short, safe as a mailbox and a board task."""
    slug = re.sub(r"[^a-z0-9]+", "_", str(raw or "").strip().lower()).strip("_")
    return slug[:32]


def parse_issues(text, repo, limit):
    """(the architecture note, the items) from the planner's reply. ValueError says
    exactly what is wrong with it: it is the planning gate's refusal."""
    if not isinstance(text, str) or not text.strip():
        raise ValueError("the planner returned nothing")
    items, note = None, text
    for match in BLOCK.finditer(text):
        try:
            data = json.loads(match.group(1))
        except ValueError:
            continue
        if isinstance(data, dict) and isinstance(data.get("items"), list):
            items = data["items"]
            note = (text[: match.start()] + text[match.end() :]).strip()
            break
    if items is None:
        raise ValueError("the planner wrote no JSON block with items")
    root = pathlib.Path(repo)
    checked, names = [], set()
    for item in items:
        if not isinstance(item, dict):
            raise ValueError("an item of the plan is not an object")
        name = _name(item.get("name"))
        if not name or name in names or name == "planner":
            raise ValueError(f"an item has no name of its own: {item.get('name')!r}")
        files = item.get("files")
        if not isinstance(files, list) or not files or not all(
            isinstance(path, str) and path for path in files
        ):
            raise ValueError(f"item {name} names no files")
        for path in files:
            pure = pathlib.PurePosixPath(path)
            inside = not pure.is_absolute() and ".." not in pure.parts
            if not inside or not (
                (root / path).is_file() or (root / path).parent.is_dir()
            ):
                raise ValueError(
                    f"item {name} names {path!r}, which is not in the repository"
                )
        check = item.get("check")
        if not isinstance(check, str) or not check.strip():
            raise ValueError(f"item {name} has no visible check")
        names.add(name)
        checked.append(
            {
                "name": name,
                "files": list(files),
                "brief": str(item.get("intent", "")).strip(),
                "done": str(item.get("done", "")).strip(),
                "check": check.strip(),
            }
        )
    limit = int(limit)
    if not 1 <= len(checked) <= limit:
        raise ValueError(f"the plan has {len(checked)} items, not 1 to {limit}")
    return note, checked
