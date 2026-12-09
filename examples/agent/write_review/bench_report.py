"""Compare the kinds of one matrix, and the matrices of one sweep.

    python bench_report.py --root <runs> matrix_synth16 matrix_synth32 matrix_synth64
    python bench_report.py --root <runs> --sweep matrix_synth16 matrix_synth32 matrix_synth64
    python bench_report.py --root <runs> --json matrix_synth16 > rows.json
    python bench_report.py --root <runs> --singles matrix_synth32p=matrix_synth32 matrix_synth32p

A matrix of teams only (a split written by a planner; a team on a real issue) has no
single-agent samples of its own: `--singles MATRIX=OTHER` names the matrix of the same
task whose samples stand in, and the report says so.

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

Then the same under tighter and tighter time limits per agent. Every session is taken
to be stopped at the limit, and an attempt that needed longer than that fails, since
it would have been cut off there: for the single agent that gives its pass rate under
a budget, and for a team what it still passes. With what each costs under the limit,
independent sampling is put next to it again. That is the curve a per-agent budget
moves along, and where a team has the better of it.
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
# A session stopped at its limit is stopped a moment after it: the wait polls once a
# second. That moment is not work that a limit of the matrix's own timeout would forbid.
LIMIT_SLACK = 2.0
COSTS = (
    ("tokens", "billed"),
    ("agent-s", "agent_seconds"),
    # what the same wall clock buys from independent samples, run in parallel: the
    # budget is compute here, the constraint is the clock (the comparison a fixed-time
    # budget asks for)
    ("wall", "wall_seconds"),
)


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
                "why": bench_matrix.why(result),
                "billed": billed(row),
                "agent_seconds": row["agent_seconds"],
                "wall_seconds": row["wall_seconds"],
                "untallied": row["untallied"],
                "stopped": bench_matrix.stopped_sessions(result),
                "sessions": bench_matrix.sessions_of(result),
            }
        )
    return out


def mean(samples, key):
    return statistics.fmean(sample[key] for sample in samples) if samples else 0.0


def counted(samples, key):
    """How many attempts fall in each value of `key` ("why" says why one failed)."""
    counts = {}
    for sample in samples:
        if sample[key]:
            counts[sample[key]] = counts.get(sample[key], 0) + 1
    return counts


def verdict_of(attempts):
    """The pass rate of a list of attempts with its interval, what one costs, and
    what kept the others from passing."""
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
        "stopped": round(mean(attempts, "stopped"), 1),
        "failed_because": counted(attempts, "why"),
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


def fisher_team(team, single):
    return fisher(
        sum(s["passed"] for s in team),
        len(team),
        sum(s["passed"] for s in single),
        len(single),
    )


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


def latency(samples, checkpoints):
    """The share of a kind's attempts that had finished and passed by each checkpoint:
    whether a pass exists within that much wall clock. For a single agent it is also
    its pass rate under a per-agent time limit; for a team it is what the team has
    achieved by then."""
    if not samples:
        return {}
    return {
        point: round(
            sum(s["passed"] and s["wall_seconds"] <= point for s in samples)
            / len(samples),
            2,
        )
        for point in checkpoints
    }


def checkpoints(samples, points=(300, 600, 900, 1200, 1800, 3600)):
    """The wall-clock points worth a column: up to the longest attempt of them all."""
    if not samples:
        return []
    longest = max(s["wall_seconds"] for s in samples)
    kept = [point for point in points if point < longest]
    return kept + [next((p for p in points if p >= longest), points[-1])]


def under_limit(samples, limit):
    """Under a time limit for every agent: the pass rate and the agent-seconds per
    attempt. Every session is taken to be stopped at the limit, and an attempt that
    needed longer than that fails, since it would have been cut off there."""
    if not samples:
        return 0.0, 0.0
    passed = sum(
        sample["passed"] and max(sample["sessions"]) <= limit + LIMIT_SLACK
        for sample in samples
    )
    spent = statistics.fmean(
        sum(min(seconds, limit) for seconds in sample["sessions"]) for sample in samples
    )
    return round(passed / len(samples), 3), round(spent, 1)


def under_limits(single, teams, limits=LIMITS):
    """For every time limit per agent, up to the longest session: the single agent's
    pass rate and cost, and for each team kind its pass rate, and the samples that
    cost the same and what they reach."""
    every = single + [sample for team in teams.values() for sample in team]
    if not every:
        return {}
    longest = max(max(sample["sessions"]) for sample in every)
    kept = [limit for limit in limits if limit < longest]
    table = {}
    for limit in kept + [next((x for x in limits if x >= longest), limits[-1])]:
        reach, unit = under_limit(single, limit)
        row = {"single": {"pass": reach, "agent_seconds": unit}}
        for kind, team in teams.items():
            passed, spent = under_limit(team, limit)
            count = int(spent // unit) if unit > 0 else 0
            row[kind] = {
                "pass": passed,
                "agent_seconds": spent,
                "k": count,
                "B": round(1 - (1 - reach) ** count, 3),
            }
        table[limit] = row
    return table


def show_limits(table, kinds):
    """The limits table, one line per limit and kind. For the single agent the line is
    its own pass rate under the limit; `k` is then 1 and B the same rate."""
    print(
        "-- under a time limit per agent (every session is stopped there; "
        "an attempt that needed longer fails)"
    )
    head = (
        f"{'limit':>6s} {'kind':32s} {'pass':>5s} {'agent-s':>8s} {'k':>2s} {'B':>5s} "
        f"{'C-B':>6s}"
    )
    print(head)
    print("-" * len(head))
    for limit, row in table.items():
        for kind in ["single"] + list(kinds):
            part = row[kind]
            reach = part["pass"] if kind == "single" else part["B"]
            print(
                f"{limit:>6d} {kind:32s} {part['pass']:>5.2f} {part['agent_seconds']:>8.1f} "
                f"{part.get('k', 1):>2d} {reach:>5.2f} {part['pass'] - reach:>+6.2f}"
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


def matrix_rows(root, name, draws=2000, singles=None):
    """One record per kind of a matrix: its verdict, its cost, and for a team what
    independent sampling reaches for the same cost, and under every time limit. What
    `--json` prints. `singles` names, for a matrix without single-agent samples, the
    matrix of the same task whose samples stand in."""
    kinds = kinds_of(root, name)
    # the one-shot single agent is the baseline every other kind is put next to; a
    # single agent with repair rounds is a method of its own, and is compared too
    single = kinds.get("single") or next(
        (v for k, v in kinds.items() if k.startswith("single") and "repair" not in k),
        [],
    )
    teams = {k: v for k, v in kinds.items() if v is not single}
    taken = ""
    if not single and singles:
        other = kinds_of(root, singles)
        single = next((v for k, v in other.items() if k.startswith("single")), [])
        taken = singles if single else ""
        teams = {k: v for k, v in kinds.items() if v is not single}
    limits = under_limits(single, teams) if single else {}
    rows = []
    for kind, attempts in kinds.items():
        row = {
            "matrix": name,
            "size": (re.findall(r"\d+", name) or [""])[-1],
            "kind": kind,
            "task": attempts[0]["task"],
            **verdict_of(attempts),
        }
        if kind in teams and single:
            row["against_sampling"] = compare(attempts, single, draws)
            row["under_limits"] = {limit: row_[kind] for limit, row_ in limits.items()}
            if taken:
                row["singles_from"] = taken
        rows.append(row)
    return rows, (single, teams, limits, taken)


def report(root, names, draws=2000, singles=None):
    root = pathlib.Path(root)
    for name in names:
        rows, (single, teams, limits, taken) = matrix_rows(
            root, name, draws, (singles or {}).get(name)
        )
        if not rows:
            print(f"=== {name}: no finished attempt")
            continue
        print(f"=== {name}  ({rows[0]['task']})")
        if taken:
            print(f"-- the single agent's samples are those of {taken}, the same task")
        head = (
            f"{'kind':32s} {'pass':>8s} {'95% ci':>13s} {'agent-s':>8s} {'wall':>7s} "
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
                f"{row['kind']:32s} {row['passes']:>3d}/{row['n']:<4d} [{ci[0]:.2f},{ci[1]:.2f}] "
                f"{row['agent_seconds']:>8.1f} {row['wall_seconds']:>7.1f} {row['billed']:>9.0f} "
                f"{str(per_pass):>9s} {row['untallied']:>9.1f}"
            )
        reasons = {
            row["kind"]: row["failed_because"] for row in rows if row["failed_because"]
        }
        if reasons:
            print(
                "what kept the attempts from passing: "
                + "; ".join(f"{kind} {counts}" for kind, counts in reasons.items())
            )
        stopped = {row["kind"]: row["stopped"] for row in rows if row["stopped"]}
        if stopped:
            print(f"sessions stopped at their time limit, per attempt: {stopped}")
        if teams and single:
            print("-- against independent sampling that costs the same")
            head = (
                f"{'kind':32s} {'same cost as':>12s} {'k':>3s} {'B':>6s} {'C':>6s} "
                f"{'C-B [95%]':>22s} {'P(C>B)':>7s} {'Fisher p':>8s}"
            )
            print(head)
            print("-" * len(head))
            for row in rows:
                against = row.get("against_sampling")
                if not against:
                    continue
                for label, _ in COSTS:
                    part = against[label]
                    diff = part["diff"] or {"low": 0.0, "high": 0.0, "ahead": 0.0}
                    span = f"{part['C'] - part['B']:+.2f} [{diff['low']:+.2f},{diff['high']:+.2f}]"
                    print(
                        f"{row['kind']:32s} {label:>12s} {part['k']:>3d} {part['B']:>6.2f} "
                        f"{part['C']:>6.2f} {span:>22s} {diff['ahead']:>7.2f} "
                        f"{against['fisher_p']:>8.2f}"
                    )
            show_limits(limits, list(teams))
        if single:
            times = sorted(max(sample["sessions"]) for sample in single)
            print(
                f"single session seconds: min {times[0]:.0f}, median "
                f"{times[len(times) // 2]:.0f}, max {times[-1]:.0f}"
            )
        every = single + [sample for team in teams.values() for sample in team]
        if every:
            points = checkpoints(every)
            print(
                "-- passes by wall clock (share of the attempts that finished and passed)"
            )
            head = f"{'kind':32s}" + "".join(f"{str(p) + 's':>8s}" for p in points)
            print(head)
            print("-" * len(head))
            for kind, samples in [("single", single), *teams.items()]:
                if not samples:
                    continue
                curve = latency(samples, points)
                print(f"{kind:32s}" + "".join(f"{curve[p]:>8.2f}" for p in points))
        print()


def sweep(root, names, kinds, draws=2000, singles=None):
    """One line per size and kind: the rows a phase diagram is drawn from."""
    print(
        f"{'size':>5s} {'kind':32s} {'pass':>8s} {'95% ci':>13s} {'agent-s':>8s} "
        f"{'wall':>7s} {'billed':>9s} {'B@tok (k)':>10s} {'C-B':>6s} {'P':>5s} "
        f"{'B@sec (k)':>10s} {'C-B':>6s} {'P':>5s}"
    )
    for name in names:
        rows, _ = matrix_rows(root, name, draws, singles.get(name))
        for row in rows:
            if row["kind"].startswith("single") or row["kind"] not in kinds:
                continue
            if "against_sampling" not in row:
                continue
            ci = row["pass_ci"]
            cells = []
            for label, _ in COSTS[
                :2
            ]:  # tokens and agent-seconds; the report has all three
                part = row["against_sampling"][label]
                diff = part["diff"] or {"low": 0.0, "high": 0.0, "ahead": 0.0}
                cells += [
                    f"{part['B']:>4.2f} ({part['k']:>2d})",
                    f"{part['C'] - part['B']:+.2f}",
                    f"{diff['ahead']:>5.2f}",
                ]
            print(
                f"{row['size']:>5s} {row['kind']:32s} {row['passes']:>3d}/{row['n']:<4d} "
                f"[{ci[0]:.2f},{ci[1]:.2f}] {row['agent_seconds']:>8.1f} "
                f"{row['wall_seconds']:>7.1f} {row['billed']:>9.0f} " + " ".join(cells)
            )


def cmh(strata):
    """Cochran-Mantel-Haenszel test (1 df) over per-task 2x2 tables.

    Each stratum is (team_passes, team_n, single_passes, single_n). It tests whether
    the team's odds of a pass exceed the single agent's when the task is controlled
    for, which is the honest pooled test when tasks differ in difficulty."""
    numerator = denominator = 0.0
    for team_passes, team_n, single_passes, single_n in strata:
        total = team_n + single_n
        if total < 2:
            continue
        passes = team_passes + single_passes
        expected = team_n * passes / total
        variance = (
            team_n
            * single_n
            * passes
            * (total - passes)
            / (total * total * (total - 1))
        )
        numerator += team_passes - expected
        denominator += variance
    if denominator <= 0:
        return 1.0
    chi_square = numerator * numerator / denominator
    return math.erfc(math.sqrt(chi_square / 2))


def pooled_rows(root, pairs, kind):
    """Per task, the finished team attempts and its single-agent attempts.

    `pairs` is [(team matrix, singles matrix)], and each list is the pass flags of the
    finished attempts under `<matrix>/<kind>` and `<singles>/single`."""
    out = []
    for team, single in pairs:
        passes = {}
        for label, path in (
            ("team", pathlib.Path(root) / team / kind),
            ("single", pathlib.Path(root) / single / "single"),
        ):
            flags = []
            for result_path in sorted(path.glob("*/result.json")):
                result = json.loads(result_path.read_text(encoding="utf-8"))
                if not result.get("unfinished"):
                    flags.append(bench_matrix.passed(result))
            passes[label] = flags
        out.append((team, passes["single"], passes["team"]))
    return out


def print_pooled(rows, kind):
    """One pooled table over every task, plus the stratified CMH test."""
    team_passes = sum(sum(team) for _, _, team in rows)
    team_total = sum(len(team) for _, _, team in rows)
    single_passes = sum(sum(single) for _, single, _ in rows)
    single_total = sum(len(single) for _, single, _ in rows)
    if team_total == 0 or single_total == 0:
        print(f"pooled {kind}: no finished attempts to pool")
        return
    p_fisher = fisher(team_passes, team_total, single_passes, single_total)
    strata = [
        (sum(team), len(team), sum(single), len(single)) for _, single, team in rows
    ]
    print()
    print(f"-- pooled over {len(rows)} tasks ({kind})")
    print(
        f"team {team_passes}/{team_total}"
        f"   single {single_passes}/{single_total}"
        f"   Fisher p={p_fisher:.3f}   CMH p={cmh(strata):.3f}"
    )
    for name, single, team in rows:
        print(
            f"   {name}: team {sum(team)}/{len(team)}  single {sum(single)}/{len(single)}"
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
    parser.add_argument(
        "--singles",
        action="append",
        default=[],
        metavar="MATRIX=OTHER",
        help="for a matrix without single-agent samples, the matrix of the same task "
        "whose samples stand in; repeat it for each such matrix",
    )
    parser.add_argument("--kinds", default="team-iso-scope,team-iso,team")
    parser.add_argument(
        "--pooled",
        metavar="KIND",
        default="",
        help="pool every named matrix's KIND attempts against its single-agent samples",
    )
    parser.add_argument("--draws", type=int, default=2000, help="bootstrap resamples")
    args = parser.parse_args()
    singles = dict(item.split("=", 1) for item in args.singles)
    if args.pooled:
        pairs = [(name, singles.get(name, name)) for name in args.matrices]
        print_pooled(pooled_rows(args.root, pairs, args.pooled), args.pooled)
        return
    if args.json:
        rows = [
            row
            for name in args.matrices
            for row in matrix_rows(args.root, name, args.draws, singles.get(name))[0]
        ]
        print(json.dumps(rows, indent=1))
    elif args.sweep:
        sweep(args.root, args.matrices, set(args.kinds.split(",")), args.draws, singles)
    else:
        report(args.root, args.matrices, args.draws, singles)


if __name__ == "__main__":
    main()
