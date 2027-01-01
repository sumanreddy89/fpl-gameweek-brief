"""Offline tests for fpl_snapshot.py. Run: python3 -m unittest discover -s tests

All data here is synthetic: invented players on invented clubs.
"""

import atexit
import contextlib
import io
import json
import os
import shutil
import sys
import tempfile
import unittest
import urllib.error
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "scripts"))
import fpl_snapshot as fpl  # noqa: E402

NOW = "2026-03-01T00:00:00Z"
TEAM = 77
SQUAD_IDS = list(range(1, 16))
SHAPE = [1, 1] + [2] * 5 + [3] * 5 + [4] * 3


def player(pid, kind, team, cost=50, **extra):
    row = {
        "id": pid, "web_name": f"Player{pid}", "first_name": "Test", "second_name": f"P{pid}",
        "team": team, "element_type": kind, "now_cost": cost, "cost_change_start": 0,
        "cost_change_event": 0, "status": "a", "chance_of_playing_next_round": None,
        "news": "", "news_added": None, "form": "3.0", "points_per_game": "3.0",
        "ep_next": "3.0", "total_points": 30, "minutes": 900, "starts": 10,
        "selected_by_percent": "5.0", "transfers_in_event": 0, "transfers_out_event": 0,
        "expected_goal_involvements_per_90": "0.2", "defensive_contribution_per_90": "1.0",
        "penalties_order": None, "corners_and_indirect_freekicks_order": None,
        "direct_freekicks_order": None,
    }
    row.update(extra)
    return row


def picks(ids, bank=5, value=1000):
    return {
        "entry_history": {"bank": bank, "value": value},
        "picks": [{"element": pid, "position": n, "is_captain": n == 1, "is_vice_captain": n == 2}
                  for n, pid in enumerate(ids, 1)],
    }


class Scenario:
    """Writes a saved-API directory and runs the script against it."""

    def __init__(self):
        self.dir = tempfile.mkdtemp()
        atexit.register(shutil.rmtree, self.dir, True)
        # Teams 1-5 hold the squad, 3 players each.
        self.elements = [player(pid, SHAPE[pid - 1], (pid - 1) % 5 + 1) for pid in SQUAD_IDS]
        self.fixtures = []
        for gw in range(10, 14):  # 10 is the next gameweek
            self.fixtures += [
                {"event": gw, "team_h": 1, "team_a": 2, "team_h_difficulty": 3, "team_a_difficulty": 3},
                {"event": gw, "team_h": 3, "team_a": 4, "team_h_difficulty": 3, "team_a_difficulty": 3},
                {"event": gw, "team_h": 5, "team_a": 6, "team_h_difficulty": 3, "team_a_difficulty": 3},
            ]
        self.history = {"current": [{"event": g, "event_transfers": 1} for g in range(1, 10)],
                        "chips": []}
        self.entry = {"name": "Test XI", "started_event": 1, "summary_overall_points": 500,
                      "summary_overall_rank": 1000, "last_deadline_bank": 5,
                      "last_deadline_value": 1000}
        self.transfers = []
        self.picks = {9: picks(SQUAD_IDS)}
        self.summaries = {}
        self.live = {}  # {gw: {player id: (minutes, points)}}; none written when empty

    def write(self):
        boot = {
            "teams": [{"id": t, "short_name": f"T{t}"} for t in range(1, 7)],
            "elements": self.elements,
            "events": [{"id": g, "deadline_time": f"2026-{2 if g < 10 else 3:02d}-{g:02d}T11:00:00Z"}
                       for g in range(1, 14)],
            "chips": [{"name": "wildcard", "start_event": 2, "stop_event": 19}],
            "game_settings": {"squad_team_limit": 3, "max_extra_free_transfers": 4},
        }
        files = {"bootstrap-static": boot, "fixtures": self.fixtures,
                 f"entry_{TEAM}": self.entry, f"entry_{TEAM}_history": self.history,
                 f"entry_{TEAM}_transfers": self.transfers}
        for gw, data in self.picks.items():
            files[f"entry_{TEAM}_event_{gw}_picks"] = data
        for pid, data in self.summaries.items():
            files[f"element-summary_{pid}"] = data
        for gw, rows in self.live.items():
            files[f"event_{gw}_live"] = {"elements": [{"id": pid, "stats": {"minutes": m, "total_points": p}}
                                                      for pid, (m, p) in rows.items()]}
        for name, data in files.items():
            with open(os.path.join(self.dir, name + ".json"), "w", encoding="utf-8") as f:
                json.dump(data, f)

    def run(self, *extra, team=TEAM):
        self.write()
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            fpl.main(["--team-id", str(team), "--data-dir", self.dir, "--now", NOW, *extra])
        return json.loads(out.getvalue())

    def add_candidate(self, pid, kind, team, cost=50, **extra):
        self.elements.append(player(pid, kind, team, cost, **extra))


