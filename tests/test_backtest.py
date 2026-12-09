"""Offline tests for fpl_backtest.py. Run: python3 -m unittest discover -s tests

All data here is synthetic: invented players on invented clubs.
"""

import contextlib
import copy
import io
import json
import os
import shutil
import sys
import tempfile
import unittest
from datetime import datetime, timedelta

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "scripts"))
import fpl_backtest as bt  # noqa: E402
import fpl_snapshot as snap  # noqa: E402

START = datetime(2026, 8, 15, 15, 0)
GWS = 8


def kickoff(gw, extra_days=0):
    return (START + timedelta(days=7 * (gw - 1) + extra_days)).strftime("%Y-%m-%dT%H:%M:%SZ")


def make_data(points, minutes=None, fixtures=None):
    """bootstrap, fixtures and live files for players whose points per gameweek are given.

    points: {pid: {gw: points}}. Players 1-2 play for club 1, 3 for club 2, 4 for club 3.
    Every gameweek club 1 hosts club 2 and club 3 hosts club 4, unless fixtures is given."""
    minutes = minutes or {}
    clubs = {1: 1, 2: 1, 3: 2, 4: 3}
    kinds = {1: 3, 2: 2, 3: 4, 4: 1}
    boot = {
        "teams": [{"id": t, "short_name": f"C{t}"} for t in range(1, 5)],
        "elements": [{"id": pid, "web_name": f"P{pid}", "team": clubs[pid], "element_type": kinds[pid]}
                     for pid in points],
        "events": [{"id": gw, "deadline_time": kickoff(gw, -1), "finished": gw <= GWS,
                    "data_checked": True} for gw in range(1, GWS + 3)],
    }
    if fixtures is None:
        fixtures = []
        for gw in range(1, GWS + 3):
            fixtures += [
                {"id": gw * 10 + 1, "event": gw, "team_h": 1, "team_a": 2, "kickoff_time": kickoff(gw),
                 "team_h_difficulty": 2, "team_a_difficulty": 4},
                {"id": gw * 10 + 2, "event": gw, "team_h": 3, "team_a": 4, "kickoff_time": kickoff(gw),
                 "team_h_difficulty": 3, "team_a_difficulty": 3},
            ]
    live = {}
    for gw in range(1, GWS + 1):
        rows = []
        for pid, by_gw in points.items():
            team = clubs[pid]
            games = [f for f in fixtures if f["event"] == gw and team in (f["team_h"], f["team_a"])]
            pts = by_gw.get(gw, 0)
            mins = minutes.get(pid, {}).get(gw, 90 if gw in by_gw else 0)
            explain = [{"fixture": f["id"], "stats": [
                {"identifier": "minutes", "value": mins, "points": pts / len(games), "points_modification": 0}]}
                for f in games if mins]
            rows.append({"id": pid, "stats": {"minutes": mins * len(games), "total_points": pts},
                         "explain": explain})
        live[gw] = {"elements": rows}
    return boot, fixtures, live


def season(points, **kw):
    return bt.Season(*make_data(points, **kw))


class NoPeeking(unittest.TestCase):
    def test_predictions_ignore_the_gameweek_being_predicted_and_later(self):
        points = {1: {gw: gw % 4 + 1 for gw in range(1, GWS + 1)}, 3: {gw: 2 for gw in range(1, GWS + 1)}}
        boot, fixtures, live = make_data(points)
        before = bt.Season(boot, fixtures, live)
        changed = copy.deepcopy(live)
        for gw in (6, 7, 8):
            for row in changed[gw]["elements"]:
                row["stats"]["total_points"] = 25
                for part in row["explain"]:
                    part["stats"][0]["points"] = 25
        after = bt.Season(boot, fixtures, changed)
        for name, model in bt.MODELS.items():
            for target in (6, 7, 8):
                self.assertEqual(model(before, 1, 5, target), model(after, 1, 5, target), name)


