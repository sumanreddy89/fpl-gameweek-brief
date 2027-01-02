"""Offline tests for fpl_chips.py (v1.7.0). Run: python3 -m unittest discover -s tests

Synthetic players and clubs only."""

import os
import sys
import unittest
from datetime import datetime, timezone

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "scripts"))
import fpl_chips as ch  # noqa: E402
import fpl_snapshot as fpl  # noqa: E402


def fixture(fid, gw, h, a, when, fdr=3):
    return {"id": fid, "event": gw, "team_h": h, "team_a": a, "kickoff_time": when,
            "team_h_difficulty": fdr, "team_a_difficulty": fdr}


class FakeEstimates:
    """week(pid, gw) and risk(pid, gw) from tables, for the timing and Free Hit logic."""

    def __init__(self, week, risk=None):
        self._week, self._risk = week, risk or (lambda p, g: None)

    def week(self, pid, gw):
        return self._week(pid, gw)

    def risk(self, pid, gw):
        return self._risk(pid, gw)

    def crowded(self, pid, gw):
        return self._risk(pid, gw) is not None

    def clean_sheet(self, pid, gw):
        return []


class Congestion(unittest.TestCase):
    FIX = [fixture(1, 1, 1, 2, "2026-12-20T15:00:00Z"), fixture(2, 2, 3, 1, "2026-12-26T15:00:00Z"),
           fixture(3, 3, 1, 4, "2026-12-28T20:00:00Z"), fixture(4, 4, 5, 1, "2027-01-04T15:00:00Z")]

    def test_rest_days_between_a_clubs_games(self):
        rest = ch.rest_days(self.FIX)
        self.assertEqual(rest[2][1], 6.0)
        self.assertEqual(rest[3][1], 2.2)
        self.assertNotIn(1, rest.get(1, {}))  # first game: nothing before it

    def test_days_since_and_until(self):
        now = datetime(2026, 12, 30, 12, tzinfo=timezone.utc)
        c = ch.congestion(self.FIX, {1: "T1", 2: "T2"}, now)["T1"]
        self.assertEqual((c["days_since_last"], c["days_to_next"], c["rest_before_next"]), (1.7, 5.1, 6.8))


class Rotation(unittest.TestCase):
    def test_start_share_on_short_rest(self):
        # Club 1 plays every 3 days, so GW2-5 are all on short rest.
        fix = [fixture(g, g, 1, 2 + g, f"2027-01-{3 * g:02d}T15:00:00Z") for g in range(1, 6)]
        rest = ch.rest_days(fix)
        by_id = {10: {"team": 1}, 11: {"team": 1}, 12: {"team": 1}}
        starts = {10: [1, 1, 1, 1], 11: [1, 0, 0, 0], 12: [0, 1, 1, 1]}
        live = {g: {"elements": [{"id": p, "stats": {"starts": s[g - 2]}} for p, s in starts.items()]}
                for g in range(2, 6)}
        rot = ch.rotation(live, [2, 3, 4, 5], fix, rest, by_id)
        self.assertEqual(rot[10]["risk"], "low")
        self.assertEqual(rot[11]["risk"], "high")
        self.assertEqual(rot[12]["risk"], "medium")
        few = ch.rotation(live, [4, 5], fix, rest, by_id)
        self.assertEqual(few[10]["risk"], "not enough data")

    def test_short_rest_start_share_lowers_the_estimate(self):
        fix = [fixture(1, 9, 1, 2, "2027-01-01T15:00:00Z"), fixture(2, 10, 1, 2, "2027-01-03T15:00:00Z")]
        e = {"id": 1, "team": 1, "element_type": 3, "minutes": 810, "form": "5.0", "points_per_game": "5.0",
             "chance_of_playing_next_round": None}
        rot = {1: {"risk": "high", "start_share": 0.3}}
        est = ch.Estimates({1: e}, fix, 9, 10, {}, rot, fpl.FDR_WEIGHT, fpl.number)
        plain = ch.Estimates({1: e}, fix, 9, 10, {}, {}, fpl.FDR_WEIGHT, fpl.number)
        self.assertAlmostEqual(est.week(1, 10), 1.5)
        self.assertAlmostEqual(plain.week(1, 10), 5.0)
        self.assertEqual(est.risk(1, 10), "high")


