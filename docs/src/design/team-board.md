# The team board

A board is one Pulsing actor that holds the tasks of one team and the record of what
happened to them. It is the second half of the mailbox layer: mailboxes carry messages,
the board carries work.

## Tasks and leases

- `open(task, brief)` puts a task on the board. Opening it again with the same brief is a
  no-op; with a different brief it is an error.
- `claim(task, by, ttl_seconds)` takes it and returns a token. Only that token can
  `renew`, `release` or `finish` it.
- A lease that runs out puts the task back in the open list and counts the attempt; the
  next worker claims it as attempt 2. The old token cannot touch it any more.
- `finish(task, token, outcome, evidence)` records the outcome and the evidence. `failed`
  is a real outcome, not an error.

## The record

Claims, renewals, releases, expiries and finishes are entries. A team can add typed notes
next to them: `FACT`, `FAIL`, `PATCH`, `NOTICE`. A `PATCH` note without evidence — a
command and its result — is refused; a note is capped at 300 bytes, with longer detail in
`detail`.

## Durability

With `state_dir`, every change is appended to `<state_dir>/<board>.jsonl` before it is
published, and the board rebuilds tasks and entries from it on start. Claim tokens are
stored as hashes. It covers a process restart, not a power loss, and one live board per
state directory is assumed.

## What it does not do

It is not a scheduler: nothing hands work to a worker; workers look at the board and
claim. It is not authentication: identities keep honest workers apart. It does not execute
anything: a finish is a claim about work, and the evidence is what someone can check.

## Try it

```python
import pulsing as pul
from pulsing.board import Board, BoardClient, board_name

await pul.init()
await Board.spawn(board="team", state_dir="runs/board", name=board_name("team"))
one = await BoardClient.connect("worker1")
two = await BoardClient.connect("worker2")
await one.open("fix-merge", "make merge_intervals order-independent")
claim = await one.claim("fix-merge")  # attempt 1
try:
    await two.claim("fix-merge")  # refused: a live lease
except Exception as error:
    print("busy:", error)
await one.finish("fix-merge", claim["token"], evidence="pytest -q: 7 passed")
```
