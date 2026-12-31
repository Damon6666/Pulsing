#!/usr/bin/env python3
"""Score the lanes of Snake-in-the-Box Q13 with the task's own verifier.

    python3 score_lane.py lane-XX   the lane's edge count, printed last; exit 1 unless the
                                    file holds a valid snake
    python3 score_lane.py all       every lane, solution.json, then the best lane last

Validation is `verify_snake.evaluate`; nothing here decides what a valid snake is.
"""
import glob
import os
import sys

ROOT = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, ROOT)

from verify_snake import evaluate, load  # noqa: E402


def lane_path(name):
    """`lanes/lane-03.json` for `lane-03`; a path that is given whole is taken as it is."""
    return name if name.startswith("lanes/") or os.sep in name else os.path.join(ROOT, "lanes", name + ".json")


def score(path):
    """The edge count of the valid snake in `path`, or None when the file is missing or invalid."""
    try:
        return int(evaluate(load(path)))
    except Exception:
        return None


def show(label, n):
    print(f"{label}: {'INVALID' if n is None else n}")


def main():
    args = sys.argv[1:]
    if len(args) != 1:
        print("usage: score_lane.py <lane-XX|all>", file=sys.stderr)
        return 2
    if args[0] == "all":
        best = None
        for path in sorted(glob.glob(os.path.join(ROOT, "lanes", "lane-*.json"))):
            lane = os.path.basename(path)[:-5]
            n = score(path)
            show(lane, n)
            if n is not None and (best is None or n > best[1]):
                best = (lane, n)
        show("solution.json", score(os.path.join(ROOT, "solution.json")))
        if best is None:
            print("no valid lane")
            return 1
        print(f"best {best[0]} edges={best[1]}")
        return 0
    path = lane_path(args[0])
    n = score(path)
    if n is None:
        print(f"INVALID {os.path.relpath(path, ROOT)}: no valid snake")
        return 1
    print(f"OK {os.path.relpath(path, ROOT)} edges={n}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
