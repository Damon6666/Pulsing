"""The sentences of the seed's documentation that name pull requests, rewritten for a team
that works on a board. Every replacement must match the seed text exactly once, or the
build stops: nothing else in those files may change.

usage: python3 _overlay.py <worktree base>
"""
import pathlib
import sys

root = pathlib.Path(sys.argv[1])


def sub(name, old, new):
    path = root / name
    text = path.read_text(encoding="utf-8")
    if text.count(old) != 1:
        raise SystemExit(f"overlay: {name}: the seed text was not found exactly once: {old[:70]!r}")
    path.write_bytes(text.replace(old, new).encode("utf-8"))


sub(
    "goal.md",
    "Every PR\nmust pass `bash check.sh pr` (exact verifier and no regression below the seed); final\n"
    "evaluation runs `bash check.sh final`. Work as a team for the fixed budget: use Gitea\n"
    "issues/PRs to split search strategies, share verified findings, merge improvements early,\n"
    "and keep searching until the budget ends.",
    "Every change to\n`solution.json` must pass `bash check.sh all` (exact verifier and no regression below the\n"
    "seed); final evaluation runs `bash check.sh final`. Work as a team for the fixed budget:\n"
    "split search strategies over the lanes, share verified findings as notes on the board,\n"
    "keep every lane's best snake in its lane file, and keep searching until the budget ends.",
)
sub(
    "TASK.md",
    "- Gates: `bash check.sh pr` / `main` / `final`.\n",
    "- Gates: `bash lane_check.sh lane-XX` (one lane's file) and `bash lane_check.sh all` (the team:\n"
    "  `solution.json` passes `check.sh all` and is at least as long as the best valid lane).\n"
    "  `bash check.sh final` is the final evaluation.\n",
)

readme = root / "README.md"
text = readme.read_text(encoding="utf-8")
if "## Lanes" in text:
    raise SystemExit("overlay: README.md already has a lanes section")
if not text.endswith("not from any leaderboard answer.\n"):
    raise SystemExit("overlay: README.md does not end as the seed's does")
readme.write_bytes((text + """
## Lanes (board team)

- `lanes/lane-XX.json` — the best valid snake of lane `XX`, as `{"actions": [...]}`; it starts as a copy of the seed.
- `lanes/lane-XX.py` — that lane's search program.
- `score_lane.py` — `python3 score_lane.py lane-XX` prints a lane's edge count last (exit 1 unless the file holds a valid snake); `python3 score_lane.py all` scores every lane and names the best.
- `select_best.py` — copies the best valid lane into `solution.json`; never a shorter snake than the one already there.
- `lane_check.sh` — `bash lane_check.sh lane-XX` (a lane's gate) and `bash lane_check.sh all` (the team's gate).

The team's answer is the best valid snake over all lanes, kept in `solution.json`.
""").encode("utf-8"))
print("overlay: README.md, TASK.md, goal.md name the lanes and the board")
