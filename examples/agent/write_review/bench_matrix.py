"""Run one task under several conditions and tabulate the result.

    python bench_matrix.py --task <task> --config <team.toml> --out <runs> \\
        --jobs single:8,team:4,team-iso:4,team-iso-scope:4 --concurrency 8

A job is ``<kind>:<repeats>``. ``single`` is one agent on the whole task. ``team`` is
the decomposing team with one shared worktree; ``-iso`` gives each writer a worktree of
its own and merges the branches; ``-scope`` gives each writer only its own part of the
specification; ``-merger`` adds a merger session, ``-conflict`` only when files
conflicted; ``-union`` resolves conflicting hunks without a model, both sides kept;
``-planner`` has a session write the split instead of taking it from the task.
With ``--jobs ""`` nothing runs and the table of an earlier run is printed
again.

The table gives, for each kind, the pass rate with its Wilson interval, the
agent-seconds per attempt, the wall-clock seconds, the tokens and the tool calls per
attempt, and for ``single`` the pass rate of the best of k samples, over all k-subsets
of the samples. The same numbers go to ``summary.json``, with what kept the failed
attempts from passing. Every line of the log starts with the time of day: a run goes
on for hours.

Two things keep an outage of the model gateway from becoming a result. A job waits
while the gateway is down, and an attempt with a session the model never answered is
repeated; those attempts stay on disk and are only counted (the ``lost`` column).
"""

from __future__ import annotations

import argparse
import asyncio
import itertools
import json
import math
import pathlib
import statistics
import time
import urllib.error
import urllib.request

try:
    import tomllib
except ImportError:  # Python 3.10
    import tomli as tomllib

import bench_pulsing
import bench_single
import bench_team
from write_review import config

PROBE_EVERY = 60  # seconds between two probes of a gateway that is down
BACKOFF = (20, 40, 80, 160, 300)
_down_until = 0.0  # on the monotonic clock, until when the gateway is known to be down


def parse_job(job):
    kind, _, repeats = job.partition(":")
    parts = kind.split("-")
    if parts[0] not in ("single", "team", "pulsing"):
        raise SystemExit(f"unknown job {job!r}: it starts with single, team or pulsing")
    if not (repeats or "1").isdigit() or int(repeats or 1) < 1:
        raise SystemExit(f"unknown job {job!r}: the repeat count must be at least 1")
    flags = set(parts[1:])
    unknown = flags - {
        "iso",
        "scope",
        "merger",
        "conflict",
        "union",
        "planner",
        "repair",
        "split",
        "plan",
        "r1",
        "r8",
    }
    if unknown:
        raise SystemExit(f"unknown flags in {job!r}: {sorted(unknown)}")
    if parts[0] == "pulsing" and flags - {"split", "plan", "r1", "r8"}:
        raise SystemExit(
            f"unknown flags in {job!r}: the Pulsing team takes only -split, -plan, -r1, -r8"
        )
    if parts[0] != "pulsing" and flags & {"split", "plan", "r1", "r8"}:
        raise SystemExit(f"{job!r}: -split, -plan and -r1/-r8 are the Pulsing team's")
    if "split" in flags and "plan" in flags:
        raise SystemExit(
            f"{job!r}: the split is either static or written by the planner"
        )
    if "repair" in flags and parts[0] != "single":
        raise SystemExit(f"unknown job {job!r}: repair rounds are a single agent's")
    merger = (
        "always"
        if "merger" in flags
        else "conflict"
        if "conflict" in flags
        else "never"
    )
    return {
        "kind": kind,
        "single": parts[0] == "single",
        "pulsing": parts[0] == "pulsing",
        "isolate": "iso" in flags,
        "scope": "scope" in flags,
        "merger": merger,
        "union": "union" in flags,
        "planner": "planner" in flags,
        # a single agent that is shown the project's visible checks and tries again
        "rounds": 2 if "repair" in flags else 1,
        # the Pulsing team decomposed: one writer per part of the task's split.json
        "split": "split" in flags,
        # ... or the planner session writes the items (the planning gate is on)
        "plan": "plan" in flags,
        # how many review checks the Pulsing team has (1 or 8; None keeps the config's)
        "reviewers": 1 if "r1" in flags else 8 if "r8" in flags else None,
        "repeats": int(repeats or 1),
    }


