"""v0.1.11 tests: native mailbox DM watch + prompt/config."""
import json
import tempfile
import unittest
from pathlib import Path

from pulsing_core import config, prompts, teamspace


class V021Tests(unittest.TestCase):
    def test_config_default(self):
        cfg = config.load(Path("/nonexistent/team.toml"))
        self.assertFalse(cfg["mailbox_dm_watch"])

    def test_prompt_prefers_mail_send(self):
        self.assertIn("mail_send", prompts.TEAMSPACE_NOTE)
        self.assertIn("mailbox", prompts.TEAMSPACE_NOTE)
        # file fallback stays documented
        self.assertIn("pulsing_msg.py", prompts.TEAMSPACE_NOTE)

    def test_read_mail_events(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "mail-events.jsonl"
            lines = [
                {"event": "mailbox.started", "actor": "mail/boxes/w1"},
                {"event": "message.delivered", "actor": "mail/boxes/w2",
                 "message": {"sender": "w1", "recipient": "w2", "subject": "request",
                             "body": "please share your Q12 half"}},
                {"event": "message.delivered", "actor": "mail/boxes/w2",
                 "message": {"sender": "director", "recipient": "w2", "subject": "emergent",
                             "body": "letter from director"}},
                {"event": "message.delivered", "actor": "mail/boxes/w1",
                 "message": {"sender": "w2", "subject": "re: request", "body": "sent"}},
                {"event": "message.delivered", "actor": "mail/boxes/w1",
                 "message": {"sender": "w1", "recipient": "w1", "subject": "self", "body": "x"}},
            ]
            p.write_text("\n".join(json.dumps(x) for x in lines) + "\n", encoding="utf-8")
            msgs, end = teamspace.read_mail_events(p, 0, 100)
            self.assertEqual(end, len(lines))
            # director letters and self-messages are skipped; recipient falls back to actor
            self.assertEqual(len(msgs), 2)
            self.assertEqual((msgs[0]["sender"], msgs[0]["recipient"], msgs[0]["subject"]),
                             ("w1", "w2", "request"))
            self.assertEqual((msgs[1]["sender"], msgs[1]["recipient"], msgs[1]["subject"]),
                             ("w2", "w1", "re: request"))
            # offset advanced: no repeats
            msgs2, end2 = teamspace.read_mail_events(p, end, 100)
            self.assertEqual(msgs2, [])
            self.assertEqual(end2, end)


if __name__ == "__main__":
    unittest.main()