def squad_arg(replace=None):
    replace = replace or {}
    return ",".join(str(replace.get(pid, pid)) for pid in SQUAD_IDS)


class FreeHit(unittest.TestCase):
    def test_uses_squad_from_before_the_free_hit(self):
        s = Scenario()
        s.history["chips"] = [{"name": "freehit", "event": 9}]
        s.elements += [player(100 + i, SHAPE[i], 6) for i in range(15)]
        s.picks[9] = picks([100 + i for i in range(15)], bank=0)
        s.picks[8] = picks(SQUAD_IDS, bank=12)
        out = s.run()
        self.assertEqual([r["id"] for r in out["squad"]], SQUAD_IDS)
        self.assertEqual(out["bank"], 1.2)
        self.assertIn("GW8", out["squad_source"])

    def test_free_hit_purchases_do_not_set_purchase_price(self):
        s = Scenario()
        s.history["chips"] = [{"name": "freehit", "event": 5}]
        s.elements[0]["now_cost"] = 60
        s.elements[0]["cost_change_start"] = 10
        s.transfers = [{"element_in": 1, "element_in_cost": 58, "event": 5, "time": "2026-01-01"}]
        out = s.run()
        self.assertEqual(out["squad"][0]["selling_price"], 5.5)  # bought 5.0, now 6.0


class Errors(unittest.TestCase):
    def test_unknown_team_gives_a_clear_message(self):
        with self.assertRaises(SystemExit) as caught:
            Scenario().run(team=123)
        self.assertIn("no team with ID 123", str(caught.exception))

    def test_late_joiner_is_asked_for_squad(self):
        s = Scenario()
        s.entry["started_event"] = 10
        s.picks = {}
        with self.assertRaises(SystemExit) as caught:
            s.run()
        self.assertIn("--squad", str(caught.exception))

    def test_late_joiner_with_squad_has_unlimited_transfers(self):
        s = Scenario()
        s.entry["started_event"] = 10
        s.picks = {}
        out = s.run("--squad", squad_arg(), "--bank", "2.0")
        self.assertIsNone(out["free_transfers_estimate"])
        self.assertIn("unlimited", out["squad_note"])
        self.assertEqual(out["bank"], 2.0)

    def test_missing_match_history_is_reported_not_fatal(self):
        out = Scenario().run()
        self.assertIsNone(out["squad"][0]["recent"])
        self.assertIn("No recent-match data", " ".join(out["data_gaps"]))


class Retries(unittest.TestCase):
    @staticmethod
    def http_error(code):
        return urllib.error.HTTPError("u", code, "x", {}, None)

    def test_retries_a_503_then_succeeds(self):
        response = io.BytesIO(b'{"ok": true}')
        with mock.patch("urllib.request.urlopen", side_effect=[self.http_error(503), response]), \
                mock.patch("time.sleep") as sleep:
            self.assertEqual(fpl.Source().get("x/"), {"ok": True})
        sleep.assert_called_once()

    def test_404_is_not_retried(self):
        with mock.patch("urllib.request.urlopen", side_effect=self.http_error(404)) as call:
            with self.assertRaises(fpl.NotFound):
                fpl.Source().get("x/")
        self.assertEqual(call.call_count, 1)

    def test_gives_up_with_a_readable_error(self):
        with mock.patch("urllib.request.urlopen", side_effect=self.http_error(503)), \
                mock.patch("time.sleep"):
            with self.assertRaisesRegex(fpl.FetchError, "HTTP 503"):
                fpl.Source().get("x/")


