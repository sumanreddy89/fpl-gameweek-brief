"""Offline tests for fpl_model.py. Run: python3 -m unittest discover -s tests

All data here is synthetic: invented players on invented clubs.
"""

import math
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "scripts"))
import fpl_model as model  # noqa: E402

# Clubs 1-4. Player 1 is a club-1 forward, 2 a club-1 defender, 3 a club-2 goalkeeper,
# 4 a club-3 midfielder, 5 a club-4 midfielder.
CLUBS = {1: 1, 2: 1, 3: 2, 4: 3, 5: 4}
KINDS = {1: 4, 2: 2, 3: 1, 4: 3, 5: 3}


def season(gws, minutes=None, xg=None, extra_fixtures=()):
    """Every gameweek club 1 hosts 2 and club 3 hosts 4; extra_fixtures are (id, gw, home, away).

    minutes[pid][gw] and xg[pid][gw] default to 90 and 0.2."""
    minutes, xg = minutes or {}, xg or {}
    boot = {"teams": [{"id": c, "short_name": f"C{c}"} for c in range(1, 5)],
            "elements": [{"id": p, "team": CLUBS[p], "element_type": KINDS[p]} for p in CLUBS],
            "events": [{"id": g, "deadline_time": f"2026-09-{g:02d}T10:00:00Z"} for g in range(1, 20)]}
    fixtures = []
    for gw in range(1, 20):
        fixtures += [{"id": gw * 10 + 1, "event": gw, "team_h": 1, "team_a": 2},
                     {"id": gw * 10 + 2, "event": gw, "team_h": 3, "team_a": 4}]
    fixtures += [{"id": fid, "event": gw, "team_h": h, "team_a": a} for fid, gw, h, a in extra_fixtures]
    for f in fixtures:
        f.update(team_h_difficulty=3, team_a_difficulty=3, kickoff_time=f"2026-09-{f['event']:02d}T15:00:00Z")
    live = {}
    for gw in gws:
        rows = []
        for pid, club in CLUBS.items():
            games = [f["id"] for f in fixtures if f["event"] == gw and club in (f["team_h"], f["team_a"])]
            mins = minutes.get(pid, {}).get(gw, 90)
            rows.append({"id": pid, "stats": {"minutes": mins * len(games), "total_points": 2,
                                              "expected_goals": str(xg.get(pid, {}).get(gw, 0.2) if mins else 0)},
                         "explain": [{"fixture": fid, "stats": [{"identifier": "minutes", "value": mins,
                                                                 "points": 2}]} for fid in games if mins]})
        live[gw] = {"elements": rows}
    return model.Season(boot, fixtures, live)


