"""Offline tests for render_brief.py. Run: python3 -m unittest discover -s tests

Synthetic data only."""

import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "scripts"))
import render_brief as rb  # noqa: E402


def player(name, pos, club="T1", fixture="GW12: T2 (H) 2", recent=None, price=6.0):
    return {"name": name, "pos": pos, "club": club, "price": price, "fixtures": [fixture, "GW13: T3 (A) 4"],
            "recent": recent or {}}


def snap():
    striker = player("Striker", "FWD", recent={"underlying_last_4": {"xgi": 2.6, "goals_assists": 1, "verdict": "unlucky: chances are there, returns aren't"}})
    return {
        "team": {"name": "Test XI", "overall_points": 600, "overall_rank": 123456},
        "next_gameweek": 12, "bank": 1.5, "free_transfers_estimate": 1,
        "squad": [player("Keeper", "GK"), player("Back", "DEF"), player("Middle", "MID"), striker],
        "candidates": {"FWD": [player("Newboy", "FWD", club="T9", price=7.2)]},
        "last_gw_review": {"gw": 11, "captain": {"name": "Striker", "points": 2, "minutes": 90, "xgi": 1.08,
                                                  "form_verdict": "unlucky: chances are there, returns aren't"},
                           "blanks": [{"name": "Back", "points": 1, "minutes": 90, "xgi": 0.0, "form_verdict": "not judged"}]},
    }


class Render(unittest.TestCase):
    def test_agent_text_is_escaped(self):
        page = rb.render(snap(), {"headline": "<script>alert(1)</script>"})
        self.assertNotIn("<script>alert", page)
        self.assertIn("&lt;script&gt;", page)

    def test_unknown_player_is_marked_not_invented(self):
        page = rb.render(snap(), {"xi": ["Keeper", "Ghost"]})
        self.assertIn("Ghost", page)
        self.assertIn("not in data", page)

    def test_captain_review_uses_snapshot_numbers(self):
        page = rb.render(snap(), {})
        self.assertIn("Gameweek 11 review", page)
        self.assertIn("pts (×2 = 4)", page)
        self.assertIn("1.08", page)
        self.assertIn('class="chip luck"', page)

    def test_form_check_shows_chances_and_returns(self):
        page = rb.render(snap(), {"xi": ["Keeper", "Striker"]})
        self.assertIn("Form check", page)
        self.assertIn("2.6 / 1", page)

    def test_captain_and_vice_armbands_on_the_pitch(self):
        page = rb.render(snap(), {"xi": ["Keeper", "Middle", "Striker"], "captain": {"name": "Striker"}, "vice": {"name": "Middle"}})
        self.assertIn('<span class="arm">C</span>', page)
        self.assertIn('<span class="arm v">V</span>', page)

    def test_incoming_transfer_found_in_candidates(self):
        page = rb.render(snap(), {"transfers": [{"out": "Striker", "in": "Newboy", "bank_after": 0.3, "confidence": "lean"}]})
        self.assertIn("£7.2m · T9", page)
        self.assertIn("bank £0.3m after", page)

    def test_only_https_source_links(self):
        page = rb.render(snap(), {"sources": [{"label": "Bad", "url": "javascript:alert(1)"}, {"label": "Good", "url": "https://example.com"}]})
        self.assertNotIn("javascript:", page)
        self.assertIn('href="https://example.com"', page)

    def test_metrics_from_the_old_page_are_kept(self):
        # Regression (22 Nov 2026): the first version of the design dropped team value,
        # chips left, per-player form, the captain alternative and bench fixtures.
        s = snap()
        s["team_value"] = 102.8
        s["chips"] = [{"chip": "Free Hit", "available": True}, {"chip": "Wildcard", "available": False}]
        for p in s["squad"]:
            p["form"] = 6.3
        page = rb.render(s, {"xi": ["Keeper"], "bench": ["Back"], "captain_alt": {"name": "Middle"}})
        self.assertIn("£102.8m</b> team value", page)
        self.assertIn("Free Hit</b> chips left", page)
        self.assertIn("form 6.3", page)
        self.assertIn("Alt. captain", page)
        self.assertIn('<span class="bt"><i>1</i>Back <span class="fdr f2">', page)

    def test_rolling_comes_first_and_moves_become_optional(self):
        # Regression (GW11): the brief pushed a transfer every week; rolling must read as the call.
        page = rb.render(snap(), {"roll": "Roll the transfer", "transfers": [{"out": "Striker", "in": "Newboy"}]})
        self.assertLess(page.index("Roll the transfer"), page.index("Newboy"))
        self.assertIn('<span class="k">Optional</span>', page)
        self.assertIn(">Optional move</h2>", page)
        self.assertNotIn('<span class="k">Transfer</span><span class="v"><b>Striker', page)

    def test_wide_parts_scroll_instead_of_widening_the_page(self):
        # Safeguard: the chip strip is wider than a phone and must scroll inside its own box.
        # A clamped grid column stops it (or any wide part) from widening the whole page.
        page = rb.render(snap(), {})
        self.assertIn("main.wrap { display: grid; grid-template-columns: minmax(0, 1fr);", page)

    def test_one_free_transfer_is_singular(self):
        s = snap()
        s["free_transfers_estimate"] = 1
        self.assertIn("free transfer (est.)", rb.render(s, {}))

    def test_empty_brief_still_renders_closing_line(self):
        page = rb.render({"team": {}, "next_gameweek": 1}, {})
        self.assertIn("Reply in a chat with what you want to go with", page)


