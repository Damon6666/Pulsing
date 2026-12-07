"""Compare the kinds of one matrix, and the matrices of one sweep.

    python bench_report.py --root <runs> matrix_synth16 matrix_synth32 matrix_synth64
    python bench_report.py --root <runs> --sweep matrix_synth16 matrix_synth32 matrix_synth64
    python bench_report.py --root <runs> --json matrix_synth16 > rows.json

For every matrix: the kinds with their verdict and their cost, and next to every team
what independent sampling reaches for the same cost. That comes from the single agent's
own samples: with `p` the pass rate of one sample and `c` what one sample costs, a
budget of `b` buys `floor(b / c)` whole samples, and "any one of k samples passes" has
probability `1 - (1 - p) ** k`. It is given for two costs: the tokens that were neither
cached nor free (input that had to be read, plus output), and the agent-seconds.

`C-B [95%]` is the team's pass rate minus that number, with the interval that covers
95% of bootstrap resamples of both lists of attempts; `P(C>B)` is the share of the
resamples in which the team is ahead. Few attempts make both wide: that is what the
data says. `Fisher p` is the two-sided test of the team's passes against the single
agent's: how much the two verdicts could be the same coin, cost aside.

For the single agent, the pass rate under tighter and tighter time limits: a sample
that needed longer than the limit counts as a failure, since it would have been
stopped there. That is the curve a per-agent budget moves along.
"""

from __future__ import annotations

import argparse
import json
import math
import pathlib
import random
import re
import statistics

import bench_matrix

LIMITS = (60, 120, 180, 240, 300, 420, 600, 900, 1200, 1800)
COSTS = (("tokens", "billed"), ("agent-s", "agent_seconds"))


def billed(row):
    """The tokens of an attempt that were neither cached nor free: input that had to
    be read, and output."""
    return row["input_tokens"] - row["cached_input_tokens"] + row["output_tokens"]


def fisher(passes_a, total_a, passes_b, total_b):
    """The two-sided p-value of Fisher's exact test on two pass counts."""
    hits, total = passes_a + passes_b, total_a + total_b

    def pmf(count):
        return (
            math.comb(total_a, count)
            * math.comb(total_b, hits - count)
            / math.comb(total, hits)
        )

    seen = pmf(passes_a)
    return min(
        1.0,
        sum(
            pmf(count)
            for count in range(max(0, hits - total_b), min(hits, total_a) + 1)
            if pmf(count) <= seen * (1 + 1e-9)
        ),
    )


def attempts_of(kind_dir):
    """The finished attempts of one kind, each with its verdict and what it cost."""
    out = []
    for path in sorted(pathlib.Path(kind_dir).glob("*/result.json")):
        result = json.loads(path.read_text(encoding="utf-8"))
        if result.get("unfinished"):
            continue
        row = bench_matrix.summarize([result])
        out.append(
            {
                "task": result.get("task", ""),
                "passed": bench_matrix.passed(result),
                "billed": billed(row),
                "agent_seconds": row["agent_seconds"],
                "wall_seconds": row["wall_seconds"],
                "untallied": row["untallied"],
                # how long the one session ran; a team has no such number
                "seconds": result.get("session_seconds") or 0.0,
            }
        )
    return out


def mean(samples, key):
    return statistics.fmean(sample[key] for sample in samples) if samples else 0.0


def verdict_of(attempts):
    """The pass rate of a list of attempts with its interval, and what one costs."""
    passes = sum(sample["passed"] for sample in attempts)
    return {
        "n": len(attempts),
        "passes": passes,
        "pass_rate": round(passes / len(attempts), 3) if attempts else 0.0,
        "pass_ci": list(bench_matrix.wilson(passes, len(attempts))),
        "agent_seconds": round(mean(attempts, "agent_seconds"), 1),
        "wall_seconds": round(mean(attempts, "wall_seconds"), 1),
        "billed": round(mean(attempts, "billed")),
        "untallied": round(mean(attempts, "untallied"), 1),
    }


