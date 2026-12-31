"""v0.1.8 tests: archive of distinct results, turn-checkpoint prompt/config."""
import asyncio
import tempfile
import unittest
from pathlib import Path

from pulsing_core import config, director, prompts


def _run_from_file(tree):
    async def run(name):
        p = tree / "lanes" / (name + ".json")
        try:
            return "OK edges=" + p.read_text(encoding="utf-8")
        except OSError:
            return "INVALID"
    return run


class V018Tests(unittest.TestCase):
    def test_archive_keeps_top_k_distinct_results(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            (root / "tree" / "lanes").mkdir(parents=True)
            for name, value in (("a", "10"), ("b", "20"), ("c", "30"), ("d", "40")):
                (root / "tree" / "lanes" / (name + ".json")).write_text(value, encoding="utf-8")
                (root / "tree" / "lanes" / (name + ".py")).write_text("prog" + name, encoding="utf-8")
            unit_files = {"unit:" + n: ["lanes/%s.json" % n, "lanes/%s.py" % n] for n in "abcd"}
            ratchet = director._Ratchet(root / "tree", unit_files, root / "best",
                                        archive_k=2, archive_skip={".py"})
            run = _run_from_file(root / "tree")
            items = [{"task": "unit:" + n, "state": "completed", "attempt": 1} for n in "abcd"]

            async def go():
                await ratchet.look(items, run)

            asyncio.run(go())
            # top 2 distinct results only: 40 (d) and 30 (c)
            scores = sorted(v["score"] for v in ratchet.archive.values())
            self.assertEqual(scores, [30.0, 40.0])
            adir = root / "tree" / ".pulsing" / "archive"
            self.assertTrue(adir.is_dir())
            self.assertEqual(sorted(p.name for p in adir.iterdir()),
                             sorted(ratchet.archive.keys()))
            for digest in ratchet.archive:
                meta = (adir / digest / "META.txt").read_text(encoding="utf-8")
                self.assertIn("score=", meta)
                # only result files are copied, never the program
                self.assertFalse(list((adir / digest).rglob("*.py")))

            # identical result content from another unit is de-duplicated
            (root / "tree" / "lanes" / "b.json").write_text("40", encoding="utf-8")
            items2 = [{"task": "unit:b", "state": "completed", "attempt": 2}]
            asyncio.run(ratchet.look(items2, run))
            self.assertEqual(len(ratchet.archive), 2)
            self.assertEqual(ratchet.best["unit:b"], 40.0)
            self.assertEqual(sorted(v["score"] for v in ratchet.archive.values()), [30.0, 40.0])

    def test_checkpoint_prompt_and_config(self):
        text = prompts.emergent_checkpoint("w1", "/repo", ["unit:lane-00"])
        self.assertIn("Checkpoint", text)
        self.assertIn("unit:lane-00", text)
        self.assertIn("TEAM BEST", text) or self.assertIn("board", text)
        cfg = config.load(Path("/nonexistent/team.toml"))
        self.assertEqual(cfg["turn_checkpoint_secs"], 0.0)
        self.assertEqual(cfg["archive_k"], 0)
        self.assertIn(".py", cfg["archive_skip_suffixes"])


if __name__ == "__main__":
    unittest.main()
