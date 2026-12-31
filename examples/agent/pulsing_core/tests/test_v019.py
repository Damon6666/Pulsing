"""v0.1.9 tests: yield-after-finish + nudge event wake + config/prompt."""
import asyncio
import tempfile
import time
import unittest
from pathlib import Path

from pulsing_core import config, director, prompts


class V019Tests(unittest.TestCase):
    def test_config_defaults(self):
        cfg = config.load(Path("/nonexistent/team.toml"))
        self.assertFalse(cfg["yield_after_finish"])
        self.assertEqual(cfg["yield_check_secs"], 1.5)
        self.assertEqual(cfg["nudge_stagnant_secs"], 0.0)
        self.assertEqual(cfg["nudge_min_secs"], 0.0)
        self.assertEqual(cfg["nudge_gap"], 0.0)

    def test_nudge_prompt(self):
        text = prompts.emergent_nudge("w1", "/repo", ["unit:a"], "unit:a lags by 100")
        self.assertIn("nudge", text.lower())
        self.assertIn("unit:a lags by 100", text)
        self.assertIn("unit:a", text)

    def test_observe_resident_yields_after_finish(self):
        class Session:
            role = "w1"

            def __init__(self):
                self.ev = asyncio.Event()
                self.interrupted = False

            async def run_turn(self, prompt, timeout=None):
                try:
                    await asyncio.wait_for(self.ev.wait(), 5)
                except asyncio.TimeoutError:
                    pass
                return {"outcome": "timeout"}

            async def interrupt_current(self):
                self.interrupted = True
                self.ev.set()

        class Board:
            def __init__(self):
                self.items = [{"task": "unit:a", "state": "claimed", "owner": "w1"}]
                self.calls = 0

            async def tasks(self):
                self.calls += 1
                if self.calls >= 2:
                    self.items = [{"task": "unit:a", "state": "completed", "owner": None}]
                return {"items": [dict(i) for i in self.items]}

        class Mail:
            def __init__(self):
                self.board = Board()

            async def replies(self, *a, **k):
                return []

            async def state(self, *a, **k):
                return "unread"

        class Ledger:
            def op(self, *a, **k):
                pass

            def inbound(self, *a, **k):
                pass

        async def go():
            sess, mail = Session(), Mail()
            out = await director._observe_resident(
                mail, sess, "prompt", "letter-1", "thread-1", 10, {"poll_secs": 0.2},
                Ledger(), shared={}, board_lock=asyncio.Lock(),
                yield_after_finish=True, yield_check_secs=0.01)
            return out, sess.interrupted, mail.board.calls

        out, interrupted, calls = asyncio.run(go())
        self.assertEqual(out, "yielded")
        self.assertTrue(interrupted)
        self.assertGreaterEqual(calls, 2)

    def test_observe_resident_wakes_on_nudge(self):
        class Session:
            role = "w1"

            def __init__(self):
                self.ev = asyncio.Event()
                self.interrupted = False

            async def run_turn(self, prompt, timeout=None):
                try:
                    await asyncio.wait_for(self.ev.wait(), 5)
                except asyncio.TimeoutError:
                    pass
                return {"outcome": "timeout"}

            async def interrupt_current(self):
                self.interrupted = True
                self.ev.set()

        class Board:
            async def tasks(self):
                return {"items": []}

        class Mail:
            def __init__(self):
                self.board = Board()

            async def replies(self, *a, **k):
                return []

            async def state(self, *a, **k):
                return "unread"

        class Ledger:
            def op(self, *a, **k):
                pass

            def inbound(self, *a, **k):
                pass

        async def go():
            sess = Session()
            shared = {"wake": {"w1": ["unit:a lags"]}}
            out = await director._observe_resident(
                Mail(), sess, "prompt", "letter-1", "thread-1", 10, {"poll_secs": 0.2},
                Ledger(), shared=shared, board_lock=asyncio.Lock())
            return out, sess.interrupted

        out, interrupted = asyncio.run(go())
        self.assertEqual(out, "woken")
        self.assertTrue(interrupted)


if __name__ == "__main__":
    unittest.main()