def model_url(cfg):
    """The Responses endpoint the sessions talk to, read from the Codex home they get."""
    home = (cfg.get("codex_home_template") or "").strip()
    path = pathlib.Path(home) / "config.toml" if home else None
    if path is None or not path.is_file():
        return None
    data = tomllib.loads(path.read_text(encoding="utf-8"))
    provider = data.get("model_providers", {}).get(data.get("model_provider"), {})
    return provider.get("base_url") or None


def _probe(url, model):
    """The HTTP status of one tiny request to the model; None when none was answered."""
    body = json.dumps({"model": model, "input": "ping", "max_output_tokens": 1})
    request = urllib.request.Request(
        f"{url.rstrip('/')}/responses",
        data=body.encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=120) as response:
            return response.status
    except urllib.error.HTTPError as error:
        return error.code
    except (urllib.error.URLError, OSError, TimeoutError):
        return None


async def _sleep(seconds):
    await asyncio.sleep(seconds)


_probe_locks = {}  # per event loop: one probe serves every job waiting on it


def _probe_lock():
    loop = asyncio.get_running_loop()
    if loop not in _probe_locks:
        _probe_locks[loop] = asyncio.Lock()
    return _probe_locks[loop]


async def wait_for_model(cfg):
    """Hold a job while the model gateway is down. It goes away for tens of minutes at
    a time, and that has to cost waiting, not samples. One probe serves every waiting
    job."""
    global _down_until
    url = model_url(cfg)
    if not url:
        return
    while True:
        async with _probe_lock():
            pause = _down_until - time.monotonic()
            if pause > 0:
                await _sleep(pause)
            status = await asyncio.to_thread(_probe, url, cfg.get("model", ""))
            if status is not None and status < 500 and status != 429:
                return
            _down_until = time.monotonic() + PROBE_EVERY
            print(
                f"{stamp()} the model gateway answers {status}; waiting {PROBE_EVERY}s",
                flush=True,
            )


async def _attempt(job, task_dir, cfg, out, timeout, config_path=None):
    if job["single"]:
        return await bench_single.attempt(
            task_dir, cfg, out / job["kind"], timeout, job.get("rounds", 1)
        )
    if job.get("pulsing"):
        # one process per team: its Pulsing runtime holds the mailboxes by name
        decomposed = job.get("split") or job.get("plan")
        return await bench_pulsing.attempt(
            task_dir,
            cfg,
            out / job["kind"],
            timeout,
            config_path=config_path,
            writers=4 if decomposed else None,
            reviewers=job.get("reviewers"),
            plan=bool(job.get("plan")),
        )
    return await bench_team.attempt(
        task_dir,
        cfg,
        out / job["kind"],
        0,
        timeout,
        merger=job["merger"],
        isolate=job["isolate"],
        scope=job["scope"],
        union=job["union"],
        planner=job["planner"],
    )


MAX_TRIES = 12  # attempts of one sample before it is given up on


async def run_job(job, task_dir, cfg, out, timeout, gate, config_path=None):
    """One sample: an attempt the model answered. An attempt with a session the model
    never answered stays on disk; it is repeated until one is whole, or `MAX_TRIES`
    times. A session stopped at its time limit got its answer: that is a sample."""
    async with gate:
        for tries in itertools.count():
            await wait_for_model(cfg)
            result = await _attempt(job, task_dir, cfg, out, timeout, config_path)
            if not result.get("unfinished") or tries + 1 >= MAX_TRIES:
                result["retries"] = tries
                return result
            pause = BACKOFF[min(tries, len(BACKOFF) - 1)]
            print(
                f"{stamp()} {job['kind']}: a session never got an answer from the "
                f"model; the attempt is repeated ({tries + 1}) in {pause}s",
                flush=True,
            )
            await asyncio.sleep(pause)


def stamp():
    """The time of day, to start a line of the log with: a run goes on for hours."""
    return time.strftime("%H:%M:%S")


def sessions_of(result):
    """How long every session of an attempt ran, in seconds: the rounds of a single
    agent, the sessions of the Pulsing team, or the planner, the writers and the
    merger of the decomposing team."""
    if result.get("sessions"):
        return [record.get("seconds") or 0.0 for record in result["sessions"]]
    if result.get("rounds"):
        return [record.get("seconds") or 0.0 for record in result["rounds"]]
    if result.get("workers") is None:
        return [result.get("session_seconds") or 0.0]
    records = list(result["workers"]) + [
        record for record in (result.get("merger"), result.get("planner")) if record
    ]
    return [record.get("seconds") or 0.0 for record in records]


