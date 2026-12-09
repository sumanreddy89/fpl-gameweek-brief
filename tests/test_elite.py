"""Offline tests for fpl_elite.py. Run: python3 -m unittest discover -s tests

All data here is synthetic: invented players on invented clubs and invented managers.
"""

import contextlib
import io
import json
import os
import shutil
import sys
import tempfile
import unittest
from datetime import datetime, timedelta

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "scripts"))
import fpl_elite as elite  # noqa: E402

NOW = "2026-03-05T12:00:00Z"  # after the GW7 deadline, before GW8's
ME = 4242


def picks(ids, captain, vice, chip=None, hit=0, bank=5, triple=False):
    return {"active_chip": chip,
            "entry_history": {"bank": bank, "event_transfers": 2 if hit else 1, "event_transfers_cost": hit},
            "picks": [{"element": pid, "position": n, "is_captain": pid == captain, "is_vice_captain": pid == vice,
                       "multiplier": (3 if triple else 2) if pid == captain else (1 if n <= 11 else 0)}
                      for n, pid in enumerate(ids, 1)]}


class Sample:
    """Three pages of managers: 1001-1050, 1051-1100, 1101-1120."""

    def __init__(self):
        self.dir = tempfile.mkdtemp()
        self.entries = list(range(1001, 1121))
        self.picks = {}
        for i, entry in enumerate(self.entries):
            # Everyone owns players 1-15; three in four captain player 9; one in ten plays Bench Boost.
            squad = list(range(1, 16))
            if i % 2:
                squad[14] = 20  # half swap player 15 for player 20
            self.picks[entry] = picks(squad, captain=9 if i % 4 else 10, vice=10,
                                      chip="bboost" if i % 10 == 0 else None, hit=4 if i % 5 == 0 else 0)
        self.picks[ME] = picks([1, 2, 3, 4, 5, 6, 7, 8, 30, 10, 11, 12, 13, 14, 31], captain=10, vice=11)
        self.missing = set()

    def write(self):
        boot = {"elements": [{"id": pid, "web_name": f"P{pid}", "element_type": 1 if pid < 3 else 3, "team": 1}
                             for pid in list(range(1, 21)) + [30, 31]],
                # Weekly deadlines: GW7 on 2 March, GW8 on 9 March.
                "events": [{"id": g, "deadline_time": (datetime(2026, 1, 19, 11) + timedelta(weeks=g - 1))
                            .strftime("%Y-%m-%dT%H:%M:%SZ")} for g in range(1, 10)]}
        files = {"bootstrap-static": boot}
        for page, start in enumerate(range(0, len(self.entries), 50), 1):
            chunk = self.entries[start:start + 50]
            files[f"leagues-classic_314_standings_page_standings_{page}"] = {"standings": {
                "has_next": start + 50 < len(self.entries), "results": [{"entry": e} for e in chunk]}}
        for entry, data in self.picks.items():
            if entry not in self.missing:
                files[f"entry_{entry}_event_7_picks"] = data
        for name, data in files.items():
            with open(os.path.join(self.dir, name + ".json"), "w", encoding="utf-8") as f:
                json.dump(data, f)

    def run(self, *extra):
        self.write()
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            elite.main(["--data-dir", self.dir, "--now", NOW, *extra])
        return json.loads(out.getvalue())


class Elite(unittest.TestCase):
    def setUp(self):
        self.s = Sample()
        self.addCleanup(shutil.rmtree, self.s.dir, True)

    def test_last_locked_gameweek_and_sample_size_across_pages(self):
        out = self.s.run("--top", "100")
        self.assertEqual(out["gameweek"], 7)
        self.assertEqual(out["managers"], 100)

    def test_ownership_captaincy_and_effective_ownership(self):
        out = self.s.run("--top", "100")
        rows = {r["player"]: r for r in out["ownership"]}
        self.assertEqual(rows["P9"]["owned_pct"], 100.0)
        self.assertEqual(rows["P9"]["captain_pct"], 75.0)
        self.assertEqual(rows["P9"]["effective_ownership_pct"], 175.0)  # 100 starts + 75 armbands
        self.assertEqual(rows["P20"]["owned_pct"], 50.0)
        self.assertEqual(rows["P20"]["started_pct"], 0.0)  # bench
        self.assertEqual(out["captains"][0], {"player": "P9", "captain_pct": 75.0})

    def test_chips_and_hits(self):
        out = self.s.run("--top", "100")
        self.assertEqual(out["chips"], {"Bench Boost": {"managers": 10, "pct": 10.0}})
        self.assertEqual(out["took_a_hit_pct"], 20.0)

    def test_average_points_after_hits(self):
        for i, entry in enumerate(self.s.entries):
            self.s.picks[entry]["entry_history"]["points"] = 60 if i % 2 else 40
        out = self.s.run("--top", "100")
        # 50 at 60 and 50 at 40, less 20 hits of 4 points across the 100.
        self.assertEqual(out["average_points"], 50 - 0.8)
        self.assertFalse(out["gameweek_finished"])

    def test_comparison_with_a_manager(self):
        out = self.s.run("--top", "100", "--team-id", str(ME))
        you = out["you"]
        self.assertEqual([p["player"] for p in you["they_own_you_dont"]], ["P9", "P15", "P20"])
        self.assertEqual([p["player"] for p in you["your_rare_picks"]], ["P30", "P31"])
        self.assertEqual(you["your_captain"], {"player": "P10", "their_captain_pct": 25.0})
        self.assertIn("75% of the top 100 captained P9.", out["highlights"])
        self.assertTrue(any(h.startswith("Most of them own P9") for h in out["highlights"]))

    def test_a_chip_most_of_them_played_is_a_highlight(self):
        for entry in self.s.entries[:40]:
            self.s.picks[entry]["active_chip"] = "3xc"
        out = self.s.run("--top", "100")
        self.assertIn("40% of them played Triple Captain.", out["highlights"])

    def test_free_hit_squads_are_left_out_of_the_comparison(self):
        # 60 of the 100 play a Free Hit with player 30 instead of player 9.
        for entry in self.s.entries[:60]:
            data = self.s.picks[entry]
            data["active_chip"] = "freehit"
            for p in data["picks"]:
                if p["element"] == 9:
                    p["element"] = 30
        out = self.s.run("--top", "100", "--team-id", str(ME))
        self.assertIn("P9", [p["player"] for p in out["you"]["they_own_you_dont"]])  # all 40 kept squads
        # Only the Free Hit squads had player 30, so among squads they keep he's still a rare pick.
        self.assertIn("P30", [p["player"] for p in out["you"]["your_rare_picks"]])
        self.assertEqual(out["you"]["compared_with"], "40 squads they keep (Free Hit squads left out)")

    def test_missing_picks_are_a_gap_not_a_crash(self):
        self.s.missing = {1001, 1002}
        out = self.s.run("--top", "50")
        self.assertEqual(out["managers"], 48)
        self.assertIn("2 of the sampled managers", out["data_gaps"][0])

    def test_short_league_is_reported(self):
        out = self.s.run("--top", "500")
        self.assertEqual(out["managers"], 120)
        self.assertIn("only 120", " ".join(out["data_gaps"]))

    def test_before_any_deadline(self):
        with self.assertRaisesRegex(SystemExit, "No deadline"):
            self.s.run("--now", "2026-01-01T00:00:00Z")


if __name__ == "__main__":
    unittest.main()