class SquadOverride(unittest.TestCase):
    def test_transfer_reduces_free_transfers_and_updates_bank(self):
        s = Scenario()
        s.add_candidate(50, 4, 6, cost=52)  # replaces Player15 (cost 50)
        out = s.run("--squad", squad_arg({15: 50}))
        self.assertEqual(out["free_transfers_estimate"], 0)
        self.assertEqual(out["bank"], 0.3)  # 0.5 + 5.0 - 5.2
        self.assertEqual(out["transfers_since_deadline"], ["Player50"])
        self.assertIsNone(out["hit_cost_already_taken"])

    def test_extra_transfers_show_the_hit(self):
        s = Scenario()
        s.add_candidate(50, 4, 6)
        s.add_candidate(51, 4, 6)
        out = s.run("--squad", squad_arg({15: 50, 14: 51}))
        self.assertEqual(out["hit_cost_already_taken"], 4)

    def test_explicit_bank_wins(self):
        s = Scenario()
        s.add_candidate(50, 4, 6)
        out = s.run("--squad", squad_arg({15: 50}), "--bank", "9.9")
        self.assertEqual((out["bank"], out["bank_source"]), (9.9, "--bank"))

    def test_pasted_list_with_prices_clubs_and_numbering_works(self):
        names = [f"{n}. Player{pid} (T{(pid - 1) % 5 + 1}) £5.0m" for n, pid in enumerate(SQUAD_IDS, 1)]
        self.assertEqual(fpl.squad_tokens("\n".join(names))[0], "Player1")
        out = Scenario().run("--squad", "\n".join(names))
        self.assertEqual(len(out["squad"]), 15)

    def test_every_bad_name_is_reported_at_once_with_suggestions(self):
        # Regression (Instinct's review): one bad name at a time made the paste step painful.
        s = Scenario()
        s.elements[2]["web_name"] = "Saliba"
        s.elements[3]["web_name"] = "Salah"
        bad = squad_arg({3: "Salibaa", 4: "Nobody"})
        with self.assertRaises(SystemExit) as cm:
            s.run("--squad", bad)
        msg = str(cm.exception)
        self.assertIn("Couldn't use 2 of the names", msg)
        self.assertIn("'Salibaa': no match. Closest: Saliba (T3, id 3)", msg)
        self.assertIn("'Nobody': no match.", msg)

    def test_shared_name_lists_the_choices_with_ids(self):
        s = Scenario()
        s.elements[0]["web_name"] = "Twin"
        s.elements[1]["web_name"] = "Twin"
        with self.assertRaises(SystemExit) as cm:
            s.run("--squad", squad_arg({1: "Twin", 2: "2"}))
        self.assertIn("'Twin' matches 2 players: Twin (T1, id 1), Twin (T2, id 2). Use the id.", str(cm.exception))

    def test_rejects_wrong_shape(self):
        s = Scenario()
        s.add_candidate(50, 1, 6)
        with self.assertRaises(SystemExit):
            s.run("--squad", squad_arg({15: 50}))


class SellingPrice(unittest.TestCase):
    def test_keeps_half_of_profit_rounded_down(self):
        self.assertEqual(fpl.selling_price(50, 53), 51)
        self.assertEqual(fpl.selling_price(50, 54), 52)

    def test_price_fall_is_taken_in_full(self):
        self.assertEqual(fpl.selling_price(50, 47), 47)

    def test_latest_purchase_counts(self):
        by_id = {1: player(1, 3, 1, cost=70)}
        log = [{"element_in": 1, "element_in_cost": 60, "event": 2, "time": "2026-01-01"},
               {"element_in": 1, "element_in_cost": 66, "event": 8, "time": "2026-02-01"}]
        self.assertEqual(fpl.purchase_prices([1], set(), by_id, log, set()), {1: 66})


class DiskCache(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.dir, True)

    def test_a_second_run_reads_the_cache_instead_of_fetching(self):
        with mock.patch("urllib.request.urlopen", return_value=io.BytesIO(b'{"n": 1}')) as call:
            fpl.Source(cache_dir=self.dir).get("event/3/live/")
            self.assertEqual(fpl.Source(cache_dir=self.dir).get("event/3/live/"), {"n": 1})
        self.assertEqual(call.call_count, 1)
        self.assertTrue(os.path.exists(os.path.join(self.dir, "event_3_live.json")))

    def test_pauses_between_requests_but_not_before_the_first(self):
        responses = [io.BytesIO(b"{}") for _ in range(3)]
        with mock.patch("urllib.request.urlopen", side_effect=responses), \
                mock.patch("time.sleep") as sleep:
            src = fpl.Source(pause=0.5)
            for path in ("a/", "b/", "a/", "c/"):
                src.get(path)
        self.assertEqual(sleep.call_count, 2)

    def test_query_strings_make_plain_file_names(self):
        self.assertEqual(fpl.saved_name("leagues-classic/314/standings/?page_standings=2"),
                         "leagues-classic_314_standings_page_standings_2.json")
        self.assertEqual(fpl.saved_name("entry/7/history/"), "entry_7_history.json")


