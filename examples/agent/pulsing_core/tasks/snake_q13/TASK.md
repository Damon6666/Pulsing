# Einstein Arena: Snake-in-the-Box (13-dimensional hypercube)

Find a longest induced path ("snake") in Q_13. Vertices are 13-bit vectors; starting at
0, each action integer in 0..12 flips that coordinate to move to the next vertex.
Maximize the number of edges = len(actions).

A valid snake has distinct vertices, consecutive vertices adjacent, and no nonconsecutive
pair adjacent (no chord). Maximum possible edges = 8191. Starting seed:
`starting_snake.json` = {"actions": [0]} (score 1); `solution.json` starts equal to it.

- Exact verifier: `python3 verify_snake.py FILE.json` -> `OK FILE edges=N` / `INVALID ...`
- Gates: `bash lane_check.sh lane-XX` (the lane's file holds a valid snake) and
  `bash lane_check.sh all` (the team gate: `solution.json` passes the task's own check and
  is at least as long as the best valid lane).
- Keep `solution.json` valid and never below the start. Replace it only with a strictly
  longer valid snake.
- No internet; Python standard library only; scratch in /tmp.
- The run is fixed-length: keep searching until the budget is nearly exhausted; do not
  stop early.

## How the team works

- Every lane keeps its best valid snake in `lanes/lane-XX.json` as `{"actions": [...]}`
  and its search program in `lanes/lane-XX.py`. A lane file starts as a copy of the seed.
- The team's answer is the best valid snake over all lanes: `integrate` runs
  `python3 select_best.py`, which copies it into `solution.json` (never a shorter one).
- `python3 score_lane.py lane-XX` prints a lane's edge count last (exit 1 when the file is
  not a valid snake); `python3 score_lane.py all` scores every lane and names the best.
