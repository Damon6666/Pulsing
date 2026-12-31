#!/bin/bash
# The gates of the lanes.
#   bash lane_check.sh lane-XX   the lane's file holds a valid snake
#   bash lane_check.sh all       solution.json passes the task's own check (check.sh all) and
#                                is at least as long as the best valid lane
# Validation is the task's own verifier; this script adds no rule of its own.
set -u
cd "$(dirname "$0")"
case "${1:-all}" in
  all)
    bash check.sh all || exit 1
    python3 score_lane.py all || exit 1
    python3 - <<'PY' || exit 1
import glob
from score_lane import score
lanes = [n for n in (score(p) for p in glob.glob("lanes/lane-*.json")) if n is not None]
sol = score("solution.json")
best = max(lanes) if lanes else None
if sol is None:
    print("FAIL solution.json is not a valid snake")
    raise SystemExit(1)
if best is not None and sol < best:
    print(f"FAIL solution.json has {sol} edges but a lane holds {best}: run `python3 select_best.py`")
    raise SystemExit(1)
print(f"OK solution.json holds the team's best ({sol} edges)")
PY
    ;;
  lane-*)
    python3 score_lane.py "$1"
    ;;
  *)
    echo "usage: lane_check.sh <lane-XX|all>" >&2
    exit 2
    ;;
esac
