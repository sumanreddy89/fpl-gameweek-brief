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


def plan(adjusted, hits=0, n=None):
    return {"adjusted_gain": adjusted, "hits": hits, "ins": tuple(range(n or hits + 1))}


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

    def test_a_second_free_transfer_must_add_the_floor(self):
        # Two free transfers: the pair adds only 2.9 over the best single, so make the single
        # and bank the other.
        plans = [plan(7.4, n=2), plan(4.5)]
        choice, why = solve.recommend(plans, 2, 5)
        self.assertEqual(choice, 1)
        self.assertIn("bank the rest", why)
        plans = [plan(7.5, n=2), plan(4.5)]
        self.assertEqual(solve.recommend(plans, 2, 5)[0], 0)

    def test_a_pair_that_funds_the_move_can_beat_a_weak_single(self):
        # No single is worth making, but the pair adds well over 3 to the best single.
        self.assertEqual(solve.recommend([plan(6.0, n=2), plan(1.0)], 2, 5)[0], 0)
        # A pair 2.9 above a 2.5 single isn't enough, even though it clears the floor.
        self.assertIsNone(solve.recommend([plan(5.4, n=2), plan(2.5)], 2, 5)[0])

    def test_each_transfer_steps_up_from_the_one_before(self):
        # Three free: the triple must add 3 over the best pair, not just over the single.
        plans = [plan(11.0, n=3), plan(9.0, n=2), plan(4.0)]
        self.assertEqual(solve.recommend(plans, 3, 5)[0], 1)
        plans = [plan(12.0, n=3), plan(9.0, n=2), plan(4.0)]
        self.assertEqual(solve.recommend(plans, 3, 5)[0], 0)

    def test_unlimited_transfers_need_only_the_floor(self):
        self.assertEqual(solve.recommend([plan(4.0, n=3), plan(3.5)], None, 5)[0], 0)

    def test_full_bank_uses_a_free_transfer_rather_than_waste_it(self):
        choice, why = solve.recommend([plan(1.0)], 5, 5)
        self.assertEqual(choice, 0)
        self.assertIn("waste", why)


class Drivers(unittest.TestCase):
    def test_parts_add_up_and_name_the_cause(self):
        before = {"minutes": 0.5, "points_per_match": 4.0, "fixtures": 5.0}  # 10 points
        after = {"minutes": 1.0, "points_per_match": 4.4, "fixtures": 5.0}  # 22 points
        parts = solve.drivers(before, after)
        self.assertAlmostEqual(sum(parts.values()), 12.0, delta=0.15)
        self.assertEqual(parts["fixtures"], 0.0)
        self.assertGreater(parts["minutes"], parts["points_per_match"])

    def test_a_player_projected_at_zero(self):
        parts = solve.drivers({"minutes": 0.0, "points_per_match": 0.0, "fixtures": 5.0},
                              {"minutes": 1.0, "points_per_match": 4.0, "fixtures": 5.0})
        self.assertAlmostEqual(sum(parts.values()), 20.0, delta=0.15)


