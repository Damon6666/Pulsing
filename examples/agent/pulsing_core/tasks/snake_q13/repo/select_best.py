#!/usr/bin/env python3
"""Put the team's best snake into solution.json.

The longest valid lane wins. solution.json is replaced only by a strictly longer valid
snake, so it can only grow. Exit 0 when solution.json is a valid snake afterwards.
"""
import glob
import os
import sys

ROOT = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, ROOT)

from score_lane import score  # noqa: E402
from verify_snake import load  # noqa: E402

SOLUTION = os.path.join(ROOT, "solution.json")


def main():
    best = None
    for path in sorted(glob.glob(os.path.join(ROOT, "lanes", "lane-*.json"))):
        n = score(path)
        if n is not None and (best is None or n > best[1]):
            best = (path, n)
    current = score(SOLUTION)
    if best is not None and (current is None or best[1] > current):
        with open(SOLUTION, "w", encoding="utf-8") as f:
            f.write(open(best[0], encoding="utf-8").read())
        print(f"solution.json <- {os.path.relpath(best[0], ROOT)} ({current} -> {best[1]} edges)")
    else:
        tail = f"; the best lane is {os.path.relpath(best[0], ROOT)} with {best[1]}" if best else ""
        print(f"solution.json stays as it is ({current} edges){tail}")
    final = score(SOLUTION)
    print(f"OK solution.json edges={final}" if final is not None else "INVALID solution.json")
    return 0 if final is not None else 1


if __name__ == "__main__":
    sys.exit(main())
