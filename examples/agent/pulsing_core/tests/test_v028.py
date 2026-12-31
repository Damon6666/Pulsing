"""v0.1.18 tests: mailbox PR/CI, CAS, isolated CI copy."""
import asyncio
import json
import tempfile
import unittest
from pathlib import Path

from pulsing_core import config, director, prompts, teamspace


class V028Tests(unittest.TestCase):
    def test_config_defaults(self):
        cfg = config.load(Path("/nonexistent/team.toml"))
        self.assertFalse(cfg["mailbox_pr_ci"])
        self.assertEqual(cfg["pr_ci_command"], "")
        self.assertGreater(cfg["pr_ci_timeout_secs"], 0)

    def test_prompt_mentions_verifier(self):
        self.assertIn("verifier", prompts.TEAMSPACE_NOTE)
        self.assertIn("proposal:result", prompts.TEAMSPACE_NOTE)
        self.assertIn(".pulsing/objects/", prompts.TEAMSPACE_NOTE)

    def test_read_pr_events(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "mail-events.jsonl"
            lines = [
                {"event": "message.delivered", "message": {"sender": "director", "recipient": "w1", "subject": "letter", "body": "x"}},
                {"event": "message.delivered", "message": {"sender": "w2", "recipient": "verifier", "subject": "proposal:result", "body": "{}", "thread_id": "t", "id": "m1"}},
                {"event": "message.delivered", "message": {"sender": "w3", "recipient": "w2", "subject": "request", "body": "y"}},
            ]
            p.write_text("\n".join(json.dumps(x) for x in lines) + "\n", encoding="utf-8")
            msgs, end = teamspace.read_pr_events(p, 0, 10)
            self.assertEqual(end, 3)
            self.assertEqual(len(msgs), 1)
            self.assertEqual((msgs[0]["sender"], msgs[0]["thread_id"], msgs[0]["message_id"]), ("w2", "t", "m1"))

    def test_cas_and_parse(self):
        with tempfile.TemporaryDirectory() as d:
            wt = Path(d)
            sha, rel = director._pr_put_object(wt, b"hello")
            self.assertEqual(rel, ".pulsing/objects/" + sha)
            self.assertEqual((wt / rel).read_bytes(), b"hello")
            self.assertEqual(director._pr_parse_body('{"kind":"tool"}'), {"kind": "tool"})
            self.assertEqual(director._pr_parse_body('prefix {"kind":"result"} suffix'), {"kind": "result"})

    def test_ci_copy_isolated(self):
        with tempfile.TemporaryDirectory() as d:
            wt = Path(d) / "wt"
            (wt / "lanes").mkdir(parents=True)
            (wt / "check.sh").write_text(
                "#!/bin/bash\npython3 -c \"import json,sys; d=json.load(open('lanes/lane-00.json')); sys.exit(0 if len(d['actions'])>=2 else 1)\"\n",
                encoding="utf-8")
            good = b'{"actions": [0, 1]}'
            bad = b'{"actions": [0]}'
            ok, tail = asyncio.run(director._pr_ci_run(wt, {"pr_ci_timeout_secs": 20}, {"lanes/lane-00.json": good}, "bash check.sh"))
            self.assertTrue(ok, tail)
            # shared worktree must not have been modified
            self.assertFalse((wt / "lanes" / "lane-00.json").exists())
            ok2, _ = asyncio.run(director._pr_ci_run(wt, {"pr_ci_timeout_secs": 20}, {"lanes/lane-00.json": bad}, "bash check.sh"))
            self.assertFalse(ok2)

    def test_handle_proposal_merges_and_rejects(self):
        with tempfile.TemporaryDirectory() as d:
            wt = Path(d) / "wt"
            br = wt / ".pulsing" / "branches" / "w1"
            (wt / "lanes").mkdir(parents=True)
            br.mkdir(parents=True)
            (wt / "check.sh").write_text(
                "#!/bin/bash\npython3 -c \"import json,sys; d=json.load(open('lanes/lane-00.json')); sys.exit(0 if len(d['actions'])>=2 else 1)\"\n",
                encoding="utf-8")
            (br / "cand.json").write_text('{"actions": [0, 1]}', encoding="utf-8")
            (br / "bad.json").write_text('{"actions": [0]}', encoding="utf-8")
            cfg = {"mailbox_pr_ci": True, "pr_ci_command": "bash check.sh", "pr_ci_timeout_secs": 20}
            msg = {"sender": "w1", "thread_id": "t1", "message_id": "m1",
                   "body": json.dumps({"kind": "result", "target": "lanes/lane-00.json",
                                       "file": ".pulsing/branches/w1/cand.json"})}
            status, detail = asyncio.run(director._pr_handle_proposal(wt, cfg, None, {}, None, None, msg))
            self.assertEqual(status, "merged", detail)
            self.assertEqual((wt / "lanes" / "lane-00.json").read_text(encoding="utf-8"), '{"actions": [0, 1]}')
            self.assertTrue(list((wt / ".pulsing" / "objects").glob("*")))
            self.assertTrue(list((wt / ".pulsing" / "pr").glob("*.json")))
            msg2 = {"sender": "w1", "thread_id": "t1", "message_id": "m2",
                    "body": json.dumps({"kind": "result", "target": "lanes/lane-00.json",
                                        "file": ".pulsing/branches/w1/bad.json"})}
            status2, detail2 = asyncio.run(director._pr_handle_proposal(wt, cfg, None, {}, None, None, msg2))
            self.assertEqual(status2, "rejected")
            self.assertIn("CI failed", detail2)
            self.assertEqual((wt / "lanes" / "lane-00.json").read_text(encoding="utf-8"), '{"actions": [0, 1]}')


if __name__ == "__main__":
    unittest.main()