class TwoStep(unittest.TestCase):
    def test_waiting_makes_two_free_moves_next_week(self):
        points = squad_points()
        points[20] = ("FWD", [6.0, 12.0])
        points[21] = ("MID", [5.0, 10.0])
        t = team(list(range(1, 16)), points, bank=100)
        row = solve.then_next(t, [20, 21], (), (), free_then=2)
        self.assertEqual(sorted(row["ins"]), [20, 21])
        self.assertEqual(row["weekly"][0], t.base[0])  # nothing changes this week
        self.assertEqual(row["points_gain"], 18.0)  # +10 and +8, in the second week only
        self.assertEqual(row["hits"], 0)

    def test_one_free_transfer_next_week_means_one_move(self):
        points = squad_points()
        points[20] = ("FWD", [6.0, 12.0])
        points[21] = ("MID", [5.0, 10.0])
        t = team(list(range(1, 16)), points, bank=100)
        self.assertEqual(len(solve.then_next(t, [20, 21], (), (), free_then=1)["ins"]), 1)

    def test_moving_now_keeps_next_weeks_free_transfer(self):
        points = squad_points()
        points[20] = ("FWD", [6.0, 12.0])
        points[21] = ("MID", [5.0, 10.0])
        t = team(list(range(1, 16)), points, bank=100)
        row = solve.then_next(t, [20, 21], (15,), (20,), free_then=1)
        self.assertEqual(row["weekly"][0], t.base[0] + 4.0)  # Player20 starts this week
        self.assertEqual(row["ins"], (21,))  # and next week's free transfer still buys Player21
        self.assertEqual(row["points_gain"], 4.0 + 18.0)

    def test_a_small_second_move_next_week_is_banked(self):
        # Player21 adds +3 next week, 2.1 adjusted: under the floor, so the path makes one move.
        points = squad_points()
        points[20] = ("FWD", [6.0, 12.0])
        points[21] = ("MID", [5.0, 5.0])
        t = team(list(range(1, 16)), points, bank=100)
        row = solve.then_next(t, [20, 21], (), (), free_then=2)
        self.assertEqual(row["ins"], (20,))

    def test_nothing_to_wait_for_in_a_one_week_horizon(self):
        t = team(list(range(1, 16)), {p: (pos, w[:1]) for p, (pos, w) in squad_points().items()})
        self.assertIsNone(solve.then_next(t, [], (), (), free_then=2))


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
        self.assertIn("no match data", " ".join(best["rule_checks"]))
        # Worth making (above the floor), and moving now beats moving next week by more than
        # the tie: move. The brief gets what its own gate needs.
        rec = out["recommendation"]
        self.assertEqual((rec["plan"], rec["roll_rule"]), (1, "two_questions"))
        self.assertGreater(rec["waiting_a_week_costs"], solve.TIMING_TIE)
        self.assertEqual(rec["plan_adjusted_gain"], best["adjusted_gain"])
        self.assertIn("Moving now beats rolling", rec["why"])

    def test_the_old_rule_is_one_setting_away(self):
        out, _ = self.run_solver(self.scenario(), "--roll-rule", "floor_on_gap")
        rec = out["recommendation"]
        # Waiting costs less than the noise floor, so the old rule rolls the same move.
        self.assertLess(rec["waiting_a_week_costs"], solve.NOISE_FLOOR)
        self.assertEqual((rec["plan"], rec["roll_rule"]), ("roll", "floor_on_gap"))

    def test_at_the_cap_rolling_has_no_extra_value(self):
        out, _ = self.run_solver(self.scenario(), "--free-transfers", "5")
        steps = out["two_step"]
        self.assertIn("rolling has no extra value", steps["at_cap"])
        self.assertEqual(steps["roll_then_next_gw"]["free_transfers_then"], 5)
        # At 1 free transfer this was a roll; at 5 the best plan is made, and next week has
        # 5 less the transfers it used, plus 1.
        plan = out["plans"][out["recommendation"]["plan"] - 1]
        self.assertEqual(steps["plan_then_next_gw"]["free_transfers_then"], 5 - len(plan["transfers"]) + 1)
        self.assertEqual(plan["hits"], 0)
        self.assertIn("rolling wastes one", out["roll"]["note"])
        out, _ = self.run_solver(self.scenario(), "--free-transfers", "1")
        self.assertNotIn("at_cap", out["two_step"])

    def test_price_watch_on_the_roll_path(self):
        s = self.scenario()
        out, _ = self.run_solver(s)
        self.assertIsNone(out["two_step"]["price_watch"])
        for e in s.elements:
            if e["id"] == 50:
                e["price_change_projections"] = [{"projected_percent": 98}]
        out, _ = self.run_solver(s)
        line = out["two_step"]["price_watch"]
        self.assertIn("Player50 (£5.0m) is 98% of the way to a rise", line)
        self.assertIn("would leave £", line)

    def test_roll_when_waiting_a_week_costs_nothing(self):
        # Player50's club blanks in GW10: buying him now or next week scores the same, so the
        # move is worth making but not yet.
        s = self.scenario()
        s.fixtures = [f for f in s.fixtures if not (f.get("event") == 10 and 6 in (f["team_h"], f["team_a"]))]
        out, _ = self.run_solver(s)
        rec = out["recommendation"]
        self.assertGreaterEqual(rec["plan_adjusted_gain"], solve.NOISE_FLOOR)
        self.assertLessEqual(rec["waiting_a_week_costs"], solve.TIMING_TIE)
        self.assertEqual(rec["plan"], "roll")
        self.assertIn("Waiting costs", rec["why"])

    def test_no_move_below_the_floor_whatever_the_timing(self):
        out, _ = self.run_solver(self.scenario(), "--ignore", "Player50")
        rec = out["recommendation"]
        self.assertEqual(rec["plan"], "roll")
        self.assertLess(rec["plan_adjusted_gain"] or 0, solve.NOISE_FLOOR)
        self.assertIsNone(rec["waiting_a_week_costs"])

    def test_each_move_says_what_drives_it_and_rolling_has_a_value(self):
        out, _ = self.run_solver(self.scenario())
        move = out["plans"][0]["transfers"][0]
        self.assertEqual(set(move["gain_drivers"]), {"minutes", "points_per_match", "fixtures"})
        self.assertAlmostEqual(sum(move["gain_drivers"].values()),
                               move["projected_in"] - move["projected_out"], delta=0.3)
        self.assertEqual(move["main_driver"], "points_per_match")  # same minutes, more xG
        waiting = out["two_step"]["roll_then_next_gw"]
        self.assertEqual(waiting["next_gw"], 11)
        self.assertEqual(out["two_step"]["plan_then_next_gw"]["now"], 1)

    def test_like_for_like_swap_inside_a_club_is_not_flagged(self):
        # Player50 joins club 3, where Player13 (FWD) already plays with Player3 and Player8.
        s = played_scenario(extra=[(50, 4, 3, 50)], xg={50: 0.9})
        out, _ = self.run_solver(s, "--lock", "Player14,Player15")
        plan = next(p for p in out["plans"] if [t["out"] for t in p["transfers"]] == ["Player13"])
        self.assertFalse([c for c in plan["rule_checks"] or [] if "club" in c], plan["rule_checks"])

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
