"""Offline tests for fpl_solve.py. Run: python3 -m unittest discover -s tests

All data here is synthetic: invented players on invented clubs.
"""

import contextlib
import io
import json
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "scripts"))
sys.path.insert(0, os.path.dirname(__file__))
import fpl_solve as solve  # noqa: E402
from test_snapshot import NOW, TEAM, played_scenario  # noqa: E402

LIMITS = dict(solve.FORMATION)
KIND = {"GK": 1, "DEF": 2, "MID": 3, "FWD": 4}


def team(squad, points, bank=0, cost=None, club=None, club_limit=3):
    """A Team from {pid: (position, [points per week])}; everyone costs 5.0 and plays for
    their own club unless cost or club say otherwise."""
    cost, club = cost or {}, club or {}
    players = {pid: {"id": pid, "web_name": f"P{pid}", "element_type": KIND[pos], "team": club.get(pid, pid),
                     "now_cost": cost.get(pid, 50), "status": "a"} for pid, (pos, _) in points.items()}
    return solve.Team(squad, bank, {pid: players[pid]["now_cost"] for pid in squad}, players,
                      {pid: weeks for pid, (_, weeks) in points.items()}, LIMITS, club_limit)


def squad_points(week_points=2.0):
    """A legal 15: ids 1-2 GK, 3-7 DEF, 8-12 MID, 13-15 FWD, all scoring week_points."""
    shape = ["GK"] * 2 + ["DEF"] * 5 + ["MID"] * 5 + ["FWD"] * 3
    return {pid: (pos, [week_points] * 2) for pid, pos in enumerate(shape, 1)}


class StartingXI(unittest.TestCase):
    def test_best_valid_formation(self):
        points = {"GK": [5, 1], "DEF": [1] * 5, "MID": [9] * 5, "FWD": [8] * 3}
        # GK 5, three defenders 3, five midfielders 45, two forwards 16: 3-5-2
        self.assertEqual(solve.xi_points(points, LIMITS), 69)

    def test_minimums_are_kept_even_when_others_score_more(self):
        points = {"GK": [1, 0], "DEF": [0] * 5, "MID": [9] * 5, "FWD": [0, 0, 0]}
        self.assertEqual(solve.xi_points(points, LIMITS), 1 + 0 + 45 + 0)


class Rules(unittest.TestCase):
    def setUp(self):
        self.points = squad_points()
        self.points[20] = ("FWD", [6.0, 6.0])

    def test_budget(self):
        t = team(list(range(1, 16)), self.points, bank=10, cost={20: 60})
        self.assertTrue(t.allowed((15,), (20,)))  # selling 5.0 + bank 1.0 covers 6.0
        t = team(list(range(1, 16)), self.points, bank=9, cost={20: 60})
        self.assertFalse(t.allowed((15,), (20,)))

    def test_shape_and_club_limit(self):
        t = team(list(range(1, 16)), self.points, bank=100, club={1: 99, 2: 99, 3: 99, 20: 99})
        self.assertFalse(t.allowed((8,), (20,)))  # a midfielder for a forward
        self.assertFalse(t.allowed((15,), (20,)))  # a fourth from club 99

    def test_selling_a_teammate_frees_the_club_slot(self):
        t = team(list(range(1, 16)), self.points, bank=100, club={13: 99, 14: 99, 15: 99, 20: 99})
        self.assertTrue(t.allowed((15,), (20,)))


class Search(unittest.TestCase):
    def setUp(self):
        self.points = squad_points()
        self.points[20] = ("FWD", [6.0, 6.0])
        self.points[21] = ("MID", [5.0, 5.0])

    def test_finds_the_best_single_move_and_respects_locks(self):
        t = team(list(range(1, 16)), self.points, bank=100)
        plans = solve.search(t, [20, 21], 1)
        best = max(plans, key=lambda k: sum(plans[k]))
        self.assertEqual(best[1], (20,))
        locked = solve.search(t, [20, 21], 1, locked={13, 14, 15})
        self.assertFalse(any(k[1] == (20,) for k in locked))

    def test_must_buy_keeps_only_plans_with_him(self):
        t = team(list(range(1, 16)), self.points, bank=100)
        plans = solve.search(t, [20, 21], 2, must_buy={21})
        self.assertTrue(plans)
        self.assertTrue(all(21 in ins for _, ins in plans))

    def test_three_transfers_grow_from_the_best_pairs(self):
        self.points[22] = ("DEF", [4.0, 4.0])
        t = team(list(range(1, 16)), self.points, bank=100)
        plans = solve.search(t, [20, 21, 22], 3)
        self.assertIn(((3, 8, 13), (20, 21, 22)), {(tuple(sorted(o)), tuple(sorted(i))) for o, i in plans})

    def test_only_the_starting_xi_counts(self):
        t = team(list(range(1, 16)), self.points, bank=100)
        self.assertEqual(t.base, [22.0, 22.0])  # 11 starters at 2 points, the bench adds nothing