def stopped_sessions(result):
    """How many sessions of an attempt were stopped at their time limit."""
    if result.get("pulsing"):
        return 0  # the director stops its sessions itself; a stop is not recorded there
    if result.get("rounds"):
        return sum(bool(record.get("timed_out")) for record in result["rounds"])
    if result.get("workers") is None:
        return int(bool(result.get("timed_out")))
    return sum(
        bool((record or {}).get("timed_out"))
        for record in [*result["workers"], result.get("merger"), result.get("planner")]
    )


def passed(result):
    """The acceptance is the verdict: exit code 0 and nothing failed or errored."""
    acceptance = result.get("acceptance") or {}
    return bool(
        result.get("acceptance")
        and acceptance.get("exit_code") == 0
        and not acceptance.get("failed")
        and not acceptance.get("errors")
    )


def why(result):
    """What kept an attempt from passing, in a word."""
    if passed(result):
        return ""
    verdict = result.get("verdict")
    if verdict:
        # the write-review team records the coordinator's verdict in a word
        return {
            "no_reviews": "no reviews",
            "needs_fix_unresolved": "needs fix",
            "unclear": "unclear reviews",
            "budget_exhausted": "budget",
            "plan_missing": "no plan",
            "acceptance_missing": "no acceptance",
            "acceptance_failed": "tests",
            "check_failed": "visible checks",
        }.get(verdict, verdict)
    if result.get("planned") and (result.get("planner") or {}).get("error"):
        return "no plan"
    if result.get("unresolved"):
        return "conflict"
    if not result.get("patch"):
        return "nothing written"
    if (result.get("acceptance") or {}).get("timed_out"):
        return "tests timed out"
    return "tests"


def wilson(passes, total, z=1.96):
    """The Wilson score interval of a proportion: honest with small samples."""
    if not total:
        return (0.0, 0.0)
    share = passes / total
    adjust = 1 + z * z / total
    half = z * math.sqrt(share * (1 - share) / total + z * z / (4 * total * total))
    middle = (share + z * z / (2 * total)) / adjust
    width = half / adjust
    return (
        round(max(0.0, middle - width), 3),
        round(min(1.0, middle + width), 3),
    )


def best_of(results, k):
    """The pass rate of "k independent samples, any one passes", over every k-subset."""
    samples = [passed(result) for result in results]
    if len(samples) < k:
        return None
    subsets = list(itertools.combinations(samples, k))
    return round(sum(any(subset) for subset in subsets) / len(subsets), 3)


def cost(results):
    """Agent-seconds, wall-clock seconds, tokens and tool calls per attempt, as means
    over the attempts."""

    def seconds(result):
        return result.get("agent_seconds", result.get("session_seconds")) or 0.0

    def wall(result):
        return result.get("wall_seconds", result.get("session_seconds")) or 0.0

    def per_attempt(key, field="tokens"):
        return sum((result.get(field) or {}).get(key, 0) for result in results) / max(
            len(results), 1
        )

    tools = sum(
        per_attempt(kind, "items")
        for kind in ("command_execution", "file_change", "mcp_tool_call")
    )
    return {
        "agent_seconds": round(statistics.mean(map(seconds, results)), 1)
        if results
        else 0.0,
        "wall_seconds": round(statistics.mean(map(wall, results)), 1)
        if results
        else 0.0,
        "input_tokens": round(per_attempt("input_tokens")),
        "cached_input_tokens": round(per_attempt("cached_input_tokens")),
        "output_tokens": round(per_attempt("output_tokens")),
        "tool_calls": round(tools, 1),
        # sessions the model answered whose tokens could not be read, per attempt
        "untallied": round(
            statistics.mean(result.get("untallied", 0) for result in results), 1
        )
        if results
        else 0.0,
        # sessions stopped at their time limit, per attempt
        "stopped": round(statistics.mean(map(stopped_sessions, results)), 1)
        if results
        else 0.0,
    }


def summarize(results, single=False):
    passes = sum(map(passed, results))
    reasons = {}
    for result in results:
        if not passed(result):
            reasons[why(result)] = reasons.get(why(result), 0) + 1
    row = {
        "n": len(results),
        "passes": passes,
        "pass_rate": round(passes / len(results), 3) if results else 0.0,
        "pass_ci": list(wilson(passes, len(results))),
        "passed": [passed(result) for result in results],
        "failed_because": reasons,
        **cost(results),
    }
    if single:
        row["best_of_2"] = best_of(results, 2)
        row["best_of_4"] = best_of(results, 4)
    return row