class FreeTransfers(unittest.TestCase):
    def test_banks_up_to_the_cap(self):
        history = {"current": [], "chips": []}
        self.assertEqual(fpl.estimate_free_transfers(history, 1, 20), 5)

    def test_a_chip_week_neither_uses_nor_adds_one(self):
        # 1 at GW2, 2 at GW3; the Free Hit in GW3 keeps it at 2 for GW4; 3 for GW5.
        history = {"current": [{"event": 3, "event_transfers": 9}],
                   "chips": [{"name": "freehit", "event": 3}]}
        self.assertEqual(fpl.estimate_free_transfers(history, 1, 5), 3)

    def test_a_hit_after_a_free_hit(self):
        # Invented, shaped like the replay's managers: 2 free at GW3, both used, a Free Hit
        # in GW4, then two transfers in GW5 that cost 4. Only one was free, as the estimate
        # says; adding one for the chip week would have said two, and called the hit free.
        history = {"current": [{"event": 2, "event_transfers": 0}, {"event": 3, "event_transfers": 2},
                               {"event": 4, "event_transfers": 0},
                               {"event": 5, "event_transfers": 2, "event_transfers_cost": 4}],
                   "chips": [{"name": "freehit", "event": 4}]}
        self.assertEqual(fpl.estimate_free_transfers(history, 1, 3), 2)
        self.assertEqual(fpl.estimate_free_transfers(history, 1, 5), 1)

    def test_a_wildcard_week_carries_the_count_over(self):
        # 3 banked at GW4, Wildcard in GW4: still 3 at GW5, not 4.
        history = {"current": [], "chips": [{"name": "wildcard", "event": 4}]}
        self.assertEqual(fpl.estimate_free_transfers(history, 1, 4), 3)
        self.assertEqual(fpl.estimate_free_transfers(history, 1, 5), 3)

    def test_hits_floor_at_one(self):
        history = {"current": [{"event": 2, "event_transfers": 5}], "chips": []}
        self.assertEqual(fpl.estimate_free_transfers(history, 1, 3), 1)

    def test_cap_comes_from_game_settings(self):
        s = Scenario()
        s.history["current"] = []
        self.assertEqual(s.run()["free_transfers_estimate"], 5)


class Candidates(unittest.TestCase):
    def test_unaffordable_player_is_left_out(self):
        s = Scenario()
        s.add_candidate(50, 4, 6, cost=140, ep_next="15.0")
        s.add_candidate(51, 4, 6, cost=50)
        ids = [c["id"] for c in s.run()["candidates"]["FWD"]]
        self.assertEqual(ids, [51])

    def test_all_prices_keeps_them(self):
        s = Scenario()
        s.add_candidate(50, 4, 6, cost=140, ep_next="15.0")
        ids = [c["id"] for c in s.run("--all-prices")["candidates"]["FWD"]]
        self.assertEqual(ids, [50])

    def test_full_club_is_only_replaceable_from_within(self):
        s = Scenario()
        s.add_candidate(50, 3, 1)  # club 1 already has three players
        row = s.run()["candidates"]["MID"][0]
        self.assertEqual(row["can_replace"], ["Player11"])  # the club-1 midfielder

    def test_candidate_gets_form_verdict_and_owned_teammates(self):
        """Regression for GW12-13 (26 and 30 Nov 2026): the brief twice put Wirtz in while
        Barcola (same club) was in the squad, and Wirtz's returns were running well ahead of
        his chances. Candidates had neither a verdict nor a teammate list, so neither rule
        could be checked."""
        s = Scenario()
        s.add_candidate(50, 3, 2)  # club 2 holds Player2, Player7, Player12
        s.summaries[50] = {"history": [
            {"round": r, "minutes": 90, "total_points": 10, "goals_scored": 1, "assists": 1,
             "expected_goals": "0.3", "expected_assists": "0.2"} for r in range(6, 10)]}
        row = next(c for c in s.run("--all-prices")["candidates"]["MID"] if c["id"] == 50)
        self.assertEqual(row["same_club_in_squad"], ["Player2", "Player7", "Player12"])
        self.assertTrue(row["recent"]["underlying_last_4"]["verdict"].startswith("running hot"), row["recent"])

    def test_missing_candidate_history_is_a_data_gap(self):
        s = Scenario()
        s.add_candidate(50, 3, 6)
        out = s.run("--all-prices")
        row = next(c for c in out["candidates"]["MID"] if c["id"] == 50)
        self.assertIsNone(row["recent"])
        self.assertEqual(row["same_club_in_squad"], [])
        self.assertTrue(any("candidates" in g and "Player50" in g for g in out["data_gaps"]), out["data_gaps"])

    def test_ranking_rewards_later_fixtures(self):
        s = Scenario()
        s.add_candidate(50, 4, 6)
        s.add_candidate(51, 4, 7)
        s.fixtures = [f for f in s.fixtures if f["team_a"] != 6 or f["event"] == 10]
        for gw in range(11, 14):
            s.fixtures.append({"event": gw, "team_h": 7, "team_a": 8,
                               "team_h_difficulty": 2, "team_a_difficulty": 4})
        fixtures = s.fixtures
        rows = [fpl.projected_points(e, list(range(10, 14)), fixtures, 9) for e in s.elements[-2:]]
        self.assertGreater(rows[1], rows[0])

    def test_blank_scores_less_than_a_game(self):
        e = player(1, 3, 1)
        played = [{"event": 11, "team_h": 1, "team_a": 2,
                   "team_h_difficulty": 3, "team_a_difficulty": 3}]
        self.assertGreater(fpl.projected_points(e, [10, 11], played, 9),
                           fpl.projected_points(e, [10, 11], [], 9))


