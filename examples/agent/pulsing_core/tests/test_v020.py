"""v0.1.10 tests: team space (main/pull, tools, messages) + archive programs + config/prompt."""
import asyncio
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from pulsing_core import config, director, prompts, teamspace


def _run_from_file(tree):
    async def run(name):
        p = tree / "lanes" / (name + ".json")
        try:
            return "OK edges=" + p.read_text(encoding="utf-8")
        except OSError:
            return "INVALID"
    return run


class V020Tests(unittest.TestCase):
    def test_config_defaults(self):
        cfg = config.load(Path("/nonexistent/team.toml"))
        self.assertFalse(cfg["teamspace"])
        self.assertEqual(cfg["shared_tools_dir"], ".pulsing/tools")
        self.assertFalse(cfg["archive_include_programs"])
        self.assertEqual(cfg["plateau_nudge_secs"], 0.0)
        self.assertEqual(cfg["publish_nudge_secs"], 0.0)

    def test_teamspace_setup_main_pull_and_msg(self):
        with tempfile.TemporaryDirectory() as d:
            base = Path(d)
            root = base / "tree"
            keep = base / "keep"
            (root / "lanes").mkdir(parents=True)
            (keep / "unit:lane-00" / "lanes").mkdir(parents=True)
            for n in ("00", "01"):
                (root / "lanes" / ("lane-%s.json" % n)).write_text("1", encoding="utf-8")
                (root / "lanes" / ("lane-%s.py" % n)).write_text("# prog %s" % n, encoding="utf-8")
            unit_files = {"unit:lane-00": ["lanes/lane-00.json", "lanes/lane-00.py"],
                          "unit:lane-01": ["lanes/lane-01.json", "lanes/lane-01.py"]}
            teamspace.setup_workspace(root, ["w1", "w2"], unit_files)
            for rel in (".pulsing/bin/pulsing_main.py", ".pulsing/bin/pulsing_msg.py",
                        ".pulsing/tools/README.md", ".pulsing/branches/w1", ".pulsing/branches/w2",
                        ".pulsing/units.json"):
                self.assertTrue((root / rel).exists(), rel)

            # a kept best copy -> update_main snapshots it
            (keep / "unit:lane-00" / "lanes" / "lane-00.json").write_text("777", encoding="utf-8")
            (keep / "unit:lane-00" / "lanes" / "lane-00.py").write_text("# best prog", encoding="utf-8")
            man = teamspace.update_main(root, "unit:lane-00", 777.0, unit_files, keep)
            self.assertEqual(man["score"], 777.0)
            self.assertEqual((root / ".pulsing/main/files/lanes/lane-00.json").read_text(encoding="utf-8"), "777")

            # worker pulls main into another unit: result copied, program stays its own
            proc = subprocess.run(
                [sys.executable, str(root / ".pulsing/bin/pulsing_main.py"), "pull", "lane-01", "--as", "w2"],
                cwd=str(root), capture_output=True, text=True)
            self.assertEqual(proc.returncode, 0, proc.stderr)
            self.assertEqual((root / "lanes/lane-01.json").read_text(encoding="utf-8"), "777")
            self.assertEqual((root / "lanes/lane-01.py").read_text(encoding="utf-8"), "# prog 01")
            ev = (root / ".pulsing/events.jsonl").read_text(encoding="utf-8")
            self.assertIn('"kind": "pull"', ev)

            # with --program the best program is copied too
            proc = subprocess.run(
                [sys.executable, str(root / ".pulsing/bin/pulsing_main.py"), "pull", "lane-01",
                 "--as", "w2", "--program"],
                cwd=str(root), capture_output=True, text=True)
            self.assertEqual(proc.returncode, 0, proc.stderr)
            self.assertEqual((root / "lanes/lane-01.py").read_text(encoding="utf-8"), "# best prog")

            # worker-to-worker message
            proc = subprocess.run(
                [sys.executable, str(root / ".pulsing/bin/pulsing_msg.py"), "w1", "w2",
                 "please share your Q12 half"],
                cwd=str(root), capture_output=True, text=True)
            self.assertEqual(proc.returncode, 0, proc.stderr)
            msgs = (root / ".pulsing/msgs/w2.jsonl").read_text(encoding="utf-8").strip().splitlines()
            rec = json.loads(msgs[0])
            self.assertEqual((rec["from"], rec["to"], rec["text"]),
                             ("w1", "w2", "please share your Q12 half"))

    def test_archive_include_programs(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            (root / "tree" / "lanes").mkdir(parents=True)
            (root / "tree" / "lanes" / "a.json").write_text("300", encoding="utf-8")
            (root / "tree" / "lanes" / "a.py").write_text("progA", encoding="utf-8")
            ratchet = director._Ratchet(root / "tree", {"unit:a": ["lanes/a.json", "lanes/a.py"]},
                                        root / "best", archive_k=1, archive_skip={".py"},
                                        archive_include_programs=True)
            run = _run_from_file(root / "tree")
            asyncio.run(ratchet.look([{"task": "unit:a", "state": "completed", "attempt": 1}], run))
            self.assertEqual(len(ratchet.archive), 1)
            digest = next(iter(ratchet.archive))
            adir = root / "tree" / ".pulsing" / "archive" / digest
            self.assertTrue((adir / "lanes/a.json").is_file())
            self.assertTrue((adir / "lanes/a.py").is_file())     # program archived too
            self.assertEqual((adir / "lanes/a.py").read_text(encoding="utf-8"), "progA")

    def test_prompt_and_team_state(self):
        self.assertIn("pulsing_main.py", prompts.TEAMSPACE_NOTE)
        self.assertIn("pulsing_msg.py", prompts.TEAMSPACE_NOTE)
        text = director._team_state(
            [{"task": "unit:a", "state": "claimed", "attempt": 1}],
            {"best": {"unit:a": 5.0}, "main": {"score": 5.0, "unit": "unit:a"},
             "tools": ["w2_beam.py"]})
        self.assertIn("Merged main", text)
        self.assertIn("w2_beam.py", text)


if __name__ == "__main__":
    unittest.main()