class ChipTiming(unittest.TestCase):
    ORDER = list(range(1, 16))
    NAMES = {p: f"P{p}" for p in range(1, 40)}

    def test_crowded_week_moves_bench_boost_later(self):
        """GW20 has the highest totals, but two of the 15 are likely to be rested."""
        est = FakeEstimates(lambda p, g: {20: 8, 21: 5, 22: 6, 23: 5}[g],
                            lambda p, g: "high" if g == 20 and p in (1, 2) else None)
        chips = [{"chip": "Bench Boost", "window": "GW20-38", "available": True}]
        out = ch.chip_timing(chips, [20, 21, 22, 23], self.ORDER, self.ORDER[:11], est, 1, 20, self.NAMES)
        bb = out[0]
        self.assertEqual(bb["gw"], 22)
        self.assertEqual(bb["avoided"][0]["gw"], 20)
        self.assertIn("P1, P2", bb["avoided"][0]["why"])

    def test_one_rested_player_does_not_move_it(self):
        est = FakeEstimates(lambda p, g: {20: 8, 21: 5}[g], lambda p, g: "high" if g == 20 and p == 1 else None)
        chips = [{"chip": "Bench Boost", "window": "GW20-38", "available": True}]
        self.assertEqual(ch.chip_timing(chips, [20, 21], self.ORDER, self.ORDER[:11], est, 1, 20, self.NAMES)[0]["gw"], 20)

    def test_triple_captain_avoids_a_week_the_captain_may_be_rested(self):
        est = FakeEstimates(lambda p, g: {20: 12, 21: 9, 22: 7}[g], lambda p, g: "high" if g == 20 and p == 9 else None)
        chips = [{"chip": "Triple Captain", "window": "GW20-38", "available": True}]
        tc = ch.chip_timing(chips, [20, 21, 22], self.ORDER, self.ORDER[:11], est, 9, 20, self.NAMES)[0]
        self.assertEqual((tc["gw"], tc["captain"]), (21, "P9"))

    def test_expiring_chip_is_played_anyway_with_low_risk_picks(self):
        risk = lambda p, g: "high" if p in (9, 3) else None  # noqa: E731
        est = FakeEstimates(lambda p, g: 10 if p == 9 else 4 + p / 10, risk)
        tc = ch.chip_timing([{"chip": "Triple Captain", "window": "GW1-19", "available": True}],
                            [19], self.ORDER, self.ORDER[:11], est, 9, 19, self.NAMES)[0]
        self.assertEqual((tc["gw"], tc["expires"]), (19, True))
        self.assertEqual(tc["captain"], "P15")  # the best captain who isn't a rotation risk
        bb = ch.chip_timing([{"chip": "Bench Boost", "window": "GW1-19", "available": True}],
                            [19], self.ORDER, self.ORDER[:11], est, 9, 19, self.NAMES)[0]
        self.assertEqual((bb["gw"], bb["expires"]), (19, True))
        self.assertEqual(bb["rotation_risks"], ["P3", "P9"])

    def test_only_one_chip_a_gameweek(self):
        est = FakeEstimates(lambda p, g: 5)
        chips = [{"chip": "Bench Boost", "window": "GW1-19", "available": True},
                 {"chip": "Triple Captain", "window": "GW1-19", "available": True}]
        out = ch.chip_timing(chips, [19], self.ORDER, self.ORDER[:11], est, 9, 19, self.NAMES)
        self.assertEqual([(o["chip"], o["gw"]) for o in out], [("Bench Boost", 19), ("Triple Captain", None)])

    def test_a_week_of_slack_before_the_deadline(self):
        est = FakeEstimates(lambda p, g: {36: 5, 37: 6, 38: 9}[g])
        chips = [{"chip": "Bench Boost", "window": "GW20-38", "available": True}]
        self.assertEqual(ch.chip_timing(chips, [36, 37, 38], self.ORDER, self.ORDER[:11], est, 1, 36, self.NAMES)[0]["gw"], 37)