class RecentMatches(unittest.TestCase):
    @staticmethod
    def summary(minutes):
        return {"history": [{"round": n, "minutes": m, "total_points": 2}
                            for n, m in enumerate(minutes, 1)]}

    def test_falling_minutes_are_flagged(self):
        self.assertEqual(fpl.recent_matches(self.summary([90, 90, 90, 30, 20]))["minutes_trend"],
                         "falling")

    def test_steady_starter(self):
        self.assertEqual(fpl.recent_matches(self.summary([90, 90, 85, 90, 80]))["minutes_trend"],
                         "steady")

    def test_only_last_five_are_kept(self):
        self.assertEqual(len(fpl.recent_matches(self.summary([90] * 9))["matches"]), 5)

    def test_short_history_makes_no_claim(self):
        self.assertEqual(fpl.recent_matches(self.summary([90, 10]))["minutes_trend"],
                         "not enough matches")


class Underlying(unittest.TestCase):
    """Regression for GW11 (22 Nov 2026): the captain blanked and the brief couldn't say
    whether that was bad luck or bad form, because match xG/xA was never read."""

    @staticmethod
    def matches(xgi, returns=0, minutes=90, n=4):
        return {"history": [{"round": r, "minutes": minutes, "total_points": 2, "goals_scored": returns,
                             "assists": 0, "bonus": 0, "expected_goals": str(xgi), "expected_assists": "0.0"}
                            for r in range(1, n + 1)]}

    def test_chances_without_returns_is_bad_luck(self):
        u = fpl.recent_matches(self.matches(0.7), "FWD")["underlying_last_4"]
        self.assertTrue(u["verdict"].startswith("unlucky"), u)
        self.assertEqual(u["xgi"], 2.8)
        self.assertEqual(u["goals_assists"], 0)

    def test_few_chances_is_poor_form(self):
        u = fpl.recent_matches(self.matches(0.05), "MID")["underlying_last_4"]
        self.assertTrue(u["verdict"].startswith("poor form"), u)

    def test_returns_far_above_chances_is_running_hot(self):
        u = fpl.recent_matches(self.matches(0.3, returns=1), "FWD")["underlying_last_4"]
        self.assertTrue(u["verdict"].startswith("running hot"), u)

    def test_defenders_and_keepers_are_not_judged_on_xgi(self):
        u = fpl.recent_matches(self.matches(0.0), "DEF")["underlying_last_4"]
        self.assertIn("not judged", u["verdict"])

    def test_cameos_are_too_few_minutes(self):
        u = fpl.recent_matches(self.matches(0.0, minutes=20), "FWD")["underlying_last_4"]
        self.assertEqual(u["verdict"], "too few minutes to judge")

    def test_missing_xg_fields_make_no_claim(self):
        r = fpl.recent_matches({"history": [{"round": 1, "minutes": 90, "total_points": 2}] * 4}, "FWD")
        self.assertIsNone(r["underlying_last_4"])
        self.assertNotIn("xGI", r["matches"][0])

    def test_last_gameweek_adds_up_a_double(self):
        hist = self.matches(0.4, n=3)["history"]
        hist.append(dict(hist[-1]))  # two matches in round 3
        g = fpl.recent_matches({"history": hist}, "FWD", last_gw=3)["last_gw"]
        self.assertEqual((g["matches"], g["minutes"], g["xgi"]), (2, 180, 0.8))

    def test_blanking_captain_appears_in_the_review(self):
        s = Scenario()  # Player11 is a starting midfielder
        for p in s.picks[9]["picks"]:
            p["is_captain"] = p["element"] == 11
            p["is_vice_captain"] = p["element"] == 12
        s.summaries[11] = {"history": [{"round": r, "minutes": 90, "total_points": 2 if r == 9 else 8,
                                        "goals_scored": 0 if r == 9 else 1, "assists": 0, "bonus": 0,
                                        "expected_goals": "1.4", "expected_assists": "0.1"}
                                       for r in range(6, 10)]}
        review = s.run()["last_gw_review"]
        self.assertEqual(review["gw"], 9)
        self.assertEqual(review["captain"]["name"], "Player11")
        self.assertEqual((review["captain"]["points"], review["captain"]["xgi"]), (2, 1.5))
        self.assertIn("Player11", [b["name"] for b in review["blanks"]])


