"""v0.1.13 tests: island pre-focus letters/notes and focus merge."""
import unittest
from pathlib import Path

from pulsing_core import config, director


class V023Tests(unittest.TestCase):
    def test_config_default(self):
        cfg = config.load(Path("/nonexistent/team.toml"))
        self.assertEqual(cfg["island_count"], 1)

    def test_island_of(self):
        self.assertEqual(director._island_of("unit:lane-00", 4), 0)
        self.assertEqual(director._island_of("unit:lane-04", 4), 0)
        self.assertEqual(director._island_of("unit:lane-01", 4), 1)
        self.assertEqual(director._island_of("unit:lane-15", 4), 3)
        self.assertEqual(director._island_of("anything", 4), 0)
        self.assertEqual(director._island_of("unit:lane-15", 1), 0)

    def test_team_state_hides_other_islands_before_focus(self):
        items = [
            {"task": "unit:lane-00", "state": "claimed", "owner": "w1", "attempt": 1},
            {"task": "unit:lane-04", "state": "claimed", "owner": "w3", "attempt": 1},
            {"task": "unit:lane-01", "state": "claimed", "owner": "w2", "attempt": 1},
        ]
        shared = {
            "best": {"unit:lane-00": 100.0, "unit:lane-04": 120.0, "unit:lane-01": 999.0},
            "role_unit": {"w1": "unit:lane-00", "w2": "unit:lane-01", "w3": "unit:lane-04"},
            "explorers": [],
            "archive": [{"score": 999.0, "dir": ".pulsing/archive/x"}],
            "main": {"score": 999.0, "unit": "unit:lane-01"},
        }
        txt = director._team_state(items, shared, role="w1", cfg={"island_count": 4})
        self.assertIn("ISLAND BEST", txt)
        self.assertIn("120", txt)
        self.assertIn("unit:lane-00", txt)
        self.assertIn("unit:lane-04", txt)
        self.assertNotIn("unit:lane-01", txt)
        self.assertNotIn("999", txt)
        self.assertNotIn("Merged main", txt)
        self.assertNotIn("Distinct near-best", txt)
        # after the focus merge the team-wide view returns
        shared2 = dict(shared)
        shared2["focus"] = {"at": 100, "score": 999.0, "source": "unit:lane-01"}
        txt2 = director._team_state(items, shared2, role="w1", cfg={"island_count": 4})
        self.assertIn("TEAM BEST", txt2)
        self.assertIn("unit:lane-01", txt2)
        self.assertIn("Merged main", txt2)
        self.assertIn("Distinct near-best", txt2)

    def test_filter_island_entries(self):
        found = [
            {"kind": "NOTICE", "task": "", "by": "director", "text": "TEAM BEST 999.0"},
            {"kind": "FACT", "task": "unit:lane-04", "by": "w3", "text": "same island"},
            {"kind": "FACT", "task": "unit:lane-01", "by": "w2", "text": "other island"},
            {"kind": "FAIL", "task": "unit:lane-00", "by": "w1", "text": "my own note"},
        ]
        shared = {"role_unit": {"w1": "unit:lane-00"}}
        out = director._filter_island_entries(found, "w1", {"island_count": 4}, shared)
        texts = {e["text"] for e in out}
        self.assertEqual(texts, {"same island", "my own note"})
        shared2 = {"role_unit": {"w1": "unit:lane-00"}, "focus": {"at": 1}}
        out2 = director._filter_island_entries(found, "w1", {"island_count": 4}, shared2)
        self.assertEqual(len(out2), len(found))
        # island mode disabled keeps everything
        out3 = director._filter_island_entries(found, "w1", {"island_count": 1}, shared)
        self.assertEqual(len(out3), len(found))


if __name__ == "__main__":
    unittest.main()
