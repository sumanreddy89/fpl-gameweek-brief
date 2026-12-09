"""Offline test for fpl_replay.py, the research replay. Run: python3 -m unittest discover -s tests

Synthetic players, clubs and manager only."""

import contextlib
import io
import json
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "scripts"))
sys.path.insert(0, os.path.dirname(__file__))
import fpl_replay as replay  # noqa: E402
from test_snapshot import SQUAD_IDS, TEAM, picks, played_scenario  # noqa: E402


class Replay(unittest.TestCase):
    def setUp(self):
        # Player50: a forward with 0.9 xG a match, affordable for any forward in the squad.
        self.s = played_scenario(extra=[(50, 4, 6, 50)], xg={50: 0.9})
        for g in range(1, 10):
            self.s.picks[g] = picks(SQUAD_IDS, bank=20)
        self.s.history["current"] = [{"event": g, "event_transfers": 0, "event_transfers_cost": 0}
                                     for g in range(1, 10)]
        self.s.write()
        self.rows_path = os.path.join(tempfile.mkdtemp(), "rows.json")

    def run_replay(self, *extra):
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
            replay.main(["--data-dir", self.s.dir, "--entries", f"test={TEAM}", "--first-gw", "5",
                         "--horizon", "3", "--rows", self.rows_path, *extra])
        return json.loads(out.getvalue())

    def test_decisions_are_scored_against_nothing_and_the_real_squads(self):
        report = self.run_replay()
        with open(self.rows_path) as f:
            rows = json.load(f)
        self.assertEqual([r["gw"] for r in rows], [5, 6, 7])  # each with 3 finished gameweeks after it
        for r in rows:
            # The manager never changed his squad, so what he really did is doing nothing.
            self.assertEqual(r["real"], {"actual": 0, "hits_cost": 0, "chips": []})
            self.assertEqual(r["real_decision"], {"actual": 0, "hits_cost": 0, "transfers": 0})
            self.assertIn("roll_path", r)
            best = r["best_by_hits"]["0"]
            self.assertGreater(best["pred"], 0)
            self.assertEqual(best["n"], 1)
        group = report["groups"]["test"]
        self.assertEqual((group["decisions"], group["managers"]), (3, 1))
        self.assertEqual(group["against_real_managers"]["real_vs_nothing"]["mean"], 0)
        self.assertIn("by_plan_size", group)
        self.assertEqual(group["against_real_decision"]["real_decision_vs_nothing"]["mean"], 0)
        self.assertTrue(any("in-sample" in n for n in report["notes"]))

    def test_the_report_reads_saved_rows(self):
        self.run_replay()
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            replay.main(["--report", self.rows_path])
        self.assertEqual(json.loads(out.getvalue())["groups"]["test"]["decisions"], 3)


if __name__ == "__main__":
    unittest.main()