class ChipPlan(unittest.TestCase):
    """Chips expire at a set gameweek; the brief needs week-by-week facts to time them."""

    def run_plan(self, s):
        s.history["chips"] = []
        return s.run()["chip_plan"]

    def test_covers_every_week_to_the_chip_deadline(self):
        s = Scenario()
        plan = self.run_plan(s)
        self.assertEqual(plan["window"], "GW10-13")  # fixtures stop at 13 in the scenario
        self.assertEqual([w["gw"] for w in plan["weeks"]], [10, 11, 12, 13])
        self.assertIn("Wildcard", plan["chips_left"])

    def test_counts_doubles_and_blanks_for_the_squad(self):
        s = Scenario()
        s.fixtures.append({"event": 11, "team_h": 1, "team_a": 6, "team_h_difficulty": 2, "team_a_difficulty": 4})
        s.fixtures = [f for f in s.fixtures if not (f["event"] == 12 and 5 in (f["team_h"], f["team_a"]))]
        weeks = {w["gw"]: w for w in self.run_plan(s)["weeks"]}
        self.assertIn("T1", weeks[11]["double"])
        self.assertEqual(weeks[11]["squad_games"], 18)  # 15 + 3 team-1 players twice
        self.assertIn("T5", weeks[12]["blank"])
        self.assertEqual(len(weeks[12]["squad_blanks"]), 3)

    def test_unscheduled_fixtures_are_counted_per_club(self):
        s = Scenario()
        s.fixtures.append({"event": None, "team_h": 2, "team_a": 3, "team_h_difficulty": 3, "team_a_difficulty": 3})
        self.assertEqual(self.run_plan(s)["unscheduled_fixtures"], {"T2": 1, "T3": 1})

    def test_easy_games_list_captain_options(self):
        s = Scenario()
        for f in s.fixtures:
            if f["event"] == 10 and f["team_h"] == 1:
                f["team_h_difficulty"] = 2
        week = self.run_plan(s)["weeks"][0]
        # Team 1 holds players 1, 6, 11: only 11 is a midfielder or forward.
        self.assertEqual(week["captain_options"], ["Player11 v T2 (H) 2"])

    def test_no_plan_when_every_chip_is_used(self):
        s = Scenario()
        s.history["chips"] = [{"name": "wildcard", "event": 5}]
        self.assertIsNone(s.run()["chip_plan"])

    def test_fixture_run_counts_doubles_twice(self):
        fixtures = [{"event": 1, "team_h": 1, "team_a": 2, "team_h_difficulty": 2, "team_a_difficulty": 4},
                    {"event": 1, "team_h": 3, "team_a": 1, "team_h_difficulty": 3, "team_a_difficulty": 4},
                    {"event": 2, "team_h": 2, "team_a": 3, "team_h_difficulty": 3, "team_a_difficulty": 3}]
        self.assertEqual(fpl.fixture_run(1, 1, 4, fixtures, 38), {"games": 2, "avg_fdr": 3.0})
        self.assertEqual(fpl.fixture_run(1, 2, 4, fixtures, 38), {"games": 0, "avg_fdr": None})


class Rows(unittest.TestCase):
    def test_set_pieces_are_passed_through(self):
        s = Scenario()
        s.elements[0]["penalties_order"] = 1
        self.assertEqual(s.run()["squad"][0]["set_pieces"], {"penalties": 1})

    def test_new_fields_may_be_absent(self):
        s = Scenario()
        del s.elements[0]["expected_goal_involvements_per_90"]
        self.assertIsNone(s.run()["squad"][0]["xgi_per_90"])


