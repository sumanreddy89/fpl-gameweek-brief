"""Offline tests for fpl_outcomes.py. Run: python3 -m unittest discover -s tests

All data here is synthetic: invented players on invented clubs and an invented manager.
"""

import contextlib
import io
import json
import os
import shutil
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "scripts"))
import fpl_outcomes as oc  # noqa: E402
import fpl_scorecard as sc  # noqa: E402

TEAM = 77
NOW = "2026-03-25T12:00:00Z"  # GW1-3 finished, GW4 under way
# Squad: GK 1-2, DEF 3-7, MID 8-12, FWD 13-15. Not owned: MID 16, FWD 17, DEF 18.
TYPE = {**{p: 1 for p in (1, 2)}, **{p: 2 for p in (3, 4, 5, 6, 7, 18)},
        **{p: 3 for p in (8, 9, 10, 11, 12, 16)}, **{p: 4 for p in (13, 14, 15, 17)}}
POS = {p: {1: "GK", 2: "DEF", 3: "MID", 4: "FWD"}[t] for p, t in TYPE.items()}


def lineup(xi, bench, captain, vice):
    return [{"element": p, "position": n, "is_captain": p == captain, "is_vice_captain": p == vice,
             "multiplier": 2 if p == captain else (1 if n <= 11 else 0)}
            for n, p in enumerate(xi + bench, 1)]


XI = [1, 3, 4, 5, 8, 9, 10, 11, 13, 14, 15]
BENCH = [2, 6, 7, 12]
BASE = lineup(XI, BENCH, captain=13, vice=8)


def stats(**special):
    """Everyone plays 90 minutes for 2 points unless named: p5=(0, 0) means 0 minutes."""
    out = {p: {"minutes": 90, "total_points": 2} for p in TYPE}
    for key, (minutes, points) in special.items():
        out[int(key[1:])] = {"minutes": minutes, "total_points": points}
    return out


class Scoring(unittest.TestCase):
    def test_plain_week_with_captain(self):
        self.assertEqual(oc.score(BASE, None, stats(p13=(90, 10)), POS), 9 * 2 + 2 + 20)

    def test_autosub_keeps_three_defenders(self):
        # A defender doesn't play. The first outfield sub is a midfielder (12 is third), but
        # the first bench outfielder (6) is a defender anyway: 6 comes on.
        self.assertEqual(oc.score(BASE, None, stats(p5=(0, 0), p6=(90, 6)), POS), 10 * 2 + 6 + 2)

    def test_autosub_skips_a_sub_that_breaks_the_formation(self):
        # Defenders 6 and 7 on the bench didn't play either, so midfielder 12 can't replace 5.
        s = stats(p5=(0, 0), p6=(0, 0), p7=(0, 0), p12=(90, 9))
        self.assertEqual(oc.score(BASE, None, s, POS), 10 * 2 + 2)

    def test_only_a_goalkeeper_replaces_a_goalkeeper(self):
        s = stats(p1=(0, 0), p2=(90, 3))
        self.assertEqual(oc.score(BASE, None, s, POS), 3 + 9 * 2 + 2 * 2)

    def test_vice_takes_the_armband_when_the_captain_doesnt_play(self):
        s = stats(p13=(0, 0), p8=(90, 7))
        # 13 is replaced by bench player 6 (2 points); 8 is doubled.
        self.assertEqual(oc.score(BASE, None, s, POS), 14 + 9 * 2 + 2)

    def test_chips(self):
        s = stats(p13=(90, 10), p12=(90, 5))
        self.assertEqual(oc.score(BASE, "3xc", s, POS), 9 * 2 + 2 + 30)
        self.assertEqual(oc.score(BASE, "bboost", s, POS), 9 * 2 + 2 + 20 + 2 + 2 + 2 + 5)


