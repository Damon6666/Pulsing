"""Fit simple priors for unit duration from past team runs.

The model is deliberately small: log(seconds) ~ intercept + slope*log1p(stubs),
plus stub-bucket medians and a P90 residual ratio. With a dozen runs this is
more stable than a learned model, and it degrades to global medians.
"""
from __future__ import annotations

import json
import math
import pathlib
import statistics
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))
from pulsing_core import skeleton  # noqa: E402


def _parts(task_dir: pathlib.Path, state: dict) -> list[dict]:
    res = state.get("res") or {}
    issues = res.get("issues") or []
    if issues:
        return issues
    split = task_dir / "split.json"
    if split.is_file():
        return json.loads(split.read_text()).get("subtasks") or []
    return []


def collect(runs: list[tuple[pathlib.Path, pathlib.Path]]) -> list[dict]:
    rows = []
    for task_dir, run_dir in runs:
        state_path = run_dir / "state.json"
        if not state_path.is_file():
            continue
        state = json.loads(state_path.read_text())
        parts = _parts(task_dir, state)
        if not parts:
            continue
        sched = skeleton.build(task_dir / "repo", parts)
        by_name = {u["name"]: u for u in sched["units"]}
        for session in (state.get("res") or {}).get("sessions") or []:
            role = session.get("role")
            seconds = session.get("seconds")
            if role not in by_name or not seconds:
                continue
            if role.startswith("review_") or role == "planner":
                continue
            unit = by_name[role]
            rows.append({
                "task": task_dir.name,
                "run": run_dir.name,
                "role": role,
                "stubs": unit["stubs"],
                "lines": unit["lines"],
                "seconds": float(seconds),
            })
    return rows


def fit(rows: list[dict]) -> dict:
    points = [(math.log1p(max(0, r["stubs"])), math.log(max(1.0, r["seconds"])))
              for r in rows]
    if len(points) < 3:
        med = statistics.median([r["seconds"] for r in rows]) if rows else 600.0
        return {"global_p50": med, "global_p90": med * 1.8, "n": len(rows)}
    n = len(points)
    mx = sum(p[0] for p in points) / n
    my = sum(p[1] for p in points) / n
    var = sum((p[0] - mx) ** 2 for p in points)
    cov = sum((p[0] - mx) * (p[1] - my) for p in points)
    slope = cov / var if var else 0.0
    intercept = my - slope * mx
    residuals = [p[1] - (intercept + slope * p[0]) for p in points]
    ss_res = sum(r * r for r in residuals)
    ss_tot = sum((p[1] - my) ** 2 for p in points)
    r2 = 1 - ss_res / ss_tot if ss_tot else 0.0
    residuals.sort()
    q90 = residuals[min(len(residuals) - 1, int(0.9 * len(residuals)))]
    p90_ratio = math.exp(q90) if q90 > 0 else 1.8

    buckets: dict[str, dict] = {}
    ranges = [(0, 1), (2, 4), (5, 9), (10, 19), (20, 39), (40, 999999)]
    for lo, hi in ranges:
        vals = sorted(r["seconds"] for r in rows if lo <= r["stubs"] <= hi)
        if not vals:
            continue
        p50 = vals[len(vals) // 2]
        p90 = vals[min(len(vals) - 1, int(0.9 * len(vals)))]
        buckets[str(lo)] = {"hi": hi, "n": len(vals), "p50": p50, "p90": p90}

    return {
        "n": n,
        "slope": slope,
        "intercept": intercept,
        "r2": round(r2, 3),
        "p90_ratio": round(p90_ratio, 3),
        "buckets": buckets,
        "global_p50": statistics.median([r["seconds"] for r in rows]),
        "points": rows,
    }


def main(run_args: list[str], out: str) -> None:
    runs = []
    for arg in run_args:
        task_dir, _, run_dir = arg.partition("=")
        runs.append((pathlib.Path(task_dir), pathlib.Path(run_dir)))
    rows = collect(runs)
    priors = fit(rows)
    priors.pop("points", None)
    pathlib.Path(out).write_text(json.dumps(priors, indent=2))
    print(f"rows={priors.get('n')} r2={priors.get('r2')} "
          f"p90_ratio={priors.get('p90_ratio')} -> {out}")
    for key, rec in (priors.get("buckets") or {}).items():
        print(f"  stubs>={key}: n={rec['n']} p50={rec['p50']:.0f}s p90={rec['p90']:.0f}s")


if __name__ == "__main__":
    main(sys.argv[1:-1], sys.argv[-1])