def load(out):
    """The results of an earlier run: one directory per kind, one per attempt below.
    The attempts with a session the model never answered are only counted."""
    table = {}
    root = pathlib.Path(out)
    for kind_dir in sorted(root.iterdir()) if root.is_dir() else []:
        results, unfinished = [], 0
        for path in sorted(kind_dir.glob("*/result.json")):
            result = json.loads(path.read_text(encoding="utf-8"))
            if result.get("unfinished"):
                unfinished += 1
            else:
                results.append(result)
        if results or unfinished:
            row = summarize(results, single=kind_dir.name.startswith("single"))
            row["unfinished"] = unfinished
            table[kind_dir.name] = row
    return table


def show(table):
    head = (
        f"{'kind':32s} {'pass':>7s} {'95% ci':>13s} {'agent-s':>8s} {'wall':>7s} "
        f"{'in-tok':>9s} {'cached':>9s} {'out-tok':>8s} {'tools':>6s} {'best2':>6s} "
        f"{'best4':>6s} {'lost':>4s} {'untallied':>9s}"
    )
    print(head)
    print("-" * len(head))
    for kind, row in table.items():
        ci = row["pass_ci"]
        print(
            f"{kind:32s} {row['passes']:>3d}/{row['n']:<3d} [{ci[0]:.2f},{ci[1]:.2f}] "
            f"{row['agent_seconds']:>8.1f} {row['wall_seconds']:>7.1f} "
            f"{row['input_tokens']:>9.0f} {row['cached_input_tokens']:>9.0f} "
            f"{row['output_tokens']:>8.0f} {row['tool_calls']:>6.1f} "
            f"{str(row.get('best_of_2', '-')):>6s} {str(row.get('best_of_4', '-')):>6s} "
            f"{row.get('unfinished', 0):>4d} {row.get('untallied', 0):>9.1f}"
        )
    reasons = {
        kind: row["failed_because"]
        for kind, row in table.items()
        if row.get("failed_because")
    }
    if reasons:
        print(
            "what kept the attempts from passing: "
            + "; ".join(f"{kind} {counts}" for kind, counts in reasons.items())
        )
    stopped = {
        kind: row["stopped"] for kind, row in table.items() if row.get("stopped")
    }
    if stopped:
        print(f"sessions stopped at their time limit, per attempt: {stopped}")


async def main_async(args):
    cfg = config.load(args.config)
    out = pathlib.Path(args.out)
    jobs = []
    for job in filter(None, args.jobs.split(",")):
        parsed = parse_job(job)
        jobs.extend(dict(parsed) for _ in range(parsed["repeats"]))
    gate = asyncio.Semaphore(args.concurrency)
    done = 0

    async def one(job):
        nonlocal done
        try:
            result = await run_job(
                job, args.task, cfg, out, args.timeout, gate, args.config
            )
            mark = "PASS" if passed(result) else "FAIL"
            print(
                f"{stamp()} [{done + 1}/{len(jobs)}] {job['kind']:32s} {mark} {why(result):16s}"
                f"agent-s={result.get('agent_seconds', result.get('session_seconds'))} "
                f"wall={result.get('wall_seconds', result.get('session_seconds'))} "
                f"stopped={stopped_sessions(result)} retries={result.get('retries', 0)}",
                flush=True,
            )
        except Exception as error:  # one failed attempt must not end the matrix
            print(
                f"{stamp()} [{done + 1}/{len(jobs)}] {job['kind']} ERROR {error!r}",
                flush=True,
            )
        done += 1

    await asyncio.gather(*(one(job) for job in jobs))
    table = load(out)
    (out / "summary.json").write_text(json.dumps(table, indent=1), encoding="utf-8")
    show(table)


def main():
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--task", required=True)
    parser.add_argument("--config", required=True)
    parser.add_argument("--out", required=True)
    parser.add_argument("--jobs", default="")
    parser.add_argument("--concurrency", type=int, default=4)
    parser.add_argument("--timeout", type=float, default=900)
    args = parser.parse_args()
    if args.jobs:
        asyncio.run(main_async(args))
    else:
        show(load(args.out))


if __name__ == "__main__":
    main()
