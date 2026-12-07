"""Compare the kinds of one matrix, and the matrices of one sweep.

    python bench_report.py --root <runs> matrix_synth16 matrix_synth32 matrix_synth64

For every matrix: the kinds with their verdict, their cost, and next to every team
what independent sampling reaches for the same tokens. That number comes from the
single agent's own samples: with `p` the pass rate of one sample and `c` its tokens,
a budget of `b` tokens buys `b / c` samples and passes with
`1 - (1 - p) ** (b / c)`. Tokens are the input tokens that were not cached plus the
output tokens. The last column is the two-sided Fisher test of the team's passes
against the single agent's samples: how much the two verdicts could be the same coin.

For the single agent, the pass rate under tighter and tighter time limits: a sample
counts only if it finished within the limit. That is the curve a per-agent budget
moves along, and what a team of writers has to beat under the same limit.
"""

from __future__ import annotations

import argparse
import json
import math
import pathlib
import re

import bench_matrix

LIMITS = (120, 180, 240, 300, 420, 600, 900)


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


def _samples(kind_dir):
    """The finished single-agent samples of a matrix: (seconds, passed, billed)."""
    out = []
    for path in sorted(pathlib.Path(kind_dir).glob("*/result.json")):
        result = json.loads(path.read_text(encoding="utf-8"))
        if result.get("unfinished"):
            continue
        row = bench_matrix.summarize([result])
        out.append(
            (
                result.get("session_seconds") or 0.0,
                bench_matrix.passed(result),
                billed(row),
            )
        )
    return out


def under_time_limits(samples, limits=LIMITS):
    """The single agent's pass rate when only samples within each limit count."""
    return {
        limit: round(
            sum(ok and seconds <= limit for seconds, ok, _ in samples)
            / max(sum(seconds <= limit for seconds, _, _ in samples), 1),
            2,
        )
        for limit in limits
    }


def report(root, names):
    root = pathlib.Path(root)
    for name in names:
        table = bench_matrix.load(root / name)
        if not table:
            print(f"=== {name}: no finished attempt")
            continue
        task = ""
        singles = [
            kind_dir
            for kind_dir in sorted((root / name).iterdir())
            if kind_dir.name.startswith("single")
        ]
        samples = _samples(singles[0]) if singles else []
        if samples:
            first = next((root / name / singles[0].name).glob("*/result.json"))
            task = json.loads(first.read_text(encoding="utf-8")).get("task", "")
        single = next(
            (row for kind, row in table.items() if kind.startswith("single")), None
        )
        p = single["pass_rate"] if single else 0.0
        unit = billed(single) if single else 0.0
        print(f"=== {name}  ({task})")
        head = (
            f"{'kind':26s} {'pass':>8s} {'95% ci':>13s} {'agent-s':>8s} {'wall':>7s} "
            f"{'billed':>9s} {'per pass':>9s} {'B@tokens':>9s} {'Fisher p':>8s}"
        )
        print(head)
        print("-" * len(head))
        for kind, row in table.items():
            tokens = billed(row)
            matched, pvalue = "", ""
            if not kind.startswith("single") and unit > 0:
                matched = f"{1 - (1 - p) ** (tokens / unit):.2f}"
                pvalue = f"{fisher(row['passes'], row['n'], single['passes'], single['n']):.2f}"
            per_pass = (
                round(tokens * row["n"] / row["passes"]) if row["passes"] else None
            )
            ci = row["pass_ci"]
            print(
                f"{kind:26s} {row['passes']:>3d}/{row['n']:<4d} [{ci[0]:.2f},{ci[1]:.2f}] "
                f"{row['agent_seconds']:>8.1f} {row['wall_seconds']:>7.1f} {tokens:>9.0f} "
                f"{str(per_pass):>9s} {matched:>9s} {pvalue:>8s}"
            )
        if samples:
            print(f"single under a time limit: {under_time_limits(samples)}")
            times = sorted(seconds for seconds, _, _ in samples)
            print(
                f"single session seconds: min {times[0]:.0f}, median {times[len(times) // 2]:.0f}, max {times[-1]:.0f}"
            )
        print()


def sweep(root, names, kinds):
    """One line per size and kind: the rows a phase diagram is drawn from."""
    root = pathlib.Path(root)
    print(
        f"{'size':>5s} {'kind':26s} {'pass':>8s} {'95% ci':>13s} {'agent-s':>8s} {'wall':>7s} {'billed':>9s} {'B@tokens':>9s}"
    )
    for name in names:
        table = bench_matrix.load(root / name)
        single = next(
            (row for kind, row in table.items() if kind.startswith("single")), None
        )
        if not single:
            continue
        sizes = re.findall(r"\d+", name)
        p, unit = single["pass_rate"], billed(single)
        for kind, row in table.items():
            if kind.startswith("single") or kind not in kinds:
                continue
            tokens = billed(row)
            ci = row["pass_ci"]
            matched = 1 - (1 - p) ** (tokens / unit) if unit else 0.0
            print(
                f"{(sizes[-1] if sizes else '?'):>5s} {kind:26s} {row['passes']:>3d}/{row['n']:<4d} "
                f"[{ci[0]:.2f},{ci[1]:.2f}] {row['agent_seconds']:>8.1f} "
                f"{row['wall_seconds']:>7.1f} {tokens:>9.0f} {matched:>9.2f}"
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
    parser.add_argument("--kinds", default="team-iso-scope,team-iso,team")
    args = parser.parse_args()
    if args.sweep:
        sweep(args.root, args.matrices, set(args.kinds.split(",")))
    else:
        report(args.root, args.matrices)


if __name__ == "__main__":
    main()
