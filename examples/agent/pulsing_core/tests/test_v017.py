"""v0.1.7 tests: diversity-preserving focus (margin / explorer units), explorer briefs, config."""
import asyncio
import tempfile
import unittest
from pathlib import Path

from pulsing_core import config, director


def _run_from_file(tree):
    async def run(name):
        p = tree / "lanes" / (name + ".json")
        try:
            return "OK edges=" + p.read_text(encoding="utf-8")
        except OSError:
            return "INVALID"
    return run


class V017Tests(unittest.TestCase):
    def test_focus_keep_margin_and_explorer_units(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            (root / "tree" / "lanes").mkdir(parents=True)
            for name, value in (("a", "300"), ("b", "295"), ("c", "250"), ("d", "280")):
                (root / "tree" / "lanes" / (name + ".json")).write_text(value, encoding="utf-8")
                (root / "tree" / "lanes" / (name + ".py")).write_text("prog" + name, encoding="utf-8")
            unit_files = {"unit:" + n: ["lanes/%s.json" % n, "lanes/%s.py" % n] for n in "abcd"}
            ratchet = director._Ratchet(root / "tree", unit_files, root / "best")
            run = _run_from_file(root / "tree")
            items = [{"task": "unit:" + n, "state": "completed", "attempt": 1} for n in "abcd"]

            async def go():
                await ratchet.look(items, run)
                self.assertEqual(ratchet.best,
                                 {"unit:a": 300.0, "unit:b": 295.0, "unit:c": 250.0, "unit:d": 280.0})

            asyncio.run(go())

            cfg = {"focus_keep_margin": 20.0, "explorer_units": "unit:d"}
            top, score, flooded, copied = director._focus_flood(ratchet, root / "tree", cfg)
            self.assertEqual((top, score), ("unit:a", 300.0))
            # b is within the margin (295 >= 300-20), d is an explorer: only c is flooded
            self.assertEqual(flooded, ["unit:c"])
            self.assertEqual(copied, ["lanes/c.json"])
            self.assertEqual((root / "tree" / "lanes" / "c.json").read_text(encoding="utf-8"), "300")
            self.assertEqual((root / "tree" / "lanes" / "b.json").read_text(encoding="utf-8"), "295")
            self.assertEqual((root / "tree" / "lanes" / "d.json").read_text(encoding="utf-8"), "280")
            # programs are never copied
            self.assertEqual((root / "tree" / "lanes" / "c.py").read_text(encoding="utf-8"), "progc")

    def test_explorer_brief_is_added_to_named_units(self):
        opened = []

        class Board:
            async def open(self, task, brief="", by="director"):
                opened.append((task, brief))
                return {"task": task}

        parts = [
            {"name": "a", "files": ["lanes/a.json"], "brief": "own lane a"},
            {"name": "b", "files": ["lanes/b.json"], "brief": "own lane b"},
        ]
        cfg = {"skip_contract": True, "late_integrate": True, "explorer_units": "unit:b"}
        asyncio.run(director._open_emergent_tasks(Board(), parts, cfg))
        texts = dict(opened)
        self.assertIn("EXPLORER", texts["unit:b"])
        self.assertNotIn("EXPLORER", texts["unit:a"])
        self.assertEqual(sorted(texts), ["unit:a", "unit:b"])

    def test_config_loads_v017_keys_and_defaults(self):
        cfg = config.load(Path("/nonexistent/team.toml"))
        self.assertEqual(cfg["focus_keep_margin"], 0.0)
        self.assertEqual(cfg["explorer_units"], "")
        self.assertEqual(cfg["broadcast_min_gain"], 0.0)
        self.assertEqual(cfg["plateau_notice_secs"], 0.0)
        self.assertEqual(cfg["plateau_min_secs"], 0.0)


if __name__ == "__main__":
    unittest.main()
