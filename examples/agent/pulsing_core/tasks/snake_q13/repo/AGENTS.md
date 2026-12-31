# Working agreement — Snake-in-the-Box Q13 (board team)

- Goal: maximize the number of edges of a valid induced path in `Q_13`.
- The team's answer is `solution.json`: it must hold the longest valid snake the team has found.
- Every lane owns `lanes/lane-XX.json` (its best valid snake) and `lanes/lane-XX.py` (its search program). Claim one `unit:lane-XX` item from the board; that lane is yours while you hold it, and you edit only its files.
- Read every file freely. A longer valid snake found in another lane may be copied into your own lane file and extended from there.
- Verify with `python3 verify_snake.py FILE.json`. A lane's gate is `bash lane_check.sh lane-XX`; the team's gate is `bash lane_check.sh all`.
- Put a valid snake into your lane file early and write every better one into it as you find it: the file is scored as it stands when the budget ends.
- Work on distinct search strategies and share verified findings as notes on the board (`board_note`); read the others' notes (`board_entries`) before choosing what to try.
- Use Python standard library only; no internet; scratch under `/tmp`.
- Do not edit the verifier, the check scripts, the seed file or the helper scripts. The run is fixed-length: do not stop early.
