"""v0.1.6 tests: live scoring (look_live) and the focus switch (flood)."""
import asyncio
import json
import tempfile
import unittest
from pathlib import Path

from pulsing_core import director


def _run_from_file(tree):
    async def run(name):
        p = tree / "lanes" / (name + ".json")
        try:
            return "OK edges=" + p.read_text(encoding="utf-8")
        except OSError:
            return "INVALID"
    return run


class V016Tests(unittest.TestCase):
    def test_look_live_keeps_better_and_rollback_stays_pass_end(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            (root / "tree" / "lanes").mkdir(parents=True)
            unit = root / "tree" / "lanes" / "a.json"
            unit.write_text("20", encoding="utf-8")
            ratchet = director._Ratchet(root / "tree", {"unit:a": ["lanes/a.json"]}, root / "best")
            run = _run_from_file(root / "tree")

            async def go():
                rows = await ratchet.look_live(run, {"unit:a": 1})
                self.assertEqual([r["action"] for r in rows], ["live_baseline"])
                self.assertEqual(ratchet.best, {"unit:a": 20.0})
                # same files: not scored again
                self.assertEqual(await ratchet.look_live(run, {"unit:a": 1}), [])

                unit.write_text("300", encoding="utf-8")
                rows = await ratchet.look_live(run, {"unit:a": 1})
                self.assertEqual([r["action"] for r in rows], ["live_keep"])
                self.assertEqual(ratchet.best, {"unit:a": 300.0})
                self.assertEqual((root / "best" / "unit:a" / "lanes" / "a.json").read_text(encoding="utf-8"), "300")

                # an intermediate worse state is ignored by the live look (no rollback, no row)
                unit.write_text("5", encoding="utf-8")
                self.assertEqual(await ratchet.look_live(run, {"unit:a": 1}), [])
                self.assertEqual(unit.read_text(encoding="utf-8"), "5")
                self.assertEqual(ratchet.best, {"unit:a": 300.0})

                # ... and put back when the pass ends
                items = [{"task": "unit:a", "state": "completed", "attempt": 1}]
                rows = await ratchet.look(items, run)
                self.assertEqual([r["action"] for r in rows], ["rollback"])
                self.assertEqual(unit.read_text(encoding="utf-8"), "300")

                # a pass whose best was raised live during the pass is not a no-gain pass
                unit.write_text("400", encoding="utf-8")
                rows = await ratchet.look_live(run, {"unit:a": 2})
                self.assertEqual([r["action"] for r in rows], ["live_keep"])
                items = [{"task": "unit:a", "state": "completed", "attempt": 2}]
                rows = await ratchet.look(items, run)
                self.assertEqual([r["action"] for r in rows], ["same"])
                self.assertTrue(rows[0].get("raised"))

                # a pass that reached the same score from scratch is a no-gain pass
                items = [{"task": "unit:a", "state": "completed", "attempt": 3}]
                rows = await ratchet.look(items, run)
                self.assertEqual([r["action"] for r in rows], ["same"])
                self.assertFalse(rows[0].get("raised"))

            asyncio.run(go())

    def test_focus_flood_copies_the_result_not_the_program(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            (root / "tree" / "lanes").mkdir(parents=True)
            for name, value, prog in (("a", "300", "progA"), ("b", "10", "progB")):
                (root / "tree" / "lanes" / (name + ".json")).write_text(value, encoding="utf-8")
                (root / "tree" / "lanes" / (name + ".py")).write_text(prog, encoding="utf-8")
            unit_files = {"unit:a": ["lanes/a.json", "lanes/a.py"],
                          "unit:b": ["lanes/b.json", "lanes/b.py"]}
            ratchet = director._Ratchet(root / "tree", unit_files, root / "best")
            run = _run_from_file(root / "tree")
            items = [{"task": "unit:a", "state": "completed", "attempt": 1},
                     {"task": "unit:b", "state": "completed", "attempt": 1}]

            async def go():
                await ratchet.look(items, run)
                self.assertEqual(ratchet.best, {"unit:a": 300.0, "unit:b": 10.0})

            asyncio.run(go())

            top, score, flooded, copied = director._focus_flood(ratchet, root / "tree", {})
            self.assertEqual((top, score), ("unit:a", 300.0))
            self.assertEqual(flooded, ["unit:b"])
            self.assertEqual(copied, ["lanes/b.json"])
            self.assertEqual((root / "tree" / "lanes" / "b.json").read_text(encoding="utf-8"), "300")
            self.assertEqual((root / "tree" / "lanes" / "b.py").read_text(encoding="utf-8"), "progB")

            # an explorer unit keeps its own files
            (root / "tree" / "lanes" / "b.json").write_text("10", encoding="utf-8")
            top, score, flooded, copied = director._focus_flood(
                ratchet, root / "tree", {"focus_explorers": 1})
            self.assertEqual(flooded, [])
            self.assertEqual((root / "tree" / "lanes" / "b.json").read_text(encoding="utf-8"), "10")


if __name__ == "__main__":
    unittest.main()