def sampling(samples, budget, cost):
    """What independent sampling reaches with `budget` of `cost`: the whole samples it
    buys, and the pass rate of "any one of them passes"."""
    unit = mean(samples, cost)
    if not samples or unit <= 0 or budget <= 0:
        return 0, 0.0
    count = int(budget // unit)
    return count, round(1 - (1 - mean(samples, "passed")) ** count, 3)


def ahead(team, single, cost, draws, seed=0):
    """Over `draws` resamples of both lists of attempts: the team's pass rate minus
    what independent sampling reaches for the same `cost`, as the interval that covers
    95% of the resamples and the share of them in which the team is ahead. None when
    there is nothing to compare."""
    if not team or not single:
        return None
    rng = random.Random(seed)
    diffs = []
    for _ in range(draws):
        alone = rng.choices(single, k=len(single))
        unit = mean(alone, cost)
        if unit <= 0:
            return None
        p = mean(alone, "passed")
        picked = rng.choices(team, k=len(team))
        count = int(mean(picked, cost) // unit)
        diffs.append(mean(picked, "passed") - (1 - (1 - p) ** count))
    diffs.sort()
    return {
        "low": round(diffs[int(0.025 * len(diffs))], 3),
        "high": round(diffs[int(0.975 * len(diffs))], 3),
        "ahead": round(sum(diff > 0 for diff in diffs) / len(diffs), 3),
    }


def under_time_limits(samples, limits=LIMITS):
    """The single agent's pass rate under each time limit: a sample that needed longer
    than the limit counts as a failure, since it would have been stopped there. The
    limits end with the first one no sample ran past."""
    if not samples:
        return {}
    longest = max(sample["seconds"] for sample in samples)
    kept = [limit for limit in limits if limit < longest]
    return {
        limit: round(
            sum(s["passed"] and s["seconds"] <= limit for s in samples) / len(samples),
            2,
        )
        for limit in kept + [next((x for x in limits if x >= longest), limits[-1])]
    }


def compare(team, single, draws):
    """For one team kind against the single agent: both costs, with k, B, the interval
    of C-B, P(C>B), and the Fisher test."""
    out = {"fisher_p": round(fisher_team(team, single), 3)}
    for label, cost in COSTS:
        count, reach = sampling(single, mean(team, cost), cost)
        out[label] = {
            "k": count,
            "B": reach,
            "C": round(mean(team, "passed"), 3),
            "diff": ahead(team, single, cost, draws),
        }
    return out


def fisher_team(team, single):
    return fisher(
        sum(s["passed"] for s in team),
        len(team),
        sum(s["passed"] for s in single),
        len(single),
    )


def kinds_of(root, name):
    """The finished attempts of a matrix, by kind."""
    folder = pathlib.Path(root) / name
    kinds = {}
    if folder.is_dir():
        for kind_dir in sorted(folder.iterdir()):
            if kind_dir.is_dir():
                attempts = attempts_of(kind_dir)
                if attempts:
                    kinds[kind_dir.name] = attempts
    return kinds


def matrix_rows(root, name, draws=2000):
    """One record per kind of a matrix: its verdict, its cost, and for a team what
    independent sampling reaches for the same cost. What `--json` prints."""
    kinds = kinds_of(root, name)
    single = next((v for k, v in kinds.items() if k.startswith("single")), [])
    rows = []
    for kind, attempts in kinds.items():
        row = {
            "matrix": name,
            "size": (re.findall(r"\d+", name) or [""])[-1],
            "kind": kind,
            "task": attempts[0]["task"],
            **verdict_of(attempts),
        }
        if not kind.startswith("single") and single:
            row["against_sampling"] = compare(attempts, single, draws)
        rows.append(row)
    return rows, single


def report(root, names, draws=2000):
    root = pathlib.Path(root)
    for name in names:
        rows, single = matrix_rows(root, name, draws)
        if not rows:
            print(f"=== {name}: no finished attempt")
            continue
        print(f"=== {name}  ({rows[0]['task']})")
        head = (
            f"{'kind':28s} {'pass':>8s} {'95% ci':>13s} {'agent-s':>8s} {'wall':>7s} "
            f"{'billed':>9s} {'per pass':>9s} {'untallied':>9s}"
        )
        print(head)
        print("-" * len(head))
        for row in rows:
            ci = row["pass_ci"]
            per_pass = (
                round(row["billed"] * row["n"] / row["passes"])
                if row["passes"]
                else None
            )
            print(
                f"{row['kind']:28s} {row['passes']:>3d}/{row['n']:<4d} [{ci[0]:.2f},{ci[1]:.2f}] "
                f"{row['agent_seconds']:>8.1f} {row['wall_seconds']:>7.1f} {row['billed']:>9.0f} "
                f"{str(per_pass):>9s} {row['untallied']:>9.1f}"
            )
        teams = [row for row in rows if "against_sampling" in row]
        if teams:
            print("-- against independent sampling that costs the same")
            head = (
                f"{'kind':28s} {'same cost as':>12s} {'k':>3s} {'B':>6s} {'C':>6s} "
                f"{'C-B [95%]':>22s} {'P(C>B)':>7s} {'Fisher p':>8s}"
            )
            print(head)
            print("-" * len(head))
            for row in teams:
                against = row["against_sampling"]
                for label, _ in COSTS:
                    part = against[label]
                    diff = part["diff"] or {"low": 0.0, "high": 0.0, "ahead": 0.0}
                    span = f"{part['C'] - part['B']:+.2f} [{diff['low']:+.2f},{diff['high']:+.2f}]"
                    print(
                        f"{row['kind']:28s} {label:>12s} {part['k']:>3d} {part['B']:>6.2f} "
                        f"{part['C']:>6.2f} {span:>22s} {diff['ahead']:>7.2f} "
                        f"{against['fisher_p']:>8.2f}"
                    )
        if single:
            times = sorted(sample["seconds"] for sample in single)
            print(
                "single under a time limit (a sample that needed longer fails): "
                f"{under_time_limits(single)}"
            )
            print(
                f"single session seconds: min {times[0]:.0f}, median "
                f"{times[len(times) // 2]:.0f}, max {times[-1]:.0f}"
            )
        print()


def sweep(root, names, kinds, draws=2000):
    """One line per size and kind: the rows a phase diagram is drawn from."""
    print(
        f"{'size':>5s} {'kind':28s} {'pass':>8s} {'95% ci':>13s} {'agent-s':>8s} "
        f"{'wall':>7s} {'billed':>9s} {'B@tok (k)':>10s} {'C-B':>6s} {'P':>5s} "
        f"{'B@sec (k)':>10s} {'C-B':>6s} {'P':>5s}"
    )
    for name in names:
        rows, _ = matrix_rows(root, name, draws)
        for row in rows:
            if row["kind"].startswith("single") or row["kind"] not in kinds:
                continue
            ci = row["pass_ci"]
            cells = []
            for label, _ in COSTS:
                part = row["against_sampling"][label]
                diff = part["diff"] or {"low": 0.0, "high": 0.0, "ahead": 0.0}
                cells += [
                    f"{part['B']:>4.2f} ({part['k']:>2d})",
                    f"{part['C'] - part['B']:+.2f}",
                    f"{diff['ahead']:>5.2f}",
                ]
            print(
                f"{row['size']:>5s} {row['kind']:28s} {row['passes']:>3d}/{row['n']:<4d} "
                f"[{ci[0]:.2f},{ci[1]:.2f}] {row['agent_seconds']:>8.1f} "
                f"{row['wall_seconds']:>7.1f} {row['billed']:>9.0f} " + " ".join(cells)
            )


def main():
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--root", default=".")
    parser.add_argument("matrices", nargs="*")
    parser.add_argument(
        "--sweep",
        action="store_true",
        help="one line per size and kind instead of a block per matrix",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help="the rows of the matrices as JSON, for plots",
    )
    parser.add_argument("--kinds", default="team-iso-scope,team-iso,team")
    parser.add_argument("--draws", type=int, default=2000, help="bootstrap resamples")
    args = parser.parse_args()
    if args.json:
        rows = [
            row
            for name in args.matrices
            for row in matrix_rows(args.root, name, args.draws)[0]
        ]
        print(json.dumps(rows, indent=1))
    elif args.sweep:
        sweep(args.root, args.matrices, set(args.kinds.split(",")), args.draws)
    else:
        report(args.root, args.matrices, args.draws)


if __name__ == "__main__":
    main()