class TrackRecord(unittest.TestCase):
    def test_track_record_shows_calls_and_totals(self):
        card = {"calls": [
            {"gw": 10, "played": True, "captain": {"recommended": "Striker", "recommended_points": 2, "best_in_xi": "Back", "best_in_xi_points": 10},
             "transfers": [{"out": "A", "in": "B", "net": -7, "made": True}]},
            {"gw": 11, "played": True, "in_progress": True, "captain": {"recommended": "Striker"}, "transfers": []},
            {"gw": 12, "played": False}],
            "summary": {"captain_points": 2, "captain_best_possible": 10, "transfers_that_won": 0, "transfers_scored": 1, "transfer_net_points": -7},
            "note": "Hindsight."}
        page = rb.render(snap(), {}, card)
        self.assertIn("Track record", page)
        self.assertIn('<span class="net down">-7</span>', page)
        self.assertIn("live", page)
        self.assertNotIn("<td>12", page)
        self.assertIn("0 of 1 came out ahead", page)

    def test_no_track_record_without_a_scorecard(self):
        self.assertNotIn("Track record", rb.render(snap(), {}))


class ChipStrip(unittest.TestCase):
    def test_strip_marks_planned_chips_and_doubles(self):
        s = snap()
        s["chip_plan"] = {"window": "GW12-13", "chips_left": ["Triple Captain"], "note": "Provisional.",
                          "unscheduled_fixtures": {"T4": 1},
                          "weeks": [{"gw": 12, "xi_avg_fdr": 3.4, "xi_games": 11, "bench_games": 4, "double": [], "blank": []},
                                    {"gw": 13, "xi_avg_fdr": 2.5, "xi_games": 13, "bench_games": 4, "double": ["T1"], "blank": []}]}
        page = rb.render(s, {"chip_plan": [{"chip": "Triple Captain", "gw": 13, "on": "Striker v T2 (H)", "why": "Double.", "confidence": "lean"}]})
        self.assertIn("Chip plan", page)
        self.assertIn('<li class="wk has"><span class="gwn">GW13</span>', page)
        self.assertIn('class="mk d"', page)
        self.assertIn("Striker v T2 (H)", page)
        self.assertIn("T4 1", page)
        self.assertIn('class="ease f4"', page)  # 3.4 is a hard week

    def test_no_strip_without_chips_left(self):
        self.assertNotIn("Chip plan", rb.render(snap(), {}))


