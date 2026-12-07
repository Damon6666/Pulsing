# The team protocol

Three presets, one set of invariants. Directed, emergent and hybrid differ only in who
opens a task and who picks it; the rules below are the same in all three, and the board
enforces them whether or not a model remembers them.

## The invariants

1. **One owner per task.** `claim` returns a token and a lease. A second claim while the
   lease is live is refused; the token is the only way to `renew`, `release` or `finish`.
2. **A lease that runs out is retried, not lost.** The task returns to the open list, the
   attempt count goes up, and the old token cannot touch it any more.
3. **A completed task needs something to check.** `finish(outcome="completed")` requires
   non-empty evidence or at least one artifact; `PATCH` notes follow the same rule. The
   board rejects a claim about work with nothing behind it.
4. **Artifacts are bounded and typed.** `patch`, `commit`, `file`, `test`, `review`,
   `url`, `note`; a `test` carries its command and exit, a `file`/`patch` its sha256.
5. **The journal is the record.** Every task change and every entry is appended and
   fsynced before it is published; a restart rebuilds tasks, claims and tokens from it.
   A half-written tail is dropped, damage in the middle is reported.
6. **Opening is idempotent.** The same task with the same brief is a no-op; the same task
   with a different brief is an error. A resumed run can re-open what it already opened.
7. **The board is not authentication.** An identity keeps honest workers apart. It does
   not prove who a caller is, and it does not execute anything.

## The three presets

| Preset | Who opens the tasks | Who picks them |
|---|---|---|
| **Directed** | the director, from a fixed list | the worker named in the letter |
| **Emergent** | the workers themselves | the worker that opened or found it |
| **Hybrid** | the director opens a skeleton; workers open leaves | any worker, by claim |

The protocol is the same because the unit is the task, not the message. A letter tells a
worker that work exists; the board says who owns it and what counts as done.

## What the runner adds

The board is the substrate. A team runner adds four things on top:

- **Acceptance.** A command runs on the result; its exit code is the verdict, not a
  reviewer's opinion.
- **Budget.** Wall clock and letter count are checked before every send and every wait is
  cut to what is left.
- **Gates.** A plan before the writer starts, a completed board task per role, acceptance
  before `clean`.
- **Resume.** A checkpoint at every phase change plus deterministic letter keys; a killed
  run continues from the same directory.

## Try the three presets

A model-free demo runs all three on one board; each worker is a coroutine, not a model:

```bash
python examples/agent/board_team/demo.py --mode directed
python examples/agent/board_team/demo.py --mode emergent
python examples/agent/board_team/demo.py --mode hybrid
```

Every mode asserts that all tasks end completed, none stays claimed, and (for hybrid) the
`milestone` skeleton is left open.

## What it does not promise

That the work is correct, that a review is right, or that a side effect happens exactly
once. It promises that a claim is exclusive, that a completion has evidence, and that the
record survives a restart. See [the board](team-board.md) for the limits of the board and
[the mailboxes](agent-mailboxes.md) for the limits of delivery.
