"""Derive a dependency skeleton for a repository and schedule its work units.

The skeleton is intentionally conservative: it reads the repository's Python
imports, groups files into the units a team already uses (split.json or the
planner's issues), and computes dependency layers, a critical path and the
stages the director starts one after another. A parse failure falls back to a
single stage, so the caller can still run the team flat.

There is no duration model here on purpose. Writer time was fitted from past
runs (``stats.py``) and has no signal: many writers end at the timeout cap, so
the observations are censored, and log-seconds on log-stubs gives R^2 = 0.
What the schedule uses is structure only.
"""
from __future__ import annotations

import ast
import dataclasses
import json
import pathlib
from typing import Iterable


@dataclasses.dataclass
class Unit:
    name: str
    files: list[str]
    deps: list[str] = dataclasses.field(default_factory=list)
    layer: int = 0
    stage: int = 0
    stubs: int = 0
    lines: int = 0
    fan_in: int = 0
    critical: bool = False
    weight: float = 1.0

    def as_dict(self):
        return dataclasses.asdict(self)


def _module_name(path: str) -> str:
    p = path[:-3] if path.endswith(".py") else path
    p = p.replace("/", ".")
    return p[:-9] if p.endswith(".__init__") else p


def _stub_count(tree: ast.AST) -> int:
    count = 0
    for node in ast.walk(tree):
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        body = list(node.body)
        if (
            body
            and isinstance(body[0], ast.Expr)
            and isinstance(body[0].value, ast.Constant)
            and isinstance(body[0].value.value, str)
        ):
            body = body[1:]
        if not body:
            count += 1
        elif len(body) == 1 and isinstance(body[0], ast.Pass):
            count += 1
        elif (
            len(body) == 1
            and isinstance(body[0], ast.Expr)
            and isinstance(body[0].value, ast.Constant)
            and body[0].value.value is Ellipsis
        ):
            count += 1
        elif (
            len(body) == 1
            and isinstance(body[0], ast.Raise)
            and isinstance(body[0].exc, ast.Call)
            and getattr(body[0].exc.func, "id", "") == "NotImplementedError"
        ):
            count += 1
    return count


def stub_count(source) -> int:
    """Functions of one module that are still stubs: no body, `pass`, `...`, or
    `raise NotImplementedError`."""
    return _stub_count(ast.parse(source))


def _resolve_from(module: str, path: str, node: ast.ImportFrom) -> str:
    if not node.level:
        return node.module or ""
    if path.endswith("__init__.py"):
        package = module
    else:
        package = module.rsplit(".", 1)[0] if "." in module else ""
    parts = package.split(".") if package else []
    up = node.level - 1
    if up:
        parts = parts[:-up] if up <= len(parts) else []
    tail = [node.module] if node.module else []
    return ".".join([p for p in parts + tail if p])


def _imports(tree: ast.AST, module: str, path: str) -> Iterable[str]:
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom):
            base = _resolve_from(module, path, node)
            names = [base] if base else []
            for alias in node.names:
                if alias.name != "*":
                    names.append(f"{base}.{alias.name}" if base else alias.name)
            yield from names
        elif isinstance(node, ast.Import):
            for alias in node.names:
                yield alias.name


def _scan(repo: pathlib.Path) -> tuple[dict[str, str], dict[str, int], dict[str, int]]:
    """module -> file, file -> stubs, file -> lines, for the repository's own code."""
    module_file: dict[str, str] = {}
    stubs: dict[str, int] = {}
    lines: dict[str, int] = {}
    for path in sorted(repo.rglob("*.py")):
        rel = path.relative_to(repo).as_posix()
        parts = set(path.relative_to(repo).parts)
        if parts & {"tests", "test", "docs", "doc", ".git", "venv", ".venv", "build", "dist"}:
            continue
        module_file[_module_name(rel)] = rel
        try:
            text = path.read_text(errors="replace")
            tree = ast.parse(text)
        except (OSError, SyntaxError):
            stubs[rel] = 0
            lines[rel] = 0
            continue
        stubs[rel] = _stub_count(tree)
        lines[rel] = text.count("\n") + 1
    return module_file, stubs, lines


def _aggregate(module_file: dict[str, str]) -> str | None:
    """The `__init__.py` that is the repository's own package: the one whose directory
    holds most of the code. Importing it imports the whole library, so it is a public
    surface, not a work dependency. A subpackage's `__init__.py` is a real module and
    stays one."""
    inits = [rel for rel in module_file.values() if rel.endswith("/__init__.py")]
    if not inits:
        return None
    root = {rel: rel.rsplit("/", 1)[0] + "/" for rel in inits}

    def covered(rel):
        prefix = root[rel]
        return sum(1 for other in module_file.values() if other.startswith(prefix))

    best = max(inits, key=covered)
    return best if covered(best) * 2 >= len(module_file) else None


def _split_units(parts) -> list[Unit]:
    return [Unit(name=part["name"], files=list(part.get("files") or [])) for part in parts]