class CaptainDefault(unittest.TestCase):
    """The default captain: the reliable starter the season rates highest."""

    def row(self, name, ppg, minutes=900, status="a", fixture="GW10: T2 (H) 3"):
        return {"name": name, "points_per_game": ppg, "minutes": minutes, "status": status,
                "fixtures": [fixture]}

    def test_highest_points_per_game_among_reliable_starters(self):
        squad = [self.row("Steady", 6.5), self.row("Hot", 5.0), self.row("Mid", 4.0)]
        out = fpl.captain_default(squad, last_gw=10)
        self.assertEqual(out["name"], "Steady")
        self.assertEqual([r["name"] for r in out["runners_up"]], ["Hot", "Mid"])

    def test_flagged_blank_or_part_time_players_are_skipped(self):
        squad = [self.row("Injured", 9.0, status="d"), self.row("Blank", 8.5, fixture="GW10: BLANK"),
                 self.row("Supersub", 8.0, minutes=400), self.row("Starter", 5.0)]
        self.assertEqual(fpl.captain_default(squad, last_gw=10)["name"], "Starter")

    def test_minutes_break_a_tie(self):
        squad = [self.row("Fewer", 6.0, minutes=700), self.row("More", 6.0, minutes=880)]
        self.assertEqual(fpl.captain_default(squad, last_gw=10)["name"], "More")

    def test_none_before_any_gameweek_or_when_no_one_qualifies(self):
        self.assertIsNone(fpl.captain_default([self.row("A", 5.0)], last_gw=0))
        self.assertIsNone(fpl.captain_default([self.row("A", 5.0, status="i")], last_gw=10))

    def test_snapshot_carries_the_default(self):
        s = Scenario()
        s.elements[13]["points_per_game"] = "7.1"  # Player14, a forward
        self.assertEqual(s.run()["captain_default"]["name"], "Player14")


if __name__ == "__main__":
    unittest.main()


