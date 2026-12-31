#!/usr/bin/env python3
"""Write split.json: one lane per worker, each with a search strategy of its own.

The strategies are the seed's own list, in the seed's own words ("greedy/beam/backtracking,
heuristic extension, local moves, simulated annealing, symmetry tricks" -- the working
agreement every arm starts with). Nothing is added: the baseline arm got that list and nothing
more, so this arm gets that list and nothing more.

usage: python3 _make_split.py <lanes> [out.json]
"""
import json
import sys

STRATEGIES = ["greedy/beam/backtracking", "heuristic extension", "local moves",
              "simulated annealing", "symmetry tricks"]


def brief(lane, strategy):
    return (
        f"You own lanes/{lane}.json and lanes/{lane}.py. Find the longest valid snake you can in Q_13 "
        f'and keep your best valid snake in lanes/{lane}.json as {{"actions": [...]}}. The file starts as '
        f"the seed ([0], 1 edge): put a valid snake there early, run `bash lane_check.sh {lane}`, then "
        f"finish the item with that output as evidence -- the board puts the unit back on the list while "
        f"the budget lasts. The team works in parallel on distinct search strategies; this lane's is: "
        f"{strategy}. Scratch files go in /tmp. You may read every file: a longer valid snake in another "
        f"lane may be copied into your lane file and extended from there. Do not edit other lanes, "
        f"solution.json or the task's protected files."
    )


def main():
    count = int(sys.argv[1]) if len(sys.argv) > 1 else 16
    parts = []
    for i in range(count):
        lane = f"lane-{i:02d}"
        if i < len(STRATEGIES):
            strategy = STRATEGIES[i]
        elif i < 2 * len(STRATEGIES):
            strategy = STRATEGIES[i - len(STRATEGIES)] + " (a second lane on it: take a different variant)"
        else:
            strategy = "free choice -- one of the five the team lists, or one of your own"
        parts.append({
            "name": lane,
            "files": [f"lanes/{lane}.json", f"lanes/{lane}.py"],
            "brief": brief(lane, strategy),
        })
    out = json.dumps({"subtasks": parts}, indent=1, ensure_ascii=False) + "\n"
    if len(sys.argv) > 2:
        with open(sys.argv[2], "w", encoding="utf-8", newline="\n") as f:
            f.write(out)
    else:
        sys.stdout.write(out)


if __name__ == "__main__":
    main()