class Scoring(unittest.TestCase):
    def test_hits_count_beyond_free_transfers_and_the_adjustment_applies_to_points_only(self):
        t = team(list(range(1, 16)), squad_points())
        row = solve.score(t, (1, 2), (3, 4), [32.0, 32.0], free_transfers=1)  # +20 over 22 + 22
        self.assertEqual(row["hits"], 1)
        self.assertEqual(row["raw_gain"], 16.0)
        self.assertEqual(row["adjusted_gain"], round(solve.ADJUSTMENT * 20 - 4, 1))

    def test_unlimited_transfers_have_no_hits(self):
        t = team(list(range(1, 16)), squad_points())
        self.assertEqual(solve.score(t, (1, 2), (3, 4), [22.0, 22.0], None)["hits"], 0)


def plan(adjusted, hits=0):
    return {"adjusted_gain": adjusted, "hits": hits}


class Recommendation(unittest.TestCase):
    def test_small_gain_is_a_roll(self):
        choice, why = solve.recommend([plan(solve.NOISE_FLOOR - 0.1)], 1, 5)
        self.assertIsNone(choice)
        self.assertIn("Roll", why)

    def test_free_move_above_the_floor(self):
        self.assertEqual(solve.recommend([plan(4.5)], 1, 5)[0], 0)

    def test_hit_is_judged_against_the_best_plan_without_it(self):
        # The -4 plan scores more, but only 0.5 more than the free move.
        plans = [plan(5.0, hits=1), plan(4.5)]
        choice, why = solve.recommend(plans, 1, 5)
        self.assertEqual(choice, 1)
        self.assertIn("hit", why)

    def test_hit_that_clears_the_margin(self):
        plans = [plan(4.5 + solve.HIT_MARGIN + 0.1, hits=1), plan(4.5)]
        self.assertEqual(solve.recommend(plans, 1, 5)[0], 0)

    def test_full_bank_uses_a_free_transfer_rather_than_waste_it(self):
        choice, why = solve.recommend([plan(1.0)], 5, 5)
        self.assertEqual(choice, 0)
        self.assertIn("waste", why)


class EndToEnd(unittest.TestCase):
    def run_solver(self, s, *extra):
        s.write()
        out = io.StringIO()
        err = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            solve.main(["--team-id", str(TEAM), "--data-dir", s.dir, "--now", NOW, *extra])
        return json.loads(out.getvalue()), err.getvalue()

    def scenario(self):
        # Player50: a forward on club 6 with 0.9 xG a match, affordable for Player15.
        return played_scenario(extra=[(50, 4, 6, 50), (51, 3, 6, 50)], xg={50: 0.9})

    def test_recommends_the_clear_upgrade_and_always_shows_roll(self):
        out, _ = self.run_solver(self.scenario())
        self.assertEqual(out["gameweeks"], [10, 11, 12, 13])
        self.assertEqual(out["roll"]["transfers"], [])
        self.assertLessEqual(len(out["plans"]), 3)
        best = out["plans"][0]
        self.assertEqual(best["transfers"][0]["in"], "Player50")
        self.assertGreater(best["raw_gain"], best["adjusted_gain"])
        self.assertEqual(out["recommendation"]["plan"], 1)
        self.assertIn("no match data", " ".join(best["rule_checks"]))

    def test_ignore_and_lock(self):
        out, _ = self.run_solver(self.scenario(), "--ignore", "Player50")
        self.assertNotIn("Player50", json.dumps(out["plans"]))
        out, _ = self.run_solver(self.scenario(), "--lock", "Player13,Player14,Player15")
        self.assertFalse(any(t["pos"] == "FWD" for p in out["plans"] for t in p["transfers"]))

    def test_override_is_used_and_listed(self):
        out, _ = self.run_solver(self.scenario(), "--availability", "Player50=10-13:0")
        self.assertNotIn("Player50", json.dumps(out["plans"]))
        self.assertEqual(out["availability_overrides"][0]["player"], "Player50")

    def test_one_week_horizon_warns(self):
        out, err = self.run_solver(self.scenario(), "--horizon", "1")
        self.assertEqual(out["gameweeks"], [10])
        self.assertIn("Horizon is 1 gameweek", err)

    def test_reuses_a_saved_snapshot(self):
        s = self.scenario()
        s.write()
        import fpl_snapshot as snap
        saved = snap.build_snapshot(snap.parse_args(["--team-id", str(TEAM), "--data-dir", s.dir, "--now", NOW]),
                                    snap.Source(s.dir))
        path = os.path.join(s.dir, "snap.json")
        with open(path, "w", encoding="utf-8") as f:
            json.dump(saved, f)
        out, _ = self.run_solver(s, "--snapshot", path)
        self.assertEqual(out["plans"][0]["transfers"][0]["in"], "Player50")


if __name__ == "__main__":
    unittest.main()