class ReturnsFromInjury(unittest.TestCase):
    """v1.6.2. Regression for GW17 (25 Dec 2026): João Pedro, back from six gameweeks out and
    flagged 75%, never reached the candidates. Season minutes and form sank his ranking, and
    any flag dropped him."""

    def scenario(self, weeks):
        """weeks: {player id: [(minutes, points) for GW2..GW9]}; everyone else plays 90 for 3."""
        s = Scenario()
        for gw in range(2, 10):
            s.fixtures += [{"event": gw, "team_h": h, "team_a": h + 1, "team_h_difficulty": 3,
                            "team_a_difficulty": 3} for h in (1, 3, 5, 7)]
        for gw in range(2, 10):
            s.live[gw] = {e["id"]: (90, 3) for e in s.elements}
            for pid, rows in weeks.items():
                s.live[gw][pid] = rows[gw - 2]
        return s

    BACK = [(90, 6), (90, 6), (0, 0), (0, 0), (0, 0), (0, 0), (90, 8), (90, 8)]  # out GW4-7

    def test_returning_player_now_ranks_in_the_candidates(self):
        s = self.scenario({})
        s.add_candidate(50, 4, 6, minutes=500, form="1.0", points_per_game="7.0")
        s.add_candidate(51, 4, 6)  # steady, same club: 900 minutes, form 3.0, 3.0 a game
        for gw in range(2, 10):
            s.live[gw][51] = (90, 3)
        before = s.run("--all-prices", "--candidates", "1")["candidates"]["FWD"]
        self.assertEqual([c["id"] for c in before], [51])  # season figures: he sinks
        for gw, row in enumerate(self.BACK, 2):
            s.live[gw][50] = row
        after = s.run("--all-prices", "--candidates", "1")["candidates"]["FWD"]
        self.assertEqual([c["id"] for c in after], [50])
        sr = after[0]["since_return"]
        self.assertEqual((sr["label"], sr["returned_gw"], sr["missed_gameweeks"], sr["gameweeks"]),
                         ("since return", 8, 4, 2))
        self.assertEqual((sr["minutes_share"], sr["form"], sr["used"]), (1.0, 8.0, True))

    def test_75_percent_flag_is_kept_and_shown_50_is_dropped(self):
        s = self.scenario({})
        s.add_candidate(52, 4, 6, status="d", chance_of_playing_next_round=75,
                        news="Knee injury - 75% chance of playing")
        s.add_candidate(53, 4, 6, status="d", chance_of_playing_next_round=50,
                        news="Hamstring injury - 50% chance of playing")
        rows = {c["id"]: c for c in s.run("--all-prices")["candidates"]["FWD"]}
        self.assertIn(52, rows)
        self.assertEqual(rows[52]["flag"], "75%: Knee injury - 75% chance of playing")
        self.assertNotIn(53, rows)

    def test_one_gameweek_back_keeps_the_season_figures(self):
        s = self.scenario({50: [(90, 6)] * 3 + [(0, 0)] * 4 + [(90, 9)]})
        s.add_candidate(50, 4, 6, minutes=500, form="1.0", points_per_game="7.0")
        row = next(c for c in s.run("--all-prices")["candidates"]["FWD"] if c["id"] == 50)
        self.assertFalse(row["since_return"]["used"])
        e = next(e for e in s.elements if e["id"] == 50)
        self.assertEqual(row["projected_horizon"], fpl.projected_points(e, list(range(10, 14)), s.fixtures, 9))

    def test_back_from_injury_list(self):
        s = self.scenario({50: self.BACK, 54: [(0, 0)] * 7 + [(60, 2)],
                           55: [(0, 0)] * 3 + [(90, 2)] * 5})  # 55 came back in GW5: too long ago
        s.add_candidate(50, 4, 6, minutes=500, points_per_game="7.0",
                        status="d", chance_of_playing_next_round=75, news="Knee injury - 75% chance of playing")
        s.add_candidate(54, 3, 6, minutes=60, points_per_game="4.0")
        s.add_candidate(55, 3, 6, minutes=450, points_per_game="9.0")
        back = s.run()["back_from_injury"]
        self.assertEqual([r["name"] for r in back], ["Player50", "Player54"])
        self.assertTrue(back[0]["flag"].startswith("75%"))
        self.assertEqual(back[1]["since_return"]["returned_gw"], 9)
        self.assertFalse(back[0]["in_squad"])

    def test_a_blank_gameweek_is_not_a_missed_one(self):
        e = player(60, 4, 6)
        fixtures = [{"event": g, "team_h": 6, "team_a": 7, "team_h_difficulty": 3, "team_a_difficulty": 3}
                    for g in (2, 3, 5, 6)]  # GW4 is a blank for club 6
        weeks = {2: (0, 0), 3: (0, 0), 4: (0, 0), 5: (90, 5), 6: (90, 5)}
        self.assertIsNone(fpl.since_return(e, weeks, [2, 3, 4, 5, 6], fixtures))
        weeks[1] = (0, 0)
        fixtures.append({"event": 1, "team_h": 6, "team_a": 7, "team_h_difficulty": 3, "team_a_difficulty": 3})
        self.assertEqual(fpl.since_return(e, weeks, [1, 2, 3, 4, 5, 6], fixtures)["missed_gameweeks"], 3)

    def test_without_live_data_it_says_so(self):
        out = Scenario().run()
        self.assertIsNone(out["back_from_injury"])
        self.assertTrue(any("returns from injury" in g for g in out["data_gaps"]), out["data_gaps"])


class Chips(unittest.TestCase):
    """v1.7.0: the snapshot adds chip timing, a Free Hit squad, congestion and rotation."""

    def test_free_hit_expiring_this_week_is_built_and_timed(self):
        s = ReturnsFromInjury().scenario({})
        s.fixtures = [dict(f, id=i, kickoff_time=f"2026-{2 if f['event'] < 10 else 3:02d}-{f['event']:02d}T15:00:00Z")
                      for i, f in enumerate(s.fixtures, 1)]
        for pid in range(50, 70):  # a pool to build from
            s.add_candidate(pid, SHAPE[(pid - 50) % 15], 6 if pid < 53 else 1 + pid % 5, cost=45)
            for gw in range(2, 10):
                s.live[gw][pid] = (90, 3)
        s.write()
        boot_chips = [{"name": "freehit", "start_event": 2, "stop_event": 10}]
        path = os.path.join(s.dir, "bootstrap-static.json")
        with open(path, encoding="utf-8") as f:
            boot = json.load(f)
        boot["chips"] = boot_chips
        s.write = lambda: None  # keep the edited bootstrap
        with open(path, "w", encoding="utf-8") as f:
            json.dump(boot, f)
        out = s.run()
        self.assertEqual(out["chip_timing"], [{"chip": "Free Hit", "gw": 10, "expires": True,
                                               "why": "Expires this gameweek: play it anyway; free_hit picks "
                                                      "low-risk starters first."}])
        fh = out["free_hit"]
        self.assertEqual(len(fh["xi"]) + len(fh["bench"]), 15)
        self.assertLessEqual(fh["cost"], fh["budget"])
        self.assertIn("captain_default", fh)
        self.assertIn("T1", out["congestion"])
