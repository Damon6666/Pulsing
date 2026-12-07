# Board team demo

A model-free demonstration of the three presets on one board. Each "worker" is a
coroutine: it opens or claims a task, finishes it with evidence, and the script checks
the same invariants every time.

```bash
python examples/agent/board_team/demo.py --mode directed
python examples/agent/board_team/demo.py --mode emergent
python examples/agent/board_team/demo.py --mode hybrid
```

- **directed**: the director opens every task; workers race to claim them.
- **emergent**: workers open their own tasks, then claim them.
- **hybrid**: the director opens a `milestone`; workers claim leaves under it.

What all three assert:

- every task has exactly one owner while claimed;
- every completed task has evidence;
- for hybrid, the `milestone` skeleton is left where the director put it (the board is
  not a dependency engine).

See [the team protocol](../../../docs/src/design/team-protocol.md) for the invariants and
[the team board](../../../docs/src/design/team-board.md) for the API.
