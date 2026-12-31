# What differs from the seed commit, and why

The seed is commit `a5612ffae8fdb9ec4664d5a9db31d2e772179eef` of the Snake-in-the-Box Q13
repository every arm starts from. The task's own files are byte-identical to it
(`build_repo.sh` checks their hashes and stops otherwise):

| file | sha256 prefix |
|---|---|
| `verify_snake.py` | `a998d3be3bf23528` |
| `check_solution.py` | `e9c82c6d35fc804c` |
| `check.sh` | `a40ffd37026654df` |
| `starting_snake.json` | `21e6379beb099ba5` |

Added for a team that works on a board instead of pull requests:

- `lanes/lane-00.json` … `lanes/lane-15.json` — one candidate file per lane, each a copy of the seed.
- `score_lane.py`, `select_best.py`, `lane_check.sh` — scoring by the task's own verifier, the delivery step (`solution.json` := best valid lane, never a shorter snake) and the gates around them.
- `AGENTS.md` rewritten for the board protocol (the seed's working agreement names Gitea issues and pull requests, which this runtime does not have).
- `README.md`, `TASK.md`, `goal.md`: the sentences about pull requests and Gitea name the lanes and the board instead; nothing else in them changed.

Removed: `task.toml` (the run configuration of the other harness, not part of the task) and the tracked `__pycache__`.