class TransferRules(unittest.TestCase):
    """Regression for GW11 (22 Nov 2026): the brief and the sample recommended buying
    N.Jackson on returns alone. The rules in SKILL.md are checked in code."""

    def snap_with(self, in_verdict, out_verdict):
        s = snap()
        s["candidates"]["FWD"][0]["recent"] = {"underlying_last_4": {"verdict": in_verdict}}
        s["squad"][3]["recent"] = {"underlying_last_4": {"verdict": out_verdict}}
        return s

    def test_move_without_a_reason_is_flagged(self):
        problems = rb.check_transfers(snap(), {"transfers": [{"out": "Striker", "in": "Newboy"}]})
        self.assertIn("no reason", problems[0])

    def test_buying_a_player_running_hot_is_flagged(self):
        s = self.snap_with("running hot: returns well above chances", "in line with chances")
        problems = rb.check_transfers(s, {"transfers": [{"out": "Striker", "in": "Newboy", "reason": "clearly better"}]})
        self.assertTrue(any("ahead of his chances" in p for p in problems), problems)

    def test_selling_an_unlucky_player_is_flagged(self):
        s = self.snap_with("in line with chances", "unlucky: chances are there, returns aren't")
        problems = rb.check_transfers(s, {"transfers": [{"out": "Striker", "in": "Newboy", "reason": "poor form"}]})
        self.assertTrue(any("has the chances" in p for p in problems), problems)

    def test_a_red_flag_outranks_form(self):
        s = self.snap_with("running hot: returns well above chances", "unlucky: chances are there, returns aren't")
        self.assertEqual(rb.check_transfers(s, {"transfers": [{"out": "Striker", "in": "Newboy", "reason": "red flag"}]}), [])

    def test_buying_a_teammate_of_an_owned_player_needs_a_reason(self):
        """Regression for GW12-13 (26 and 30 Nov 2026): Wirtz in, with Barcola from the same
        club already in the squad and not mentioned."""
        s = snap()
        s["candidates"]["FWD"][0]["same_club_in_squad"] = ["Middle"]
        move = {"out": "Striker", "in": "Newboy", "reason": "clearly better"}
        problems = rb.check_transfers(s, {"transfers": [move]})
        self.assertTrue(any("shares" in p and "Middle" in p for p in problems), problems)
        move["same_club"] = "Different roles: Middle is the set-piece taker, Newboy the striker."
        self.assertFalse([p for p in rb.check_transfers(s, {"transfers": [move]}) if "shares" in p])

    def test_swapping_teammates_is_fine(self):
        s = snap()
        s["candidates"]["FWD"][0]["same_club_in_squad"] = ["Striker"]
        problems = rb.check_transfers(s, {"transfers": [
            {"out": "Striker", "in": "Newboy", "reason": "clearly better"}]})
        self.assertFalse([p for p in problems if "shares" in p], problems)

    def test_candidate_without_match_data_cant_pass_the_form_rule(self):
        s = snap()
        s["candidates"]["FWD"][0]["recent"] = None
        problems = rb.check_transfers(s, {"transfers": [{"out": "Striker", "in": "Newboy", "reason": "clearly better"}]})
        self.assertTrue(any("no recent-match data" in p for p in problems), problems)

    def test_problems_show_on_the_page(self):
        page = rb.render(snap(), {"transfers": [{"out": "Striker", "in": "Newboy"}]})
        self.assertIn("Rule check:", page)

    def test_example_decisions_follow_the_rules(self):
        import json
        with open(os.path.join(os.path.dirname(__file__), "..", "examples", "brief.json"), encoding="utf-8") as f:
            brief = json.load(f)
        self.assertTrue(brief.get("roll"), "the example should show rolling as the default call")
        self.assertEqual(rb.check_transfers(snap(), brief), [])

    def test_sample_brief_does_not_recommend_a_rejected_move(self):
        with open(os.path.join(os.path.dirname(__file__), "..", "examples", "sample-brief.md"), encoding="utf-8") as f:
            text = f.read()
        rec = next(line for line in text.splitlines() if line.startswith("**Recommendation:"))
        self.assertIn("roll", rec.lower(), rec)
        self.assertNotIn("Calvert-Lewin → N.Jackson. Fairly strong call", text)


class BackFromInjury(unittest.TestCase):
    """v1.6.2: a flagged candidate shows his flag, and the back-from-injury line shows the
    flag and the since-return figures from the snapshot."""

    def snap(self):
        s = snap()
        s["candidates"]["FWD"][0].update(flag="75%: Knee injury - 75% chance of playing")
        s["back_from_injury"] = [{"name": "Newboy", "flag": "75%: Knee injury - 75% chance of playing",
                                  "since_return": {"used": True, "minutes_share": 0.52, "form": 9.0}}]
        return s

    def test_flag_shown_next_to_incoming_player(self):
        page = rb.render(self.snap(), {"transfers": [{"out": "Striker", "in": "Newboy", "reason": "red flag"}]})
        self.assertIn('<span class="chip poor" title="75%: Knee injury - 75% chance of playing">75%</span>', page)
        self.assertIn("Flag: 75%: Knee injury", page)

    def test_back_from_injury_line(self):
        page = rb.render(self.snap(), {"back_from_injury": [{"name": "Newboy", "text": "Trained on Friday."}]})
        self.assertIn("Back from injury", page)
        self.assertIn("since return: 52% of minutes, form 9.0", page)
        self.assertIn("Trained on Friday.", page)

    def test_unflagged_player_has_no_chip(self):
        page = rb.render(snap(), {"transfers": [{"out": "Striker", "in": "Newboy"}]})
        self.assertNotIn('chip poor" title=', page)


