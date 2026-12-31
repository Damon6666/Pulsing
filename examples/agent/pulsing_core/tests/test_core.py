import importlib.util
import tempfile
import unittest
from pathlib import Path

from pulsing_core import config, prompts, taskpack


class CoreTests(unittest.TestCase):
    def test_defaults_are_resident(self):
        cfg = config.load(Path("/nonexistent/team.toml"))
        self.assertEqual(cfg["worker_lifecycle"], "resident")
        self.assertEqual(cfg["contract_file"], "CONTRACT.md")
        self.assertIn("check_all_command", cfg)

    def test_task_manifest_merge(self):
        with tempfile.TemporaryDirectory() as d:
            Path(d, "task.toml").write_text(
                "[task]\nname = 'tiny'\ncheck_all_command = 'python3 -c pass'\n"
                "feedback_command = 'python3 check.py {unit}'\n"
                "protected_paths = 'tests/'\n", encoding="utf-8")
            cfg = taskpack.apply(config.load(Path("/nonexistent/team.toml")), d)
            self.assertEqual(cfg["task_name"], "tiny")
            self.assertEqual(cfg["check_all_command"], "python3 -c pass")

    def test_emergent_letter_is_generic(self):
        cfg = taskpack.apply(config.load(Path("/nonexistent/team.toml")), "tasks/einstein_hadamard")
        cfg = dict(cfg, writer_timeout_secs=600, idle_stops=True)
        parts = [{"name": "unit-a", "files": ["a.json"], "brief": "do A"}]
        text = prompts.emergent_letter("TASK PROMPT", parts, "w1", "/tmp/repo", cfg)
        self.assertIn("unit:unit-a", text)
        self.assertIn("TASK PROMPT", text)
        self.assertIn("verify_hadamard.py", text)
        self.assertNotIn("pandoc", text.lower())
        self.assertNotIn(".pbench", text)
        self.assertNotIn("check.sh oracle", text)

    def test_programbench_manifest_hooks(self):
        cfg = taskpack.apply(config.load(Path("/nonexistent/team.toml")), "tasks/programbench_pandoc_v6")
        self.assertEqual(cfg["feedback_command"], "bash check.sh {unit}")
        parts = [{"name": "w-latex", "files": ["latex.py"], "brief": "output format"}]
        text = prompts.emergent_letter("TASK", parts, "w1", "/tmp/repo", dict(cfg, writer_timeout_secs=600))
        self.assertIn("bash check.sh {unit}", text)
        self.assertIn("bash check.sh all", text)
        self.assertIn("protected paths", text)

    # the mail layer imports the `pulsing` package, which only the run environment has
    @unittest.skipUnless(importlib.util.find_spec("pulsing"), "needs the pulsing package")
    def test_resident_worker_stops_after_max_respawns(self):
        """A worker whose app-server dies on every turn is reopened at most `max_respawns` times."""
        import asyncio
        import time
        from pulsing_core import director
        from pulsing_core.budget import Budget

        class Session:
            def __init__(self, role):
                self.role, self.running, self.ended, self.outcome, self.turns = role, True, None, None, 0
                self.captured = 0

            async def run_turn(self, prompt, timeout=None):
                self.turns += 1
                self.running = False
                return {"outcome": "dead"}

            def capture_death(self):
                self.captured += 1

            async def interrupt_current(self):
                return None

            async def stop(self):
                self.running = False

            def record(self):
                return {"role": self.role, "turns": self.turns, "outcome": self.outcome,
                        "captured": self.captured}

        class Sessions:
            def __init__(self):
                self.started = []

            async def start_resident(self, role, name):
                if len(self.started) > 20:
                    raise AssertionError("the worker reopened its session beyond max_respawns")
                self.started.append(name)
                return Session(role)

        class Board:
            async def tasks(self):
                return {"items": []}

        class Mail:
            def __init__(self):
                self.board, self.sent = Board(), []

            async def send(self, role, subject, body, thread_id, key=None):
                self.sent.append(subject)
                return {"id": f"letter-{len(self.sent)}", "state": "unread"}

            async def state(self, role, letter_id):
                return "unread"

            async def replies(self, role, thread_id, since=0.0):
                return []

        class Ledger:
            def __init__(self):
                self.ops = []

            def op(self, name, **fields):
                self.ops.append(name)

        sessions, res, ledger = Sessions(), {"sessions": []}, Ledger()
        cfg = {"writer_timeout_secs": 600, "max_respawns": 3, "poll_secs": 0.2, "edit_tools": False}
        outcome = asyncio.run(director._emergent_resident_worker(
            Mail(), sessions, cfg, "TASK", None, "/tmp/repo", "", "w1", ("emergent", "do the work"),
            "thread-1", res, ledger, Budget(600), "emergent", time.monotonic() + 600))
        self.assertEqual(outcome, "dead")
        self.assertEqual(sessions.started, ["emergent-w1", "emergent-w1-r1", "emergent-w1-r2", "emergent-w1-r3"])
        self.assertEqual(res.get("respawns"), 3)
        self.assertEqual(len(res["sessions"]), 4)
        self.assertEqual([r["captured"] for r in res["sessions"]], [1, 1, 1, 1])   # why each one died
        self.assertEqual([r["outcome"] for r in res["sessions"]], ["dead"] * 4)
        self.assertEqual(ledger.ops.count("respawn"), 3)

    # ---- v0.1.2: a fixed-length run keeps working after the board is settled

    def test_keep_improving_config(self):
        cfg = config.load(Path("/nonexistent/team.toml"), keep_improving=True, improve_min_secs=300,
                          improve_score_command="score {unit}")
        self.assertTrue(cfg["keep_improving"])
        self.assertEqual(cfg["improve_min_secs"], 300.0)
        self.assertEqual(cfg["improve_score_command"], "score {unit}")
        self.assertEqual(cfg["improve_score_timeout_secs"], 120.0)
        with self.assertRaises(ValueError):
            config.load(Path("/nonexistent/team.toml"), keep_improving="yes")
        with self.assertRaises(ValueError):
            config.load(Path("/nonexistent/team.toml"), improve_min_secs=-1)
        with self.assertRaises(ValueError):
            config.load(Path("/nonexistent/team.toml"), skip_contract="yes")
        self.assertFalse(config.load(Path("/nonexistent/team.toml"))["skip_contract"])
        with tempfile.TemporaryDirectory() as d:
            Path(d, "task.toml").write_text(
                "[task]\nname='s'\nimprove_score_command='score {unit}'\n", encoding="utf-8")
            self.assertEqual(
                taskpack.apply(config.load(Path("/nonexistent/team.toml")), d)["improve_score_command"],
                "score {unit}")

    def test_keep_improving_letters(self):
        from pulsing_core import prompts
        cfg = taskpack.apply(config.load(Path("/nonexistent/team.toml")), "tasks/einstein_hadamard")
        cfg = dict(cfg, writer_timeout_secs=600, idle_stops=True)
        parts = [{"name": "unit-a", "files": ["a.json"], "brief": "do A"}]
        first = prompts.emergent_letter("TASK PROMPT", parts, "w1", "/tmp/repo", cfg)
        self.assertIn(", reply `DONE` with the board counts", first)
        self.assertIn("board_note", first)        # the board's record is the team's shared context
        self.assertIn("board_entries", first)
        fixed = prompts.emergent_letter("TASK PROMPT", parts, "w1", "/tmp/repo",
                                        dict(cfg, keep_improving=True))
        self.assertNotIn(", reply `DONE` with the board counts", fixed)
        self.assertIn("Never reply `DONE`", fixed)
        self.assertIn("end your turn with the", fixed)
        letter = prompts.emergent_improve("w2", "/tmp/repo", {"unit:lane-03": 3})
        self.assertIn("no worse", letter)
        self.assertIn("Another pass", letter)
        self.assertIn("`unit:lane-03` (pass 3)", letter)
        self.assertIn("a unit you worked on before", letter)
        self.assertIn("Never reply `DONE`", letter)
        self.assertIn("may be claimed whenever it is open", fixed)
        self.assertIn("Claim `integrate`", first)
        self.assertIn("`contract`", first)
        self.assertNotIn("`contract` —", prompts.emergent_letter(
            "TASK PROMPT", parts, "w1", "/tmp/repo", dict(cfg, skip_contract=True)))

    @unittest.skipUnless(importlib.util.find_spec("pulsing"), "needs the pulsing package")
    def test_ratchet_keeps_the_best_of_every_pass(self):
        """A pass that scores lower is put back; a better one is kept; one the deadline cut
        off is scored as its files stand."""
        import asyncio
        from pulsing_core import director

        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            (root / "tree" / "lanes").mkdir(parents=True)
            unit = root / "tree" / "lanes" / "a.json"
            unit.write_text("20", encoding="utf-8")
            ratchet = director._Ratchet(root / "tree", {"unit:a": ["lanes/a.json"]}, root / "best")

            async def run(name):
                return "valid, score " + unit.read_text(encoding="utf-8")

            def item(state, attempt):
                return [{"task": "unit:a", "state": state, "attempt": attempt}]

            async def go():
                rows = []
                rows += await ratchet.look(item("completed", 1), run)
                rows += await ratchet.look(item("completed", 1), run)          # the same pass is not scored twice
                unit.write_text("30", encoding="utf-8")
                rows += await ratchet.look(item("completed", 2), run)
                self.assertEqual(unit.read_text(encoding="utf-8"), "30")
                unit.write_text("5", encoding="utf-8")
                rows += await ratchet.look(item("completed", 3), run)
                self.assertEqual(unit.read_text(encoding="utf-8"), "30")       # worse: put back
                unit.write_text("7", encoding="utf-8")
                rows += await ratchet.look(item("failed", 4), run)
                self.assertEqual(unit.read_text(encoding="utf-8"), "30")       # cut off and lower: put back
                unit.write_text("45", encoding="utf-8")
                rows += await ratchet.look(item("failed", 5), run)
                self.assertEqual(unit.read_text(encoding="utf-8"), "45")       # cut off, but better: kept
                unit.write_text("broken", encoding="utf-8")
                rows += await ratchet.look(item("failed", 6), run)
                self.assertEqual(unit.read_text(encoding="utf-8"), "45")       # cut off and invalid: put back
                unit.write_text("40", encoding="utf-8")
                rows += await ratchet.look(item("claimed", 7), run, finalize=True)
                self.assertEqual(unit.read_text(encoding="utf-8"), "45")
                unit.write_text("50", encoding="utf-8")
                rows += await ratchet.look(item("claimed", 8), run, finalize=True)
                self.assertEqual(unit.read_text(encoding="utf-8"), "50")
                unit.write_text("60", encoding="utf-8")        # changed while nobody held the unit
                rows += await ratchet.look(item("completed", 2), run, finalize=True)
                self.assertEqual(unit.read_text(encoding="utf-8"), "60")       # the end looks again
                unit.write_text("20", encoding="utf-8")        # made worse while nobody held it
                rows += await ratchet.look(item("completed", 2), run, finalize=True)
                self.assertEqual(unit.read_text(encoding="utf-8"), "60")
                return rows

            rows = asyncio.run(go())
            self.assertEqual([row["action"] for row in rows],
                             ["baseline", "keep", "rollback", "rollback", "keep", "rollback_failed",
                              "rollback", "keep", "keep", "rollback"])
            self.assertEqual(ratchet.best, {"unit:a": 60.0})
            self.assertEqual(director._last_number("checking lane\nOK edges=2825\n"), 2825.0)
            self.assertEqual(director._last_number("det = 1.11e+35"), 1.11e35)
            self.assertIsNone(director._last_number("no number here"))

    @unittest.skipUnless(importlib.util.find_spec("pulsing"), "needs the pulsing package")
    @unittest.skipUnless(importlib.util.find_spec("pulsing"), "needs the pulsing package")
    def test_runnable_integrate_anytime(self):
        from pulsing_core import director  # only the helper; it needs no board
        items = [{"task": "unit:a", "state": "claimed"}, {"task": "integrate", "state": "open"},
                 {"task": "unit:b", "state": "open"}]
        self.assertEqual(director._runnable(items), ["unit:b"])
        self.assertEqual(director._runnable(items, integrate_anytime=True), ["integrate", "unit:b"])
        items[0]["state"] = "completed"
        self.assertEqual(director._runnable(items), ["unit:b"])       # a unit is still open
        items[2]["state"] = "completed"
        self.assertEqual(director._runnable(items), ["integrate"])    # every unit settled

    @unittest.skipUnless(importlib.util.find_spec("pulsing"), "needs the pulsing package")
    def test_watchdog_keeps_the_board_full_and_delivers(self):
        """With less on the board than the team can hold, a completed unit goes back on the
        list at once, so a worker that hands in a pass never waits for the slowest unit. Every
        kept pass is delivered; a worse one is put back; `integrate` stays off the board."""
        import asyncio
        import json
        import time
        import unittest.mock
        from pulsing_core import director
        from pulsing_core.ledger import Ledger

        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            (root / "tree" / "lanes").mkdir(parents=True)
            (root / "task").mkdir()
            for lane in ("a", "b"):
                (root / "tree" / "lanes" / f"{lane}.json").write_text("20", encoding="utf-8")
            (root / "task" / "split.json").write_text(json.dumps({"subtasks": [
                {"name": "a", "files": ["lanes/a.json"]}, {"name": "b", "files": ["lanes/b.json"]}]}),
                encoding="utf-8")

            class Board:
                def __init__(self):
                    self.items = [
                        {"task": "unit:a", "state": "completed", "attempt": 1, "evidence": "OK 20",
                         "owner": None, "updated_at": 10.0},
                        {"task": "unit:b", "state": "claimed", "attempt": 1, "evidence": "",
                         "owner": "w2", "updated_at": 1.0},
                        {"task": "integrate", "state": "completed", "attempt": 1, "evidence": "",
                         "owner": None, "updated_at": 1.0},
                    ]
                    self.calls = []

                async def tasks(self, state=None, limit=100):
                    return {"items": [dict(i) for i in self.items], "counts": {}, "total": len(self.items)}

                async def reopen(self, task, reason=""):
                    self.calls.append(task)
                    for item in self.items:
                        if item["task"] == task:
                            item.update(state="open", owner=None)
                    return {"task": task, "state": "open"}

            async def score(task_dir, worktree, cfg, timeout=180.0, command=None):
                if command == "python3 deliver.py":
                    delivered.append(1)
                    return {"exit_code": 0, "timed_out": False, "output_tail": "delivered\n"}
                lane = command.split()[-1]
                return {"exit_code": 0, "timed_out": False,
                        "output_tail": "OK " + (root / "tree" / "lanes" / f"{lane}.json").read_text(
                            encoding="utf-8")}

            def lane_file(lane):
                return root / "tree" / "lanes" / f"{lane}.json"

            def set_state(lane, state, attempt, value=None):
                index = {"a": 0, "b": 1, "integrate": 2}[lane]
                board.items[index].update(state=state, attempt=attempt, updated_at=20.0 + attempt)
                if value is not None:
                    lane_file(lane).write_text(value, encoding="utf-8")

            board, shared, ledger, delivered = Board(), {}, Ledger(root), []
            ticked, go = asyncio.Event(), asyncio.Event()

            async def a_tick(seconds, *args, **kwargs):     # one watchdog tick per `go`
                ticked.set()
                await go.wait()
                go.clear()

            async def next_tick():
                await ticked.wait()
                ticked.clear()
                go.set()

            cfg = {"writer_timeout_secs": 3600, "integrate_reserve_secs": 0, "keep_improving": True,
                   "improve_min_secs": 60, "improve_score_command": "score {unit}",
                   "improve_score_timeout_secs": 10, "deliver_command": "python3 deliver.py",
                   "writers": 3}

            async def run():
                with unittest.mock.patch("asyncio.sleep", a_tick):
                    task = asyncio.create_task(director._emergent_watchdog(
                        board, asyncio.Lock(), root / "task", root / "tree", cfg, score, time.monotonic(),
                        lambda *a, **k: None, ledger, integrate_brief="do the integration", shared=shared))
                    await next_tick()
                    # one unit is claimed, so two workers have nothing: the completed unit goes back now
                    self.assertEqual(board.calls, ["unit:a"])
                    self.assertEqual(delivered, [1])                 # the first kept pass was delivered
                    self.assertEqual(shared["summary"]["reopened"], ["unit:a"])
                    set_state("b", "completed", 1)
                    set_state("a", "completed", 2, "30")
                    await next_tick()
                    self.assertEqual(board.calls, ["unit:a", "unit:b", "unit:a"])   # nothing on the board
                    self.assertEqual(delivered, [1, 1])
                    self.assertEqual(shared["best"], {"unit:a": 30.0, "unit:b": 20.0})
                    set_state("a", "completed", 3, "5")
                    set_state("b", "claimed", 2)
                    await next_tick()
                    self.assertEqual(board.calls, ["unit:a", "unit:b", "unit:a", "unit:a"])
                    self.assertEqual(lane_file("a").read_text(encoding="utf-8"), "30")   # the worse pass is back
                    self.assertEqual(delivered, [1, 1])            # nothing was kept: no delivery
                    self.assertEqual(shared["summary"]["rolled_back"], ["unit:a pass 3 scored 5, below its best 30"])
                    self.assertNotIn("integrate", board.calls)      # the director delivers; no integrate item
                    task.cancel()

            asyncio.run(run())

    @unittest.skipUnless(importlib.util.find_spec("pulsing"), "needs the pulsing package")
    def test_watchdog_does_not_hot_loop_a_unit(self):
        """A unit put back a moment ago is not put back again before `improve_reopen_secs`,
        even when a worker hands it in at once, unchanged."""
        import asyncio
        import time
        import unittest.mock
        from pulsing_core import director
        from pulsing_core.ledger import Ledger

        with tempfile.TemporaryDirectory() as d:
            root = Path(d)

            class Board:
                def __init__(self):
                    self.items = [{"task": "unit:a", "state": "completed", "attempt": 1, "updated_at": 1.0}]
                    self.calls = []

                async def tasks(self, state=None, limit=100):
                    return {"items": [dict(i) for i in self.items], "counts": {}, "total": len(self.items)}

                async def reopen(self, task, reason=""):
                    self.calls.append(task)
                    self.items[0].update(state="open")
                    return {"task": task}

            async def nothing(task_dir, worktree, cfg, timeout=180.0, command=None):
                return {"exit_code": 0, "timed_out": False, "output_tail": ""}

            board, ticked, go = Board(), asyncio.Event(), asyncio.Event()

            async def a_tick(seconds, *args, **kwargs):
                ticked.set()
                await go.wait()
                go.clear()

            async def next_tick():
                await ticked.wait()
                ticked.clear()
                go.set()

            cfg = {"writer_timeout_secs": 3600, "integrate_reserve_secs": 0, "keep_improving": True,
                   "improve_min_secs": 60, "improve_reopen_secs": 120, "writers": 1}

            async def run():
                with unittest.mock.patch("asyncio.sleep", a_tick):
                    task = asyncio.create_task(director._emergent_watchdog(
                        board, asyncio.Lock(), root, root / "tree", cfg, nothing, time.monotonic(),
                        lambda *a, **k: None, Ledger(root)))
                    await next_tick()
                    self.assertEqual(board.calls, ["unit:a"])
                    board.items[0].update(state="completed")          # handed in again at once
                    await next_tick()
                    self.assertEqual(board.calls, ["unit:a"])          # not put back again yet
                    task.cancel()

            asyncio.run(run())

    @unittest.skipUnless(importlib.util.find_spec("pulsing"), "needs the pulsing package")
    def test_watchdog_timer_integrate_without_deliver(self):
        """Without a delivery step, `integrate` is opened on a timer whatever the units' state."""
        import asyncio
        import time
        import unittest.mock
        from pulsing_core import director
        from pulsing_core.ledger import Ledger

        with tempfile.TemporaryDirectory() as d:
            root = Path(d)

            class Board:
                def __init__(self):
                    self.items = [{"task": "unit:a", "state": "claimed", "attempt": 1, "owner": "w1"},
                                  {"task": "unit:b", "state": "claimed", "attempt": 1, "owner": "w2"}]
                    self.calls = []

                async def tasks(self, state=None, limit=100):
                    return {"items": [dict(i) for i in self.items], "counts": {}, "total": len(self.items)}

                async def open(self, task, brief=""):
                    self.calls.append(("open", task))
                    self.items.append({"task": task, "state": "open", "attempt": 0})
                    return {"task": task}

                async def reopen(self, task, reason=""):
                    self.calls.append(("reopen", task))
                    for item in self.items:
                        if item["task"] == task:
                            item.update(state="open", owner=None)
                    return {"task": task}

            async def nothing(task_dir, worktree, cfg, timeout=180.0, command=None):
                return {"exit_code": 0, "timed_out": False, "output_tail": ""}

            board, ticked, go = Board(), asyncio.Event(), asyncio.Event()

            async def a_tick(seconds, *args, **kwargs):
                ticked.set()
                await go.wait()
                go.clear()

            async def next_tick():
                await ticked.wait()
                ticked.clear()
                go.set()

            cfg = {"writer_timeout_secs": 3600, "integrate_reserve_secs": 0, "keep_improving": True,
                   "improve_min_secs": 60, "improve_integrate_secs": 1e-6, "writers": 2}

            async def run():
                with unittest.mock.patch("asyncio.sleep", a_tick):
                    task = asyncio.create_task(director._emergent_watchdog(
                        board, asyncio.Lock(), root, root / "tree", cfg, nothing, time.monotonic(),
                        lambda *a, **k: None, Ledger(root), integrate_brief="do the integration"))
                    await next_tick()
                    self.assertEqual(board.calls, [("open", "integrate")])     # while both units are claimed
                    board.items[2].update(state="claimed", owner="w1")
                    await next_tick()
                    self.assertEqual(board.calls, [("open", "integrate")])     # still being done
                    board.items[2].update(state="completed")
                    await next_tick()
                    self.assertEqual(board.calls, [("open", "integrate"), ("reopen", "integrate")])
                    task.cancel()

            asyncio.run(run())

    @unittest.skipUnless(importlib.util.find_spec("pulsing"), "needs the pulsing package")
    def test_next_turn_letter_carries_the_board(self):
        import asyncio
        import time
        from pulsing_core import director

        class Board:
            def __init__(self, log):
                self.log = log          # the board's record

            async def entries(self, since=0, limit=200, kinds=None):
                found = [e for e in self.log if e["seq"] > since]
                return {"items": found, "last_seq": found[-1]["seq"] if found else since,
                        "total": len(self.log)}

        entries = [
            {"seq": 3, "kind": "CLAIM", "by": "w2", "task": "unit:b", "text": ""},
            {"seq": 4, "kind": "FAIL", "by": "w2", "task": "unit:b",
             "text": "greedy extension stalls at 2500\n(second line)"},
            {"seq": 5, "kind": "FACT", "by": "w3", "task": "unit:a", "text": "lane a holds 2612"},
        ]
        items = [{"task": "unit:a", "state": "open", "attempt": 2, "evidence": "OK edges=2612\nmore"},
                 {"task": "unit:b", "state": "completed", "attempt": 1, "evidence": "OK 2500"}]
        shared = {"round": 1, "best": {"unit:a": 2612.0},
                  "rolled_back": ["unit:a pass 2 scored 2600, below its best 2612"]}
        cfg = {"keep_improving": True}

        async def go():
            deadline = time.monotonic() + 1800
            body, since = await director._next_turn_letter(
                Board(entries), "w1", "/tmp/repo", ["unit:a"], items, "TASK", cfg, shared, 0, False, deadline)
            self.assertIn("# Another pass: the work is complete, make it better", body)
            self.assertIn("`unit:a` (pass 3)", body)
            self.assertIn("minutes of the run are left", body)
            self.assertNotIn("claim only `integrate`", body)
            self.assertIn("# What the board holds", body)
            self.assertIn("- `unit:a`: open, pass 2, best 2612", body)
            self.assertIn('-- "OK edges=2612"', body)
            self.assertIn("Put back by the director", body)
            self.assertIn("- FACT by w3: lane a holds 2612", body)
            self.assertIn("- FAIL by w2: greedy extension stalls at 2500 (second line)", body)
            self.assertIn("left nothing on the board", body)        # w1 wrote nothing since its last letter
            self.assertTrue(body.endswith("# The task\n\nTASK"))
            self.assertEqual(since, 5)
            board = Board(entries + [{"seq": 6, "kind": "FAIL", "by": "w1", "task": "", "text": "mine"}])
            body, since = await director._next_turn_letter(
                board, "w1", "/tmp/repo", ["unit:a"], items, "TASK", cfg, shared, 5, False, deadline)
            self.assertEqual(since, 6)
            self.assertNotIn("left nothing on the board", body)     # it left a note
            self.assertIn("- FAIL by w1: mine", body)
            self.assertNotIn("lane a holds 2612", body)             # nothing repeated from before
            body, _ = await director._next_turn_letter(
                board, "w1", "/tmp/repo", ["unit:a"], items, "TASK", cfg, shared, 6, True, deadline)
            self.assertIn("You replied DONE", body)
            self.assertNotIn("left nothing on the board", body)
            # a unit nobody has worked on yet gets the ordinary continuation letter
            fresh = [{"task": "unit:a", "state": "open", "attempt": 0, "evidence": ""}]
            body, _ = await director._next_turn_letter(
                board, "w1", "/tmp/repo", ["unit:a"], fresh, "TASK", cfg, {}, 6, False, deadline)
            self.assertIn("# Continue: the board is not finished", body)
            self.assertNotIn("reply `DONE` with the board counts", body)
            self.assertNotIn("Another pass", body)
            self.assertNotIn("claim only `integrate`", body)
            self.assertIn("# What the board holds", body)           # the board is shown from the start
            self.assertNotIn(", best ", body)                      # nothing was scored yet
            # and a mix of new and reopened items reads as a first pass
            mixed = fresh + [{"task": "unit:b", "state": "open", "attempt": 2, "evidence": ""}]
            body, _ = await director._next_turn_letter(
                board, "w1", "/tmp/repo", ["unit:a", "unit:b"], mixed, "TASK", cfg, {}, 6, False, deadline)
            self.assertIn("# Continue: the board is not finished", body)

        asyncio.run(go())

    @unittest.skipUnless(importlib.util.find_spec("pulsing"), "needs the pulsing package")
    def test_resident_worker_waits_for_the_next_pass_after_done(self):
        """In a fixed-length run a worker's DONE is a pause: it waits for the next pass and
        takes it with a fresh letter, instead of leaving for the rest of the budget."""
        import asyncio
        import time
        import unittest.mock
        from pulsing_core import director, prompts
        from pulsing_core.budget import Budget, BudgetExhausted

        class Board:
            def __init__(self):
                self.items, self.polls, self.shared = [], 0, {"round": 0}

            async def tasks(self, state=None, limit=100):
                self.polls += 1
                if self.polls == 4:          # the watchdog opens the next pass while the worker waits
                    self.items.append({"task": "unit:a", "state": "open", "attempt": 1})
                    self.shared["round"] = 1
                return {"items": [dict(i) for i in self.items], "counts": {}}

            async def force_release(self, task):
                return {}

            async def entries(self, since=0, limit=200, kinds=None):
                return {"items": [{"seq": 2, "kind": "FAIL", "by": "w2", "task": "", "text": "dead end"}],
                        "last_seq": 2, "total": 2}

        class Mail:
            def __init__(self):
                # letter-1 was answered before the loop first looked (as after a resume)
                self.board, self.sent, self.answered = Board(), [], {"letter-1"}

            async def send(self, role, subject, body, thread_id, key=None):
                self.sent.append((subject, body))
                letter_id = f"letter-{len(self.sent)}"
                return {"id": letter_id,
                        "state": "completed" if letter_id in self.answered else "unread"}

            async def state(self, role, letter_id):
                return "completed" if letter_id in self.answered else "unread"

            async def replies(self, role, thread_id, since=0.0):
                return []

        class Session:
            def __init__(self, mail):
                self.mail = mail
                self.role, self.running, self.ended, self.outcome, self.turns = "w1", True, None, None, 0

            async def run_turn(self, prompt, timeout=None):
                self.turns += 1
                self.mail.answered.add(f"letter-{len(self.mail.sent)}")     # the worker replies at once
                return {"outcome": "replied"}

            async def stop(self):
                self.running = False

            def record(self):
                return {"role": self.role, "turns": self.turns, "outcome": self.outcome}

        class Sessions:
            def __init__(self, mail):
                self.session = Session(mail)

            async def start_resident(self, role, name):
                return self.session

        class Ledger:
            def __init__(self):
                self.ops = []

            def op(self, name, **fields):
                self.ops.append(name)

        mail, ledger = Mail(), Ledger()
        cfg = {"writer_timeout_secs": 600, "keep_improving": True, "poll_secs": 0.05, "edit_tools": False}
        prompts.KEEP_IMPROVING = True
        real_sleep = asyncio.sleep

        async def quick(seconds, *args, **kwargs):
            await real_sleep(0)

        async def go():
            sessions = Sessions(mail)
            with unittest.mock.patch("asyncio.sleep", quick):
                with self.assertRaises(BudgetExhausted):
                    await director._emergent_resident_worker(
                        mail, sessions, cfg, "TASK", None, "/tmp/repo", "", "w1", ("emergent", "first letter"),
                        "thread-1", {"sessions": []}, ledger, Budget(0.2), "emergent", time.monotonic() + 600,
                        None, None, mail.board.shared)
            return sessions.session

        session = asyncio.run(go())
        self.assertGreaterEqual(session.turns, 3)
        subjects = [subject for subject, _ in mail.sent]
        self.assertEqual(subjects[:3], ["emergent", "continue 1", "continue 2"])
        self.assertIn("# Another pass: the work is complete, make it better", mail.sent[1][1])
        self.assertIn("`unit:a` (pass 2)", mail.sent[1][1])
        self.assertIn("- FAIL by w2: dead end", mail.sent[1][1])
        self.assertIn("You replied DONE", mail.sent[1][1])                 # a DONE is answered, not obeyed
        self.assertNotIn("left nothing on the board", mail.sent[1][1])
        self.assertNotIn("You replied DONE", mail.sent[2][1])
        self.assertEqual(ledger.ops.count("respawn"), 0)           # the same session took the next pass

    # ---- v0.1.4: what happens after a worker's app-server dies

    @unittest.skipUnless(importlib.util.find_spec("pulsing"), "needs the pulsing package")
    def test_exit_status_is_read_before_a_death_is_recorded(self):
        """The reader of a resident session waits for the exit status before it reports the
        exit, and the death record says what the status means."""
        import asyncio
        from pulsing_core import sessions

        class Proc:
            def __init__(self, code):
                self.code, self.returncode, self.waits, self.reads = code, None, 0, 0
                self.stdout = self

            async def readline(self):
                await asyncio.sleep(0)
                self.reads += 1
                return b'{"method":"item/completed","params":{}}\n' if self.reads == 1 else b""

            async def wait(self):
                self.waits += 1
                await asyncio.sleep(0)          # the child watcher sets the status a moment later
                self.returncode = self.code
                return self.code

        async def go(code):
            session = sessions.ResidentSession("w1", "emergent-w1", Proc(code), None)
            self.assertEqual((await session.queue.get())["method"], "item/completed")
            self.assertEqual((await session.queue.get())["method"], "__exit__")
            self.assertEqual(session.proc.waits, 1)     # the status was waited for, once
            session.capture_death()
            await session.stop()
            return session.record()

        killed = asyncio.run(go(-9))
        self.assertEqual(killed["exit_code"], -9)
        self.assertEqual(killed["error"], "app-server gone (killed by signal 9 SIGKILL)")
        wrapped = asyncio.run(go(137))                    # bubblewrap reports its child's signal as a shell does
        self.assertEqual(wrapped["exit_code"], 137)
        self.assertEqual(wrapped["error"], "app-server gone (exit code 137 (= 128 + 9: SIGKILL))")
        self.assertEqual(sessions._exit_text(None), "closed its output and did not exit within 5 s")
        self.assertEqual(sessions._exit_text(0), "exit 0")
        self.assertEqual(sessions._exit_text(101), "exit 101")

    @unittest.skipUnless(importlib.util.find_spec("pulsing"), "needs the pulsing package")
    def test_a_dead_session_lets_go_of_what_it_held(self):
        """A claim's token dies with the process that made it. When a session dies the director
        puts its claims back, and the session that replaces it gets a restart letter that says
        what it held -- not the first letter again, with the board still naming the dead one."""
        import asyncio
        import time
        from pulsing_core import director
        from pulsing_core.budget import Budget

        class Board:
            def __init__(self):
                self.items = [{"task": "unit:lane-00", "state": "claimed", "owner": "w1", "attempt": 2}]
                self.released = []

            async def tasks(self, state=None, limit=100):
                return {"items": [dict(i) for i in self.items], "counts": {}}

            async def force_release(self, task):
                self.released.append(task)
                for item in self.items:
                    if item["task"] == task:
                        item["state"] = "open"
                return {}

            async def entries(self, since=0, limit=200, kinds=None):
                return {"items": [{"seq": 3, "kind": "FACT", "by": "w1", "task": "", "text": "greedy reaches 1252"}],
                        "last_seq": 3, "total": 3}

        class Mail:
            def __init__(self, board):
                self.board, self.sent = board, []

            async def send(self, role, subject, body, thread_id, key=None):
                self.sent.append((subject, body))
                return {"id": f"letter-{len(self.sent)}", "state": "unread"}

            async def state(self, role, letter_id):
                return "unread"

            async def replies(self, role, thread_id, since=0.0):
                return []

        class Session:
            def __init__(self):
                self.role, self.running, self.ended, self.outcome = "w1", True, None, None
                self.prompts = []

            async def run_turn(self, prompt, timeout=None):
                self.prompts.append(prompt)
                self.running = False
                return {"outcome": "dead"}

            def capture_death(self):
                self.last_error = "app-server gone (killed by signal 9 SIGKILL)"

            async def interrupt_current(self):
                return None

            async def stop(self):
                self.running = False

            def record(self):
                return {"role": self.role, "outcome": self.outcome, "error": getattr(self, "last_error", None)}

        class Sessions:
            def __init__(self):
                self.made = []

            async def start_resident(self, role, name):
                self.made.append(Session())
                return self.made[-1]

        class Ledger:
            def op(self, name, **fields):
                pass

        mail, sessions, res = Mail(Board()), Sessions(), {"sessions": []}
        cfg = {"writer_timeout_secs": 600, "keep_improving": True, "max_respawns": 1, "poll_secs": 0.2,
               "edit_tools": False}
        outcome = asyncio.run(director._emergent_resident_worker(
            mail, sessions, cfg, "TASK", None, "/tmp/repo", "", "w1", ("emergent", "do the work"),
            "thread-1", res, Ledger(), Budget(600), "emergent", time.monotonic() + 600, None, None, {}))
        self.assertEqual(outcome, "dead")
        self.assertEqual(mail.board.released, ["unit:lane-00"])          # once: it held nothing the second time
        self.assertEqual([subject for subject, _ in mail.sent], ["emergent", "restarted 1"])
        self.assertNotIn("You were restarted", sessions.made[0].prompts[0])
        self.assertIn("# You were restarted", sessions.made[1].prompts[0])
        body = mail.sent[1][1]
        self.assertIn("You held `unit:lane-00` when it died", body)
        self.assertIn("put it back on the list", body)
        self.assertIn("claim it again before you edit anything", body)
        self.assertIn("# Continue: the board is not finished", body)     # the unit was never finished: not "another pass"
        self.assertIn("- `unit:lane-00`", body)
        self.assertIn("`unit:lane-00`: open, pass 2", body)
        self.assertIn("- FACT by w1: greedy reaches 1252", body)         # its own notes from before the death
        self.assertNotIn("left nothing on the board", body)
        self.assertEqual([r["error"] for r in res["sessions"]], ["app-server gone (killed by signal 9 SIGKILL)"] * 2)


if __name__ == "__main__":
    unittest.main()