class Season:
    """Three finished gameweeks and one under way, written as saved API files."""

    def __init__(self):
        self.dir = tempfile.mkdtemp()
        self.live = {1: stats(), 2: stats(p13=(90, 10), p16=(90, 8)), 3: stats(p17=(90, 12)), 4: stats()}
        after_gw2 = lineup([1, 3, 4, 5, 8, 9, 10, 16, 13, 14, 15], BENCH, captain=13, vice=8)
        self.picks = {1: {"active_chip": None, "picks": BASE},
                      2: {"active_chip": None, "picks": after_gw2},
                      3: {"active_chip": None, "picks": after_gw2},
                      4: {"active_chip": None, "picks": after_gw2}}
        self.history = [
            # points are before hits; rank is the gameweek rank
            {"event": 1, "points": 40, "event_transfers": 0, "event_transfers_cost": 0, "rank": 100,
             "overall_rank": 100, "percentile_rank": 10},
            {"event": 2, "points": 46, "event_transfers": 1, "event_transfers_cost": 0, "rank": 300,
             "overall_rank": 150, "percentile_rank": 30},
            {"event": 3, "points": 24, "event_transfers": 0, "event_transfers_cost": 0, "rank": 600,
             "overall_rank": 250, "percentile_rank": 60},
            {"event": 4, "points": 12, "event_transfers": 0, "event_transfers_cost": 0, "rank": None,
             "overall_rank": None, "percentile_rank": None},
        ]

    def write(self):
        boot = {"total_players": 1000,
                "elements": [{"id": p, "web_name": f"Player{p}", "first_name": "T", "second_name": f"Player{p}",
                              "element_type": t, "team": 1, "selected_by_percent": "5.0"} for p, t in TYPE.items()],
                "events": [{"id": g, "deadline_time": f"2026-03-{g * 5:02d}T11:00:00Z", "finished": g < 4,
                            "data_checked": g < 4, "average_entry_score": 40} for g in range(1, 6)]}
        files = {"bootstrap-static": boot, f"entry_{TEAM}_history": {"current": self.history, "chips": []}}
        for g, data in self.picks.items():
            files[f"entry_{TEAM}_event_{g}_picks"] = data
        for g, s in self.live.items():
            files[f"event_{g}_live"] = {"elements": [{"id": p, "stats": v} for p, v in s.items()]}
        for name, data in files.items():
            with open(os.path.join(self.dir, name + ".json"), "w", encoding="utf-8") as f:
                json.dump(data, f)

    def run(self, *extra):
        self.write()
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            oc.main(["--team-id", str(TEAM), "--data-dir", self.dir, "--now", NOW, "--pause", "0", *extra])
        text = out.getvalue()
        if "--summary" in extra:
            return json.loads(text)
        return {r["gw"]: r for r in map(json.loads, text.splitlines())}