class FreeHitSquad(unittest.TestCase):
    """The squad is weak but expensive; the pool has good, cheap players, several at one
    club. A full rebuild should beat three transfers and keep the budget and club limits."""

    def setUp(self):
        shape = [1] * 2 + [2] * 5 + [3] * 5 + [4] * 3
        self.elements, self.points = [], {}
        for i, kind in enumerate(shape, 1):  # the squad: 1-15, clubs 1-5, cost 6.0, 2 points
            self.elements.append({"id": i, "web_name": f"Own{i}", "element_type": kind, "team": i % 5 + 1,
                                  "now_cost": 60, "status": "a", "chance_of_playing_next_round": None})
            self.points[i] = 2.0
        pid = 100
        for kind, n in ((1, 4), (2, 10), (3, 10), (4, 6)):
            for j in range(n):  # good and cheap; the best six of each position at club 9
                self.elements.append({"id": pid, "web_name": f"New{pid}", "element_type": kind,
                                      "team": 9 if j < 6 else 10 + j, "now_cost": 45 + j,
                                      "status": "a", "chance_of_playing_next_round": None})
                self.points[pid] = 9.0 - j * 0.3
                pid += 1
        self.by_id = {e["id"]: e for e in self.elements}
        self.order = list(range(1, 16))
        self.selling = {p: 60 for p in self.order}

    def build(self, bank=0, hot=lambda p: False):
        est = FakeEstimates(lambda p, g: self.points[p])
        return ch.build_free_hit(self.elements, self.by_id, self.order, self.selling, bank, est, 20, 3,
                                 lambda e: True, hot)

    def test_full_rebuild_beats_three_transfers(self):
        fh = self.build()
        est = fh["estimate"]
        self.assertGreater(est["xi"], est["three_swaps_xi"])
        self.assertGreater(est["three_swaps_xi"], est["current_squad_xi"])
        self.assertLess(len(fh["kept"]), 15 - 3)  # more than three changes

    def test_budget_club_and_shape_limits_hold(self):
        fh = self.build()
        squad = fh["xi"] + fh["bench"]
        self.assertEqual(len(squad), 15)
        self.assertLessEqual(fh["cost"], fh["budget"])
        self.assertEqual(fh["budget"], 89.5)  # 15 x 6.0 selling + 0 bank - 0.5
        clubs = {}
        for r in squad:
            club = next(e["team"] for e in self.elements if e["web_name"] == r["name"])
            clubs[club] = clubs.get(club, 0) + 1
        self.assertLessEqual(max(clubs.values()), 3)
        self.assertEqual(sorted(r["pos"] for r in squad).count("GK"), 2)
        self.assertEqual([r["pos"] for r in squad].count("FWD"), 3)
        xi = [r["pos"] for r in fh["xi"]]
        self.assertEqual((len(xi), xi.count("GK")), (11, 1))
        self.assertGreaterEqual(xi.count("DEF"), 3)

    def test_running_hot_players_are_not_bought(self):
        hot = {100, 104, 114, 124}  # the best GK, DEF, MID and FWD in the pool
        fh = self.build(hot=lambda p: p in hot)
        names = {r["name"] for r in fh["xi"] + fh["bench"]}
        self.assertFalse(names & {f"New{p}" for p in hot})

    def test_low_risk_starters_first_in_a_crowded_week(self):
        """Two equal midfielders; one is likely to be rested on short rest this week."""
        fix = [fixture(1, 20, 9, 30, "2027-01-01T15:00:00Z"), fixture(2, 21, 9, 30, "2027-01-03T15:00:00Z"),
               fixture(3, 20, 11, 31, "2027-01-01T15:00:00Z"), fixture(4, 21, 11, 31, "2027-01-08T15:00:00Z")]
        a = {"id": 1, "team": 9, "element_type": 3, "minutes": 1710, "form": "6.0", "points_per_game": "6.0",
             "chance_of_playing_next_round": None}
        b = dict(a, id=2, team=11)
        est = ch.Estimates({1: a, 2: b}, fix, 19, 21, {}, {1: {"risk": "high", "start_share": 0.33},
                                                             2: {"risk": "low", "start_share": 1.0}},
                           fpl.FDR_WEIGHT, fpl.number)
        self.assertLess(est.week(1, 21), est.week(2, 21))
        self.assertEqual(est.risk(2, 21), None)  # club 11 isn't on short rest


class CleanSheets(unittest.TestCase):
    """Goalkeepers and defenders are rated mainly by clean-sheet chance: the club's goals
    conceded per game against the opponent's goals scored per game, home or away."""

    def played(self, fid, h, a, hs, as_):
        return dict(fixture(fid, 1, h, a, f"2026-11-{fid:02d}T15:00:00Z"), finished=True,
                    team_h_score=hs, team_a_score=as_)

    def setUp(self):
        # Club 1 concedes little at home; club 2 scores lots away; club 3 scores little away.
        self.fix = []
        for i in range(3):
            self.fix += [self.played(10 * i + 1, 1, 9, 1, 0), self.played(10 * i + 2, 8, 2, 0, 3),
                         self.played(10 * i + 3, 7, 3, 0, 0), self.played(10 * i + 4, 9, 1, 2, 2)]
        self.fix += [fixture(90, 20, 1, 2, "2027-01-10T15:00:00Z"), fixture(91, 21, 1, 3, "2027-01-17T15:00:00Z")]

    def test_chance_uses_home_and_away_rates(self):
        rates = ch.goal_rates(self.fix)
        self.assertEqual(rates[1]["home"], [3, 0, 3])
        strong = ch.clean_sheet_chance(rates, 1, 2, True)  # (0 + 3) / 2 = 1.5 against
        weak_opp = ch.clean_sheet_chance(rates, 1, 3, True)  # (0 + 0) / 2 = 0 against
        self.assertEqual((strong, weak_opp), (0.22, 1.0))
        self.assertIsNone(ch.clean_sheet_chance(rates, 1, 55, True))

    def test_defender_rated_by_clean_sheets_not_points_per_game(self):
        d = {"id": 1, "team": 1, "element_type": 2, "minutes": 1710, "form": "9.0", "points_per_game": "9.0",
             "chance_of_playing_next_round": None, "expected_goal_involvements_per_90": "0.0"}
        est = ch.Estimates({1: d}, self.fix, 19, 20, {}, {}, fpl.FDR_WEIGHT, fpl.number)
        self.assertEqual(est.clean_sheet(1, 21), [1.0])
        self.assertAlmostEqual(est.week(1, 20), 2 + 4 * 0.22)  # not the 9 points a game
        self.assertAlmostEqual(est.week(1, 21), 2 + 4 * 1.0)