def _link(units: list[Unit], module_file: dict[str, str], repo: pathlib.Path) -> None:
    file_unit = {f: u.name for u in units for f in u.files}
    by_name = {u.name: u for u in units}
    aggregate = _aggregate(module_file)
    for unit in units:
        seen = set()
        for rel in unit.files:
            path = repo / rel
            try:
                tree = ast.parse(path.read_text(errors="replace"))
            except (OSError, SyntaxError):
                continue
            for imp in _imports(tree, _module_name(rel), rel):
                target_file = module_file.get(imp)
                if not target_file or target_file == rel or target_file == aggregate:
                    continue
                owner = file_unit.get(target_file)
                if owner and owner != unit.name and owner not in seen:
                    seen.add(owner)
                    unit.deps.append(owner)
        unit.deps = sorted(seen)
        for dep in unit.deps:
            by_name[dep].fan_in += 1


def _layers(units: list[Unit]) -> list[list[str]]:
    by_name = {u.name: u for u in units}
    indeg = {u.name: len([d for d in u.deps if d in by_name]) for u in units}
    ready = sorted([name for name, n in indeg.items() if n == 0])
    layers: list[list[str]] = []
    placed = set()
    while ready:
        layer = sorted(ready)
        layers.append(layer)
        ready = []
        for name in layer:
            placed.add(name)
            for unit in units:
                if name in unit.deps:
                    indeg[unit.name] -= 1
                    if indeg[unit.name] == 0 and unit.name not in placed:
                        ready.append(unit.name)
        ready = sorted(set(ready))
    if len(placed) < len(units):
        # an import cycle: what is left starts together
        layers.append(sorted(u.name for u in units if u.name not in placed))
    for idx, layer in enumerate(layers):
        for name in layer:
            by_name[name].layer = idx
    return layers


def _weight(unit: Unit) -> float:
    """How much a unit holds: stubs dominate, then size, then how many units build on
    it. Used only to order units when a budget is too small for all of them."""
    return 1.0 + unit.stubs + 0.02 * unit.lines + unit.fan_in


def _critical_path(units: list[Unit]) -> list[str]:
    """The heaviest dependency chain, using layers to break import cycles."""
    by_name = {u.name: u for u in units}
    order = sorted(units, key=lambda u: (u.layer, u.name))
    dist: dict[str, float] = {}
    prev: dict[str, str | None] = {}
    for unit in order:
        deps = [d for d in unit.deps if d in by_name and by_name[d].layer < unit.layer]
        if deps:
            top = max(deps, key=lambda d: dist.get(d, 0.0))
            dist[unit.name] = unit.weight + dist.get(top, 0.0)
            prev[unit.name] = top
        else:
            dist[unit.name] = unit.weight
            prev[unit.name] = None
    end = max(dist, key=dist.get)
    path = []
    while end is not None:
        path.append(end)
        end = prev[end]
    path.reverse()
    for name in path:
        by_name[name].critical = True
    return path


def _stages(layers: list[list[str]], count: int) -> list[list[str]]:
    """Consecutive layers cut into at most `count` stages, each holding about as many
    units as the ideal size total / count; on a tie the fewer stages win.

    A stage is what starts together. One layer per stage serialises the team behind
    its smallest units; one stage is the flat schedule everyone starts in.
    """
    flat = [name for layer in layers for name in layer]
    if count <= 1 or len(layers) <= 1:
        return [flat] if flat else []
    sizes = [len(layer) for layer in layers]
    prefix = [0]
    for size in sizes:
        prefix.append(prefix[-1] + size)
    n = len(sizes)
    ideal = prefix[-1] / count
    # best[(j, g)]: the least "largest distance from the ideal size" over the ways to
    # cut the first j layers into g stages, and where the last of them begins
    best = {(0, 0): (0.0, None)}
    for g in range(1, min(count, n) + 1):
        for j in range(g, n + 1):
            for i in range(g - 1, j):
                prev = best.get((i, g - 1))
                if prev is None:
                    continue
                worst = max(prev[0], abs(prefix[j] - prefix[i] - ideal))
                cur = best.get((j, g))
                if cur is None or worst < cur[0]:
                    best[(j, g)] = (worst, i)
    stages_of = min(
        range(1, min(count, n) + 1), key=lambda g: (best[(n, g)][0], g)
    )
    bounds = []
    j = n
    while j > 0:
        i = best[(j, stages_of)][1]
        bounds.append((i, j))
        j, stages_of = i, stages_of - 1
    bounds.reverse()
    return [flat[prefix[i]:prefix[j]] for i, j in bounds]


def build(repo, parts, stages: int = 2) -> dict:
    repo = pathlib.Path(repo)
    module_file, stubs, lines = _scan(repo)
    if parts:
        units = _split_units(parts)
    else:
        units = [Unit(name=pathlib.Path(rel).stem, files=[rel])
                 for rel in module_file.values()]
    _link(units, module_file, repo)
    for unit in units:
        unit.stubs = sum(stubs.get(f, 0) for f in unit.files)
        unit.lines = sum(lines.get(f, 0) for f in unit.files)
        unit.weight = _weight(unit)
    layers = _layers(units)
    critical = _critical_path(units)
    groups = _stages(layers, int(stages))
    for idx, names in enumerate(groups):
        for name in names:
            next(u for u in units if u.name == name).stage = idx
    units.sort(key=lambda u: (u.stage, -u.weight, u.name))
    return {
        "repo": str(repo),
        "units": [u.as_dict() for u in units],
        "layers": layers,
        "stages": groups,
        "critical_path": critical,
        "fallback": len(layers) == 1 and len(units) > 1,
    }


def dump(schedule: dict, path) -> None:
    pathlib.Path(path).write_text(json.dumps(schedule, indent=2))