class Rows(unittest.TestCase):
    def setUp(self):
        self.s = Season()
        self.addCleanup(shutil.rmtree, self.s.dir, True)

    def test_outcome_fields(self):
        rows = self.s.run()
        o = rows[2]["outcome"]
        self.assertEqual((o["net"], o["gw_percentile"], o["overall_percentile"], o["vs_average"]), (46, 30.0, 15.0, 6))
        self.assertEqual(o["fpl_gw_percentile"], 30)
        self.assertIsNone(o["top_average"])

    def test_did_nothing_and_no_call(self):
        rows = self.s.run()
        self.assertIsNone(rows[1]["did_nothing"])  # no squad before GW1
        # GW2 with GW1's squad: 13 captained for 10, everyone else 2.
        self.assertEqual(rows[2]["did_nothing"], 10 * 2 + 20)
        # Selling 11 (2) for 16 (8) made 6.
        self.assertEqual(rows[2]["actual_minus_did_nothing"], 6)
        self.assertIsNone(rows[2]["followed"])
        self.assertIn("followed: no recorded call for GW2", rows[2]["missing"])

    def test_a_week_under_way_has_outcome_but_no_cause(self):
        row = self.s.run()[4]
        self.assertEqual(row["status"], "in progress")
        self.assertIsNone(row["did_nothing"])
        self.assertIn("the gameweek isn't finished", row["missing"][0])

    def test_followed_split_by_decision_and_execution(self):
        # The call was right on the transfer and wrong on the captain; the manager made the
        # transfer and kept his own captain.
        rows = self.s.run("--call", "GW2 · Captain: Player16 · Transfer: Player11 out, Player16 in")
        r = rows[2]
        self.assertEqual(r["decisions"], {"transfers": 6, "captain": -2})
        self.assertEqual((r["followed"], r["advice_value"], r["execution_gap"]), (44, 4, 2))
        self.assertEqual(r["execution"], {"transfers": True, "captain": False})
        self.assertIsNone(r["missing"])

    def test_an_old_roll_line_still_scores(self):
        r = self.s.run("--call", "GW3 · Captain: Player13 · Transfer: roll")[3]
        self.assertEqual((r["followed"], r["advice_value"], r["execution_gap"]), (24, 0, 0))

    def test_a_second_transfer_is_charged_a_hit(self):
        # GW3: one free transfer (GW2's was used), so the second costs 4.
        r = self.s.run("--call", "GW3 · Captain: Player13 · Transfer: Player15 out, Player17 in; "
                                 "Player12 out, Player9 in")[3]
        self.assertTrue(r["missing"][0].startswith("followed: 'Player9' doesn't match a player"))
        r = self.s.run("--call", "GW3 · Captain: Player13 · Transfer: Player15 out, Player17 in; "
                                 "Player7 out, Player18 in")[3]
        self.assertEqual(r["called_hits"], 1)
        self.assertEqual(r["decisions"]["transfers"], 10 - 4)
        self.assertEqual(r["execution"]["transfers"], False)
        self.assertEqual(r["execution"]["transfers_differ"]["called_but_not_owned"], ["Player17", "Player18"])
        r = self.s.run("--call", "GW3 · Captain: Player13 · Transfer: Player15 out, Player17 in; "
                                 "Player7 out, Player18 in · Hits: 0")[3]
        self.assertEqual(r["decisions"]["transfers"], 10)  # the line's own hit count wins

    def test_lineup_and_chip_steps(self):
        line = ("GW3 · Captain: Player13 · Vice: Player8 · Transfer: roll · Chip: Bench Boost · "
                "XI: Player1, Player3, Player4, Player5, Player8, Player9, Player10, Player16, Player13, "
                "Player14, Player15 · Bench: Player2, Player6, Player7, Player12 · Version: v9.9")
        self.s.live[3] = stats(p12=(90, 7))
        r = self.s.run("--call", line)[3]
        self.assertEqual(r["version"], "v9.9")
        self.assertEqual(r["decisions"], {"transfers": 0, "captain": 0, "lineup": 0, "chip": 2 + 2 + 2 + 7})
        self.assertEqual(r["execution"], {"transfers": True, "captain": True, "vice": True,
                                          "lineup": True, "chip": False})

    def test_a_transfer_in_is_matched_in_the_out_players_position(self):
        r = self.s.run("--call", "GW3 · Captain: Player13 · Transfer: Player12 out, Player17 in")[3]
        self.assertIn("same position", r["missing"][0])  # a forward can't replace a midfielder
        # Two players called Twin: the more-owned is a forward, but a defender is sold.
        write = self.s.write

        def renamed():
            write()
            path = os.path.join(self.s.dir, "bootstrap-static.json")
            with open(path) as f:
                boot = json.load(f)
            for e in boot["elements"]:
                if e["id"] in (17, 18):
                    e.update(web_name="Twin", second_name="Twin",
                             selected_by_percent="40.0" if e["id"] == 17 else "1.0")
            with open(path, "w") as f:
                json.dump(boot, f)
        self.s.write = renamed
        self.s.live[3] = stats(p18=(90, 9))
        r = self.s.run("--call", "GW3 · Captain: Player13 · Transfer: Player5 out, Twin in")[3]
        self.assertEqual(r["decisions"]["transfers"], 7)  # Player18, the defender: 9 for 2

    def test_a_wildcard_call_needs_the_whole_squad(self):
        r = self.s.run("--call", "GW3 · Captain: Player13 · Chip: Wildcard")[3]
        self.assertIn("needs the whole squad", r["missing"][0])

    def test_replay_mismatch_is_reported(self):
        self.s.history[2]["points"] = 25
        r = self.s.run()[3]
        self.assertTrue(any(m.startswith("check: replaying the real picks gives 24") for m in r["missing"]))

    def test_top_average_from_an_elite_output(self):
        path = os.path.join(self.s.dir, "elite.json")
        with open(path, "w") as f:
            json.dump({"gameweek": 2, "gameweek_finished": True, "average_points": 61.5, "managers": 200}, f)
        rows = self.s.run("--elite", path, "--top-average", "GW3=55")
        self.assertEqual((rows[2]["outcome"]["top_average"], rows[2]["outcome"]["vs_top_average"]), (61.5, -15.5))
        self.assertEqual(rows[3]["outcome"]["vs_top_average"], -31.0)