class FloorMean(unittest.TestCase):
    def test_matches_the_poisson_sum(self):
        lam = 1.7
        exact = sum((n // 2) * math.exp(-lam) * lam ** n / math.factorial(n) for n in range(40))
        self.assertAlmostEqual(model.floor_mean(lam, 2), exact)
        self.assertEqual(model.floor_mean(0, 3), 0.0)

    def test_large_means_approach_a_straight_division(self):
        # floor(X / 3) is X / 3 less the remainder, which averages 1/3 for a large mean
        self.assertAlmostEqual(model.floor_mean(9.0, 3), 3.0 - 1 / 3, delta=0.01)


class Strength(unittest.TestCase):
    def test_one_big_match_moves_a_club_only_part_of_the_way(self):
        s = season([1], xg={1: {1: 3.0}})  # club 1 creates 3.0 + 0.2 in one match
        strength = model.Strength(s, 1)
        raw = 3.2 / strength.league
        self.assertGreater(strength.attack[1], 1.0)
        self.assertLess(strength.attack[1], raw / 2)

    def test_later_matches_are_not_seen(self):
        s = season(range(1, 7), xg={1: {6: 5.0}})
        self.assertEqual(model.Strength(s, 5).attack, model.Strength(season(range(1, 6)), 5).attack)

    def test_no_xg_in_the_data_means_an_average_league(self):
        s = season([1, 2], xg={p: {1: 0, 2: 0} for p in CLUBS})
        strength = model.Strength(s, 2)
        self.assertEqual(strength.league, model.DEFAULT_LEAGUE_XG)
        self.assertAlmostEqual(strength.attack[1], 1.0)

    def test_double_gameweek_xg_is_split_by_minutes(self):
        s = season([1], minutes={1: {1: 45}}, xg={1: {1: 1.0}}, extra_fixtures=[(99, 1, 4, 1)])
        # Player 1: 1.0 xG, 45 minutes in each match. Player 2: 0.2 xG, 90 minutes in each.
        self.assertAlmostEqual(s.club_xg[(11, 1)], 0.5 + 0.1)
        self.assertAlmostEqual(s.club_xg[(99, 1)], 0.5 + 0.1)


class Minutes(unittest.TestCase):
    def test_a_nailed_starter(self):
        prof = model.Projector(season(range(1, 7)), 6).profile(1)
        self.assertEqual((prof.p60, prof.p_sub, prof.minutes), (1.0, 0.0, 90.0))

    def test_recent_benchings_count_more_than_old_ones(self):
        early = season(range(1, 9), minutes={1: {1: 0, 2: 0, 3: 0}})
        late = season(range(1, 9), minutes={1: {6: 0, 7: 0, 8: 0}})
        self.assertGreater(model.Projector(early, 8).profile(1).minutes,
                           model.Projector(late, 8).profile(1).minutes)

    def test_substitute_minutes(self):
        prof = model.Projector(season(range(1, 5), minutes={1: {g: 20 for g in range(1, 5)}}), 4).profile(1)
        self.assertEqual((prof.p60, prof.p_sub, prof.minutes), (0.0, 1.0, 20.0))


class Points(unittest.TestCase):
    def setUp(self):
        self.projector = model.Projector(season(range(1, 7)), 6)

    def test_rates_are_shrunk_towards_the_position(self):
        # Two midfielders: player 4 has 2.0 xG in one match, player 5 0.2. The position
        # average is 1.1 per 90; one match moves player 4 only part of the way above it.
        hot = model.Projector(season([1], xg={4: {1: 2.0}}), 1).profile(4)
        self.assertLess(hot.xg90, 1.3)
        self.assertGreater(hot.xg90, 1.1)

    def test_a_tougher_opponent_lowers_a_defenders_clean_sheet_points(self):
        prof = self.projector.profile(2)
        strength = self.projector.strength
        strength.attack[2], strength.attack[3] = 0.6, 1.6
        easy = model.fixture_points(prof, strength, 1, 2, True)[1]["clean_sheet"]
        hard = model.fixture_points(prof, strength, 1, 3, True)[1]["clean_sheet"]
        self.assertGreater(easy, hard)

    def test_forward_gets_no_clean_sheet_points_and_goals_use_his_position(self):
        total, parts, _ = model.fixture_points(self.projector.profile(1), self.projector.strength, 1, 2, True)
        self.assertEqual(parts["clean_sheet"], 0.0)
        self.assertAlmostEqual(total, sum(parts.values()))
        prof = self.projector.profile(1)
        self.assertAlmostEqual(parts["goals"], prof.xg90 * self.projector.strength.defence[2]
                               * self.projector.strength.home * 4)

    def test_blank_scores_zero_and_double_scores_both(self):
        s = season(range(1, 7), extra_fixtures=[(99, 8, 4, 1)])
        s.club_games.pop((1, 7))
        projector = model.Projector(s, 6)
        self.assertEqual(projector.gameweek(1, 7), (0.0, None))
        single = projector.gameweek(2, 9)[0]
        self.assertGreater(projector.gameweek(2, 8)[0], 1.5 * single)


class Availability(unittest.TestCase):
    def test_flagged_player_recovers_over_four_weeks(self):
        e = {"status": "d", "chance_of_playing_next_round": 50}
        self.assertEqual([model.availability(e, k) for k in (1, 3, 5, 6)], [0.5, 0.75, 1.0, 1.0])

    def test_fit_and_departed(self):
        self.assertEqual(model.availability({"status": "a", "chance_of_playing_next_round": None}, 1), 1.0)
        self.assertEqual(model.availability({"status": "u", "chance_of_playing_next_round": None}, 5), 0.0)
        self.assertEqual(model.availability({"status": "i", "chance_of_playing_next_round": None}, 1), 0.0)


if __name__ == "__main__":
    unittest.main()
