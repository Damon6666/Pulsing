#!/bin/bash
# Assemble the worktree base of the Snake task: the seed commit, plus the lane overlay.
# The task's own files must stay byte-identical to the seed; the build stops otherwise.
#
# usage: build_repo.sh <seed_repo> <seed_commit> <dest> [lanes]
set -euo pipefail
SEED_REPO=$1
SEED=$2
DEST=$3
LANES=${4:-16}
HERE=$(cd "$(dirname "$0")" && pwd)

rm -rf "$DEST"
mkdir -p "$DEST"
git -C "$SEED_REPO" archive "$SEED" | tar -x -C "$DEST"
rm -f "$DEST/task.toml"              # the run configuration of another harness, not part of the task
rm -rf "$DEST/__pycache__"
mkdir -p "$DEST/lanes"
for i in $(seq 0 $((LANES - 1))); do
  printf '{\n "actions": [\n  0\n ]\n}\n' > "$DEST/lanes/$(printf 'lane-%02d' "$i").json"
done
cp "$HERE/repo/score_lane.py" "$HERE/repo/select_best.py" "$HERE/repo/lane_check.sh" \
   "$HERE/repo/AGENTS.md" "$HERE/repo/SEED_DIFF.md" "$DEST/"
python3 "$HERE/_overlay.py" "$DEST"
chmod +x "$DEST/lane_check.sh" "$DEST/score_lane.py" "$DEST/select_best.py" "$DEST/check.sh" "$DEST/"*.py

for f in verify_snake.py check_solution.py check.sh starting_snake.json; do
  a=$(git -C "$SEED_REPO" show "$SEED:$f" | sha256sum | cut -d' ' -f1)
  b=$(sha256sum "$DEST/$f" | cut -d' ' -f1)
  if [ "$a" != "$b" ]; then echo "GUARD CHANGED: $f" >&2; exit 1; fi
done
( cd "$DEST" && bash lane_check.sh all && python3 select_best.py && bash check.sh final ) | tail -8
rm -rf "$DEST/__pycache__"       # the check above imported the verifier
echo "built $DEST from $SEED"