class FreeHitPage(unittest.TestCase):
    """v1.7.0: in a Free Hit week the page shows the 15 and who's kept, and the captain rule
    applies to the Free Hit squad's default."""

    def snap(self):
        s = snap()
        s["captain_default"] = {"name": "Striker"}
        row = lambda n, pos, kept, risk=None: {"name": n, "pos": pos, "cost": 5.0, "estimate": 4.2,  # noqa: E731
                                               "kept": kept, "rotation_risk": risk}
        s["free_hit"] = {"gameweek": 12, "budget": 99.5, "cost": 99.1, "kept": ["Keeper"],
                         "xi": [row("Keeper", "GK", True), row("Newboy", "FWD", False, "high")],
                         "bench": [row("Sub", "GK", False)], "captain_default": "Newboy",
                         "estimate": {"xi": 60.1, "bench": 10.0, "current_squad_xi": 52.0, "three_swaps_xi": 55.5},
                         "note": "Estimates, not a forecast."}
        return s

    def test_clean_sheet_chance_next_to_defenders(self):
        s = snap()
        s["squad"][1]["clean_sheet_next"] = 0.34
        page = rb.render(s, {"xi": ["Keeper", "Back"]})
        self.assertIn('<small class="fm">CS 34%</small>', page)
        s["free_hit"] = self.snap()["free_hit"]
        s["free_hit"]["xi"][0]["clean_sheet"] = 0.41
        self.assertIn("est. 4.2 · CS 41%", rb.render(s, {"chip": {"call": "Free Hit"}}))

    def test_free_hit_squad_shown_only_when_played(self):
        brief = {"chip": {"call": "Free Hit this week"}, "captain": {"name": "Newboy", "confidence": "lean"}}
        page = rb.render(self.snap(), brief)
        self.assertIn("Free Hit squad", page)
        self.assertIn('<b>Keeper</b> <span class="small">GK · £5.0m · est. 4.2</span> <span class="chip luck">kept</span>', page)
        self.assertIn("rotation: high", page)
        self.assertIn("XI estimate 60.1, against 52.0 for your squad now and 55.5 with three transfers", page)
        self.assertEqual(rb.check_captain(self.snap(), brief), [])  # Newboy is the Free Hit default
        self.assertNotIn("Free Hit squad", rb.render(self.snap(), {"chip": {"call": "Hold"}}))


class CaptainRule(unittest.TestCase):
    """A captain other than the snapshot's default needs a strong case with a named reason."""

    def snap(self):
        s = snap()
        s["captain_default"] = {"name": "Striker", "points_per_game": 6.4}
        return s

    def test_default_captain_passes(self):
        self.assertEqual(rb.check_captain(self.snap(), {"captain": {"name": "striker", "confidence": "lean"}}), [])

    def test_lean_switch_is_flagged(self):
        problems = rb.check_captain(self.snap(), {"captain": {"name": "Middle", "confidence": "lean",
                                                              "over_default": "Easier fixture."}})
        self.assertEqual(len(problems), 1)
        self.assertIn("rated lean", problems[0])
        page = rb.render(self.snap(), {"captain": {"name": "Middle", "confidence": "lean"}})
        self.assertIn("<b>Rule check:</b> Captain Middle over the default, Striker", page)

    def test_strong_switch_needs_a_named_reason(self):
        brief = {"captain": {"name": "Middle", "confidence": "strong"}}
        self.assertEqual(len(rb.check_captain(self.snap(), brief)), 1)
        brief["captain"]["over_default"] = "Two games this gameweek; Striker has one."
        self.assertEqual(rb.check_captain(self.snap(), brief), [])
        self.assertIn("Over the default, Striker: Two games", rb.render(self.snap(), brief))

    def test_older_snapshot_without_a_default_is_not_checked(self):
        self.assertEqual(rb.check_captain(snap(), {"captain": {"name": "Middle", "confidence": "lean"}}), [])


if __name__ == "__main__":
    unittest.main()