class Form(unittest.TestCase):
    def test_points_per_club_match_over_30_days_with_a_missed_match_as_zero(self):
        # GW8 deadline is 2026-10-02; the 30 days before it hold GW4-7 (kick-offs 5 Sep to 26 Sep).
        s = season({1: {1: 15, 2: 15, 3: 15, 4: 6, 5: 2, 7: 4}})
        self.assertEqual(s.form(1, 7, s.deadlines[8]), 3.0)  # (6 + 2 + 0 + 4) / 4

    def test_a_later_gameweek_is_not_counted_even_inside_the_window(self):
        s = season({1: {gw: 3 for gw in range(1, GWS + 1)}})
        self.assertEqual(s.form(1, 5, s.deadlines[8]), 3.0)  # GW6-7 are ignored, not counted as 0

    def test_points_per_game_counts_only_appearances(self):
        s = season({1: {1: 6, 3: 2}})
        self.assertEqual(s.points_per_game(1, 4), 4.0)


class Baselines(unittest.TestCase):
    def test_last_gameweeks_counts_a_missed_match_as_zero_but_appearances_skips_it(self):
        s = season({1: {1: 9, 2: 8, 4: 4, 5: 2}})
        self.assertEqual(bt.predict_last_gameweeks(s, 1, 5, 6), 3.5)  # (8 + 0 + 4 + 2) / 4
        self.assertEqual(bt.predict_last_appearances(s, 1, 5, 6), 5.75)  # (9 + 8 + 4 + 2) / 4

    def test_blank_predicts_zero_and_double_counts_both_matches(self):
        boot, fixtures, live = make_data({1: {gw: 3 for gw in range(1, GWS + 1)}})
        fixtures = [f for f in fixtures if not (f["event"] == 6 and f["team_h"] == 1)]
        fixtures.append({"id": 99, "event": 7, "team_h": 2, "team_a": 1, "kickoff_time": kickoff(7, 3),
                         "team_h_difficulty": 3, "team_a_difficulty": 3})
        s = bt.Season(boot, fixtures, live)
        for name, model in {**bt.MODELS, **bt.REFERENCE}.items():
            self.assertEqual(model(s, 1, 5, 6), 0.0, name)
        self.assertEqual(bt.predict_last_gameweeks(s, 1, 5, 7), 6.0)
        self.assertEqual(bt.predict_constant(s, 1, 5, 7), 4.0)


class Heuristic(unittest.TestCase):
    def test_next_week_is_form_and_later_weeks_use_the_snapshot_formula(self):
        s = season({1: {gw: 4 for gw in range(1, GWS + 1)}})
        self.assertEqual(bt.predict_heuristic(s, 1, 5, 6), 4.0)  # ep_next = form
        # (form 4 + points per game 4) / 2, full minutes, home difficulty 2 -> x1.1
        expected = snap.projected_points({"ep_next": 0, "form": 4.0, "points_per_game": 4.0,
                                          "minutes": 450, "team": 1}, [6, 7], s.fixtures, 5)
        self.assertEqual(bt.predict_heuristic(s, 1, 5, 7), expected)
        self.assertAlmostEqual(expected, 4.4)


class Scoring(unittest.TestCase):
    def test_rank_correlation(self):
        self.assertEqual(bt.rank_correlation([1, 2, 3, 4], [10, 20, 30, 40]), 1.0)
        self.assertEqual(bt.rank_correlation([1, 2, 3, 4], [40, 30, 20, 10]), -1.0)
        self.assertIsNone(bt.rank_correlation([1, 1, 1], [1, 2, 3]))  # predicts no order

    def test_ties_share_a_rank(self):
        self.assertEqual(bt.ranks([5, 1, 5, 3]), [3.5, 1.0, 3.5, 2.0])

    def test_summary(self):
        self.assertEqual(bt.summarise([(3, 1), (1, 3)]), {"mae": 2.0, "rmse": 2.0, "bias": 0.0})

    def test_only_regular_players_are_scored(self):
        # Player 2 played once in the last 4 gameweeks before each prediction: never scored.
        s = season({1: {gw: 2 for gw in range(1, GWS + 1)}, 2: {1: 2, 5: 2}})
        self.assertTrue(s.is_regular(1, 4))
        self.assertFalse(s.is_regular(2, 5))
        report, counts, _ = bt.backtest(s, horizon=2)
        self.assertEqual(counts, {"1": 4, "2": 3})  # player 1 only, GW5-8 and GW6-8
        self.assertEqual(report["last_4_gameweeks"]["by_weeks_ahead"]["1"]["mae"], 0.0)


