# Einstein Arena: Hadamard Maximal Determinant (order 51) — scratch start

Find a 51×51 matrix A with entries in {-1,+1} maximizing score = log10(|det A|).

This run starts from a **random ±1 matrix**, not from any leaderboard answer. The starting
matrix is `starting_matrix.json` and its exact verified score is **31.045335193229**
(det = 11100312189603496039481532743680). `solution.json` initially equals it. The theoretical Hadamard bound is
51^(51/2) = 10^43.543039.

- Exact verifier: `python3 verify_hadamard.py FILE.json`.
- Gate commands: `bash check.sh lane-XX`, `bash check.sh all`, `bash check.sh oracle`.
- The board has one `unit:lane-XX` item per writer lane. Each writer owns its own
  `lanes/lane-XX.json` and `lanes/lane-XX.py`; search independently, keep the best valid
  matrix in its JSON, and run `bash check.sh lane-XX` before finishing.
- After all lanes complete, claim `integrate`: inspect lane matrices, pick the best valid
  candidate, write `solution.json`, and run `bash check.sh all`.
- There is no internet or external baseline. Use Python standard library only. Scratch
  files under /tmp, not in the repo.
- The run is fixed-length: keep searching until the budget is nearly exhausted; do not
  stop early.