class CleanSheetsInTransferRanking(unittest.TestCase):
    """v1.7.1: outside chip weeks too, goalkeepers and defenders are ranked by clean-sheet
    chance over the horizon, the same estimate the chip weeks use."""

    def played(self, fid, h, a, hs, as_):
        return dict(fixture(fid, 1, h, a, f"2026-11-{fid:02d}T15:00:00Z"), finished=True,
                    team_h_score=hs, team_a_score=as_)

    def setUp(self):
        # Club 2 scores 3 a game away; club 3 scores none away. Club 1 and club 5 both concede
        # 1 a game at home. Club 1's defender faces club 2 at home twice (hard, difficulty 4);
        # club 5's faces club 3 at home twice (easy, difficulty 2).
        fix = []
        for i in range(3):
            fix += [self.played(10 * i + 1, 1, 9, 1, 1), self.played(10 * i + 2, 8, 2, 0, 3),
                    self.played(10 * i + 3, 7, 3, 0, 0), self.played(10 * i + 4, 5, 6, 1, 1)]
        fix += [fixture(90, 20, 1, 2, "2027-01-10T15:00:00Z", fdr=4), fixture(91, 21, 1, 2, "2027-01-17T15:00:00Z", fdr=4),
                fixture(92, 20, 5, 3, "2027-01-10T15:00:00Z", fdr=2), fixture(93, 21, 5, 3, "2027-01-17T15:00:00Z", fdr=2)]
        self.fix = fix

        def player(pid, club, pt, ppg):
            return {"id": pid, "team": club, "element_type": pt, "minutes": 1710, "form": ppg,
                    "points_per_game": ppg, "ep_next": ppg, "chance_of_playing_next_round": None,
                    "expected_goal_involvements_per_90": "0.1"}
        self.hard = player(1, 1, 2, "7.0")  # high points per game, hard fixtures
        self.easy = player(2, 5, 2, "4.0")  # lower points per game, easy fixtures
        self.mid = player(3, 1, 3, "7.0")
        by_id = {p["id"]: p for p in (self.hard, self.easy, self.mid)}
        self.est = ch.Estimates(by_id, fix, 19, 20, {}, {}, fpl.FDR_WEIGHT, fpl.number)

    def proj(self, e, est):
        return fpl.projected_points(e, [20, 21], self.fix, 19, None, est)

    def test_hard_fixtures_outweigh_points_per_game(self):
        # Before v1.7.1 the points-per-game heuristic put the hard-fixture defender first.
        self.assertGreater(self.proj(self.hard, None), self.proj(self.easy, None))
        # Now: club 1 v club 2 is (1 + 3) / 2 = 2 goals against, a 14% clean sheet;
        # club 5 v club 3 is (1 + 0) / 2 = 0.5, a 61% clean sheet.
        self.assertEqual(self.est.clean_sheet(1, 20), [0.14])
        self.assertEqual(self.est.clean_sheet(2, 20), [0.61])
        self.assertLess(self.proj(self.hard, self.est), self.proj(self.easy, self.est))
        self.assertAlmostEqual(self.proj(self.easy, self.est), 2 * (2 + 4 * 0.61 + 0.1 * 4.5), places=1)

    def test_same_estimate_as_chip_weeks(self):
        self.assertEqual(self.proj(self.hard, self.est), round(self.est.week(1, 20) + self.est.week(1, 21), 1))

    def test_midfielders_are_unchanged(self):
        self.assertEqual(self.proj(self.mid, self.est), self.proj(self.mid, None))

    def test_player_row_carries_it(self):
        row = fpl.player_row(dict(self.easy, web_name="Easy", now_cost=45, cost_change_event=0, status="a",
                                  news="", total_points=76, selected_by_percent="3.0",
                                  transfers_in_event=0, transfers_out_event=0),
                             {1: "One", 3: "Three", 5: "Five"}, self.fix, [20, 21], 19, None, self.est)
        self.assertEqual(row["projected_horizon"], self.proj(self.easy, self.est))
