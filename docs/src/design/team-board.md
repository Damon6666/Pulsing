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
- `finish(task, token, outcome, evidence, artifacts)` records the outcome and what can be
  checked. A `completed` task needs at least one of the two: non-empty evidence, or an
  artifact. `failed` is a real outcome and needs neither.

## The record

Claims, renewals, releases, expiries and finishes are entries. A team can add typed notes
next to them: `FACT`, `FAIL`, `PATCH`, `NOTICE`. A `PATCH` note without evidence or an
artifact is refused; a note is capped at 300 bytes, with longer detail in `detail`.

## Artifacts

`evidence` is the human-readable summary. `artifacts` is the machine part: a bounded list
of references to what someone can check.

- `kind` is one of `patch`, `commit`, `file`, `test`, `review`, `url`, `note`.
- `ref` names the thing (a path, a commit id, a URL).
- `file` and `patch` also need a 64-hex `sha256`.
- `test` also needs the `command` and its integer `exit`.
- `review` also needs a `verdict` (`CLEAN`, `NEEDS_FIX` or `unclear`).

A list is capped at 20 artifacts, 1000 bytes each and 4000 bytes in total. The board does
not run the command or read the file: an artifact is a claim that is cheap for someone
else to verify, not a verification.

## Durability

With `state_dir`, every change is appended to `<state_dir>/<board>.jsonl` before it is
published, and the board rebuilds tasks and entries from it on start. Each appended record
is flushed and fsynced; compaction fsyncs the new file and its directory before the rename
counts. That covers a process restart and a power loss on the machine that holds the file.
It is not replication: one live board per state directory is assumed, and there is no copy
on another machine. Claim tokens are stored as hashes.

## What it does not do

It is not a scheduler: nothing hands work to a worker; workers look at the board and
claim. It is not authentication: identities keep honest workers apart. It does not execute
anything: a finish is a claim about work, and the evidence is what someone can check.

## Over MCP

A worker can use the board through a small MCP server, one identity per process:

```bash
python -m pulsing.board mcp --identity worker1 --board team --seed 127.0.0.1:4100
```

It exposes `board_open`, `board_claim`, `board_renew`, `board_release`, `board_finish`,
`board_note`, `board_tasks`, `board_status` and `board_entries`. The identity is bound by
the command line, so a worker cannot claim or finish as someone else. `--managed` spawns
a board on the seed if there is none; a worker normally just resolves the board its
director hosts.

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