class SolverConstants(unittest.TestCase):
    def test_suggestions_follow_the_buckets(self):
        buckets = [{"from": 0, "right_pct": 52, "beat_4_pct": 40}, {"from": 4, "right_pct": 61, "beat_4_pct": 48},
                   {"from": 8, "right_pct": 58, "beat_4_pct": 60}, {"from": 12, "right_pct": 80, "beat_4_pct": 70}]
        out = bt.solver_constants(0.75, buckets)
        self.assertEqual(out["suggested_today"]["noise_floor"], 9.0)  # 58% at 8-12 breaks the run
        self.assertEqual(out["suggested_today"]["hit_margin_per_hit"], 5.0)  # 12 x 0.75 - 4
        self.assertEqual(out["in_use"]["factor"], bt.solver.ADJUSTMENT)


class PlanTest(unittest.TestCase):
    def test_best_plan_takes_the_largest_gains_with_distinct_players(self):
        pred = {"o1": 1, "o2": 2, "i1": 9, "i2": 5, "g": 0, "gi": 3}
        squad = {"MID": ["o1", "o2"], "GK": ["g"]}
        pool = {"MID": ["i1", "i2"], "GK": ["gi"]}
        self.assertEqual(bt.best_plan(squad, pool, pred, 1), [("o1", "i1")])
        # o2 -> i1 (7) is next, but i1 is taken; the two swaps left gain 3 each.
        two = bt.best_plan(squad, pool, pred, 2)
        self.assertEqual(two[0], ("o1", "i1"))
        self.assertEqual(sum(pred[i] - pred[o] for o, i in two), 11)
        self.assertIsNone(bt.best_plan(squad, {"MID": []}, pred, 1))

    def test_plans_record_predicted_and_actual_gain_by_size(self):
        keys = [(5, p) for p in range(40)]
        pred = {k: 40 - k[1] for k in keys}  # player 0 is predicted best
        actual = {k: 10.0 for k in keys}  # and nobody differs in fact
        plans = bt.plans_by_size({5: {"MID": keys}}, pred, actual)
        self.assertEqual(sorted(plans), [1, 2, 3])
        self.assertTrue(all(p > 0 and a == 0 for size in plans.values() for p, a in size))
        self.assertEqual(len(plans[1]), bt.PLAN_SQUADS)


class EndToEnd(unittest.TestCase):
    def test_reads_saved_files_and_reports_every_model(self):
        boot, fixtures, live = make_data({1: {gw: gw % 3 for gw in range(1, GWS + 1)},
                                          3: {gw: 2 + gw % 2 for gw in range(1, GWS + 1)},
                                          4: {gw: 3 for gw in range(1, GWS + 1)}})
        folder = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, folder, True)
        files = {"bootstrap-static": boot, "fixtures": fixtures}
        files.update({f"event_{gw}_live": data for gw, data in live.items()})
        for name, data in files.items():
            with open(os.path.join(folder, name + ".json"), "w", encoding="utf-8") as f:
                json.dump(data, f)
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            bt.main(["--data-dir", folder, "--horizon", "3"])
        report = json.loads(out.getvalue())
        self.assertEqual(report["gameweeks_predicted"], "GW5-8")
        self.assertEqual(set(report["models"]), {"model", "heuristic", "last_4_gameweeks",
                                                 "last_4_apps", "everyone_scores_2"})
        self.assertEqual(set(report["models"]["heuristic"]["by_weeks_ahead"]), {"1", "2", "3"})
        self.assertNotIn("rank_correlation", report["models"]["everyone_scores_2"]["by_weeks_ahead"]["1"])

    def test_too_few_finished_gameweeks_is_a_clear_error(self):
        boot, fixtures, _ = make_data({1: {}})
        for ev in boot["events"]:
            ev["finished"] = ev["id"] <= 3

        class Saved:
            def get(self, path):
                return {"bootstrap-static/": boot, "fixtures/": fixtures}[path]

        with self.assertRaisesRegex(SystemExit, "Only 3 gameweeks"):
            bt.build(bt.parse_args([]), Saved())


if __name__ == "__main__":
    unittest.main()