class Summary(unittest.TestCase):
    def setUp(self):
        self.s = Season()
        self.addCleanup(shutil.rmtree, self.s.dir, True)

    def test_too_few_weeks_is_never_a_trend(self):
        out = self.s.run("--summary", "--brief-since", "2")
        self.assertEqual((out["before"]["n"], out["after"]["n"]), (1, 2))
        self.assertTrue(out["verdict"].startswith("Too few gameweeks"))
        self.assertEqual(out["in_progress"], [4])
        self.assertEqual(out["followed_missing"], [1, 2, 3])
        self.assertEqual(out["strip"], "GW3 top 60% · advice value not measured yet")
        self.assertTrue(any("not the advice value" in c for c in out["caveats"]))

    def test_advice_value_and_decisions_add_up(self):
        out = self.s.run("--summary", "--call", "GW2 · Captain: Player16 · Transfer: Player11 out, Player16 in",
                         "--call", "GW3 · Captain: Player13 · Transfer: roll")
        self.assertEqual(out["brief_since"], 2)  # the first recorded call
        self.assertEqual(out["advice_value"], {"n": 2, "total": 4, "per_gw": 2.0})
        self.assertEqual(out["by_decision"]["captain"], {"points": -2, "n": 2, "followed": 1, "followed_of": 2})
        self.assertEqual(out["strip"], "GW3 top 60% · advice value +4 pts over 2 GWs")

    def test_verdict_rules(self):
        side = {"n": 8, "mean_vs_average": 0.0, "sd_vs_average": 4.0}
        self.assertTrue(oc.compare(side, dict(side, mean_vs_average=1.0))[1].startswith("Within noise"))
        self.assertTrue(oc.compare(side, dict(side, mean_vs_average=6.0))[1].startswith("Better"))
        self.assertTrue(oc.compare(side, dict(side, n=5, mean_vs_average=6.0))[1].startswith("Too few"))


