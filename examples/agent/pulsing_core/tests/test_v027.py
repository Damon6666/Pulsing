"""v0.1.17 tests: task wall prompt/config and tool CI merge helper."""
import tempfile
import unittest
from pathlib import Path

from pulsing_core import config, director, prompts


class V027Tests(unittest.TestCase):
    def test_config_default(self):
        cfg = config.load(Path("/nonexistent/team.toml"))
        self.assertFalse(cfg["tool_ci_merge"])

    def test_prompt_task_wall(self):
        self.assertIn("board_open", prompts.TEAMSPACE_NOTE)
        self.assertIn("tool:<name>", prompts.TEAMSPACE_NOTE)
        self.assertIn(".pulsing/branches/<role>/", prompts.TEAMSPACE_NOTE)
        self.assertIn("research:<name>", prompts.TEAMSPACE_NOTE)

    def test_tool_ci_merge_good_and_bad(self):
        with tempfile.TemporaryDirectory() as d:
            wt = Path(d) / "worktree"
            br = wt / ".pulsing" / "branches" / "w1"
            br.mkdir(parents=True)
            good = br / "good.py"
            good.write_text("def f():\n    return 1\n", encoding="utf-8")
            item = {"task": "tool:good", "owner": "w1",
                    "artifacts": [{"kind": "file", "ref": ".pulsing/branches/w1/good.py"}]}
            cfg = {"shared_tools_dir": ".pulsing/tools"}
            ok, msg, dest = director._ci_tool_from_item(wt, item, cfg)
            self.assertTrue(ok, msg)
            self.assertEqual(dest, ".pulsing/tools/w1_good.py")
            self.assertTrue((wt / dest).is_file())

            bad = br / "bad.py"
            bad.write_text("def f(:\n", encoding="utf-8")
            item2 = {"task": "tool:bad", "owner": "w1",
                     "artifacts": [{"kind": "file", "ref": ".pulsing/branches/w1/bad.py"}]}
            ok2, msg2, _ = director._ci_tool_from_item(wt, item2, cfg)
            self.assertFalse(ok2)
            self.assertIn("syntax", msg2)

            missing = {"task": "tool:x", "owner": "w1", "artifacts": []}
            ok3, msg3, _ = director._ci_tool_from_item(wt, missing, cfg)
            self.assertFalse(ok3)
            self.assertIn("artifact", msg3)

            outside = Path(d) / "evil.py"
            outside.write_text("x = 1\n", encoding="utf-8")
            item4 = {"task": "tool:evil", "owner": "w1",
                     "artifacts": [{"kind": "file", "ref": "../evil.py"}]}
            ok4, msg4, _ = director._ci_tool_from_item(wt, item4, cfg)
            self.assertFalse(ok4)
            self.assertIn("outside", msg4)


if __name__ == "__main__":
    unittest.main()