class TransfersOverWeeks(unittest.TestCase):
    """Each recorded transfer scored over 3 and 5 gameweeks, made or skipped."""

    def setUp(self):
        self.s = Season()
        self.addCleanup(shutil.rmtree, self.s.dir, True)

    def test_each_transfer_over_the_weeks_played_so_far(self):
        rows = self.s.run("--call", "GW1 · Captain: Player13 · Transfer: Player11 out, Player16 in",
                          "--call", "GW3 · Captain: Player13 · Transfer: Player15 out, Player17 in")
        # GW1: called, but the manager made it a week later, so at the GW1 deadline it wasn't made.
        # Player16 scores 2, 8, 2 in GW1-3 and Player11 2 each week.
        gw1 = rows[1]["transfer_windows"][0]
        self.assertFalse(gw1["made"])
        self.assertEqual(gw1["next_3"], {"gameweeks": "GW1-3", "played": 3, "in_points": 12,
                                         "out_points": 6, "net": 6})
        self.assertEqual(gw1["next_5"]["played"], 3)  # GW4 is under way, GW5 not started
        # GW3: skipped; only GW3 has finished.
        gw3 = rows[3]["transfer_windows"][0]
        self.assertEqual((gw3["made"], gw3["next_3"]["gameweeks"], gw3["next_3"]["net"]), (False, "GW3-3", 10))

    def test_made_and_skipped_totals_leave_the_single_week_numbers_alone(self):
        calls = ["--call", "GW2 · Captain: Player16 · Transfer: Player11 out, Player16 in",
                 "--call", "GW3 · Captain: Player13 · Transfer: Player15 out, Player17 in; Player7 out, Player18 in"]
        out = self.s.run("--summary", *calls)
        weeks = out["transfers_over_weeks"]
        # GW2's move was made: GW2-3, 8 + 2 against 2 + 2.
        self.assertEqual(weeks["made"], {"calls": 1, "net_3": 6, "net_5": 6, "complete_3": 0, "complete_5": 0})
        # GW3's two moves were skipped: 12 - 2 and 2 - 2.
        self.assertEqual(weeks["skipped"], {"calls": 2, "net_3": 10, "net_5": 10, "complete_3": 0, "complete_5": 0})
        self.assertEqual(weeks["not_scored"], 0)
        self.assertNotIn("made_unknown", weeks)
        # The single-week advice value is what it was: GW2 +4, GW3 +10 - 4 for the hit.
        self.assertEqual(out["advice_value"]["total"], 4 + 6)

    def test_an_unknown_player_is_listed_not_scored(self):
        rows = self.s.run("--call", "GW3 · Captain: Player13 · Transfer: Player12 out, Player17 in")
        self.assertIn("same position", rows[3]["transfer_windows"][0]["missing"])
        out = self.s.run("--summary", "--call", "GW3 · Captain: Player13 · Transfer: Player12 out, Player17 in")
        self.assertIsNone(out["transfers_over_weeks"])

    def test_free_hit_swaps_are_not_scored_over_weeks(self):
        # A Free Hit's changes revert after one gameweek: its week is in the single-week
        # advice value, never in the 3- and 5-week transfer windows.
        line = "GW3 · Captain: Player13 · Transfer: Player15 out, Player17 in · Chip: Free Hit"
        self.assertIsNone(self.s.run("--call", line)[3].get("transfer_windows"))
        self.assertIsNone(self.s.run("--summary", "--call", line)["transfers_over_weeks"])
        self.assertIsNone(self.s.run("--call", "GW3 · Captain: Player13 · Transfer: Free Hit (one week) · "
                                     "Chip: Free Hit")[3].get("transfer_windows"))

    def test_a_roll_has_no_windows(self):
        self.assertIsNone(self.s.run("--call", "GW3 · Captain: Player13 · Transfer: roll")[3].get("transfer_windows"))


class CallLine(unittest.TestCase):
    def test_full_line(self):
        c = sc.parse_call("GW15 · Captain: Haaland · Vice: Salah · Transfer: A out, B in; C out, D in · Hits: 1 · "
                          "Chip: Triple Captain · XI: P1, P2 · Bench: P3, P4 · Version: v1.5-2-gabc")
        self.assertEqual(c["transfers"], [("A", "B"), ("C", "D")])
        self.assertEqual((c["vice"], c["hits"], c["chip"], c["version"]), ("Salah", 1, "3xc", "v1.5-2-gabc"))
        self.assertEqual((c["xi"], c["bench"]), (["P1", "P2"], ["P3", "P4"]))

    def test_old_line_has_no_new_fields(self):
        c = sc.parse_call("GW11 · Captain: Haaland · Transfer: Calvert-Lewin out, N.Jackson in")
        self.assertEqual(c["transfers"], [("Calvert-Lewin", "N.Jackson")])
        self.assertEqual([c[k] for k in ("vice", "xi", "bench", "chip", "hits", "version")], [None] * 6)

    def test_record_adds_the_version_and_prints_without_a_file(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            sc.main(["--team-id", "1", "--record", "GW3 · Captain: A · Transfer: roll"])
        line = out.getvalue().strip()
        self.assertTrue(line.startswith("GW3 · Captain: A · Transfer: roll · Version: "), line)
        self.assertEqual(sc.with_version("GW3 · Captain: A · Version: x"), "GW3 · Captain: A · Version: x")


if __name__ == "__main__":
    unittest.main()
