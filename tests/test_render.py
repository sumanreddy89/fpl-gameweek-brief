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
        page = rb.render(snap(), {"roll": "<script>alert(1)</script>"})
        self.assertNotIn("<script>alert", page)
        self.assertIn("&lt;script&gt;", page)

    def test_unknown_player_is_marked_not_invented(self):
        page = rb.render(snap(), {"xi": ["Keeper", "Ghost"]})
        self.assertIn("Ghost", page)
        self.assertIn("not in data", page)

    def test_last_week_is_one_line_from_the_snapshot(self):
        page = rb.render(snap(), {})
        self.assertIn("GW11: captain Striker 2 pts, 1.08 xGI. Blanks: Back.", page)

    def test_form_exceptions_go_on_the_pitch_and_in_one_line(self):
        page = rb.render(snap(), {"xi": ["Keeper", "Striker"]})
        self.assertIn('<span class="tag luck">Unlucky</span>', page)
        self.assertIn("Striker unlucky (2.6 xGI, 1 goals and assists)", page)
        self.assertNotIn("Form check", page)

    def test_flags_go_on_the_pitch(self):
        s = snap()
        s["squad"][2]["status"], s["squad"][2]["chance_of_playing"] = "d", 50
        page = rb.render(s, {"xi": ["Keeper", "Middle", "Back"], "flags": [{"name": "Back", "short": "Benched", "text": "lost his place."}]})
        self.assertIn('<span class="tag ">Benched</span>', page)
        self.assertIn('<span class="tag ">50%</span>', page)  # from the snapshot, unflagged
        self.assertIn("<b>Back</b> lost his place.", page)
        self.assertNotIn("Squad flags", page)

    def test_captain_and_vice_armbands_on_the_pitch(self):
        page = rb.render(snap(), {"xi": ["Keeper", "Middle", "Striker"], "captain": {"name": "Striker"}, "vice": {"name": "Middle"}})
        self.assertIn('<span class="arm">C</span>', page)
        self.assertIn('<span class="arm v">V</span>', page)

    def test_incoming_transfer_found_in_candidates(self):
        page = rb.render(snap(), {"transfers": [{"out": "Striker", "in": "Newboy", "bank_after": 0.3, "confidence": "lean"}]})
        self.assertIn("£7.2m · T9", page)
        self.assertIn("Bank £0.3m after", page)

    def test_only_https_source_links(self):
        page = rb.render(snap(), {"sources": [{"label": "Bad", "url": "javascript:alert(1)"}, {"label": "Good", "url": "https://example.com"}]})
        self.assertNotIn("javascript:", page)
        self.assertIn('href="https://example.com"', page)

    def test_header_has_the_deadline_points_rank_bank_and_free_transfers_only(self):
        # The 22 Nov 2026 design kept team value and chips left in the header; the Dec 2026
        # layout moved chips to their own line and dropped team value. Per-player form and
        # bench fixtures stay.
        s = snap()
        s["team_value"] = 102.8
        s["chips"] = [{"chip": "Free Hit", "available": True}]
        for p in s["squad"]:
            p["form"] = 6.3
        page = rb.render(s, {"xi": ["Keeper"], "bench": ["Back"]})
        header = page[page.index('<header class="top">'):page.index("</header>")]
        self.assertIn("<b>600</b> pts", header)
        self.assertIn("<b>123,456</b> rank", header)
        self.assertIn("<b>£1.5m</b> bank", header)
        self.assertNotIn("team value", header)
        self.assertNotIn("chips left", header)
        self.assertIn("form 6.3", page)
        self.assertIn('<span class="bt"><i>1</i>Back <span class="fdr f2">', page)

    def test_what_to_do_comes_first(self):
        page = rb.render(snap(), {"captain": {"name": "Striker", "why": "Best fixture."}, "chip": {"call": "Hold"},
                                  "xi": ["Keeper"]})
        self.assertLess(page.index("What to do"), page.index("Your team"))
        self.assertIn('<span class="k">Chip</span><span class="v"><b>Hold</b>', page)

    def test_rolling_comes_first_and_moves_become_optional(self):
        # Regression (GW11): the brief pushed a transfer every week; rolling must read as the call.
        page = rb.render(snap(), {"roll": "Roll the transfer", "transfers": [{"out": "Striker", "in": "Newboy"}]})
        self.assertLess(page.index("Roll the transfer"), page.index("Newboy"))
        self.assertIn('<span class="k">Transfer</span><span class="v"><b>Roll</b>', page)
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


def solve_output():
    return {
        "gameweeks": [12, 13, 14, 15, 16],
        "recommendation": {"plan": 1, "plan_adjusted_gain": 4.8, "waiting_a_week_costs": 0.7},
        "plans": [{"adjusted_gain": 4.8, "hits": 0, "transfers": [
            {"out": "Striker", "in": "Newboy", "gain_drivers": {"minutes": 8.9, "points_per_match": 1.3, "fixtures": -0.1}}]}],
        "two_step": {
            "roll_then_next_gw": {"next_gw_transfers": [{"out": "Striker", "in": "Newboy"}], "adjusted_gain": 7.6},
            "plan_then_next_gw": {"next_gw_transfers": [], "adjusted_gain": 8.3},
            "price_watch": "Price watch for the roll path: Newboy is 97% of the way to a rise."},
    }


class TransfersSection(unittest.TestCase):
    def test_the_solver_numbers_sit_with_the_move(self):
        page = rb.render(snap(), {"transfers": [{"out": "Striker", "in": "Newboy", "reason": "red flag"}]}, solve_output())
        self.assertIn("Gain from minutes <b>+8.9</b>, points a match <b>+1.3</b>, fixtures <b>-0.1</b>", page)
        self.assertIn("Adjusted gain <b>+4.8</b> over 5 GWs", page)
        self.assertIn("Waiting a week costs <b>0.7</b>", page)
        self.assertIn('<li class="chosen"><span>Move now, then nothing next week</span><span class="pts">+8.3</span>', page)
        self.assertIn("Roll, then Striker → Newboy next week", page)
        self.assertIn("97% of the way to a rise", page)  # the solver's price watch, as nobody wrote one

    def test_a_second_transfer_shows_what_it_adds(self):
        out = solve_output()
        out["plans"][0]["transfers"].append({"out": "Middle", "in": "Keeper2", "gain_drivers": {"minutes": 4.0}})
        out["plans"][0]["adjusted_gain"] = 9.0
        out["recommendation"]["best_by_size"] = {"1": 4.8, "2": 9.0}
        page = rb.render(snap(), {"transfers": [{"out": "Striker", "in": "Newboy", "reason": "red flag"},
                                                {"out": "Middle", "in": "Keeper2", "reason": "red flag"}]}, out)
        self.assertIn("Transfer 2 adds <b>+4.2</b> over the best 1-transfer plan", page)

    def test_the_brief_price_line_wins_over_the_solver(self):
        page = rb.render(snap(), {"price_watch": [{"name": "Newboy", "text": "rises tonight."}]}, solve_output())
        self.assertIn("Newboy: rises tonight.", page)
        self.assertNotIn("97% of the way", page)

    def test_waiting_cost_only_for_the_recommended_plan(self):
        out = solve_output()
        out["recommendation"]["plan"] = "roll"
        page = rb.render(snap(), {"roll": "Roll.", "transfers": [{"out": "Striker", "in": "Newboy", "reason": "red flag"}]}, out)
        self.assertNotIn("Waiting a week costs", page)
        self.assertIn('<li class="chosen"><span>Roll, then', page)

    def test_empty_lines_and_sections_are_skipped(self):
        page = rb.render(snap(), {})
        for absent in ("Transfers</h2>", "Also this week", "<span class=\"k\">Price", "Top "):
            self.assertNotIn(absent, page)


class AlsoThisWeek(unittest.TestCase):
    def test_top_managers_get_one_line_marked_as_information(self):
        elite = {"managers": 200, "highlights": ["40% of the top 200 captained Striker."]}
        page = rb.render(snap(), {}, None, elite)
        self.assertIn('<span class="k">Top 200</span>40% of the top 200 captained Striker. Information, not a reason to move.', page)
        self.assertLess(page.index("Also this week"), page.index("Last week"))

    def test_outcomes_strip_under_last_week(self):
        page = rb.render(snap(), {}, None, None, {"strip": "GW11 top 60% · last 5 GWs top 40% · advice value not measured yet"})
        self.assertIn('<p class="strip1">GW11 top 60%', page)


def chip_snap(weeks, left):
    s = snap()
    s["chip_plan"] = {"window": f"GW12-{11 + weeks}", "chips_left": left, "note": "Provisional.",
                      "unscheduled_fixtures": {"T4": 1},
                      "weeks": [{"gw": 12 + i, "xi_avg_fdr": 3.4 if i == 0 else 2.5, "xi_games": 11, "bench_games": 4,
                                 "double": ["T1"] if i == 1 else [], "blank": []} for i in range(weeks)]}
    return s


class ChipPlan(unittest.TestCase):
    def test_plan_shows_near_the_deadline_with_each_chips_week(self):
        s = chip_snap(5, ["Triple Captain", "Bench Boost"])
        page = rb.render(s, {"chip_plan": [{"chip": "Triple Captain", "gw": 13, "on": "Striker v T2 (H)", "confidence": "lean"}]})
        self.assertIn("<b>Chip plan</b>", page)
        self.assertIn('<li class="wk has"><span class="gwn">GW13</span>', page)
        self.assertIn('class="mk d"', page)
        self.assertIn("Striker v T2 (H)", page)
        self.assertIn('class="ease f4"', page)  # 3.4 is a hard week
        self.assertIn("No week chosen yet for Bench Boost.", page)

    def test_warns_when_chips_outnumber_the_weeks(self):
        page = rb.render(chip_snap(2, ["Free Hit", "Bench Boost", "Triple Captain"]), {})
        self.assertIn("3 chips left and 2 gameweeks to the deadline", page)
        self.assertIn("1 will expire unused", page)

    def test_far_from_the_deadline_a_line_unless_a_chip_is_due(self):
        s = chip_snap(8, ["Bench Boost"])
        page = rb.render(s, {"chip_line": "Bench Boost left, to GW19; no week yet."})
        self.assertNotIn("<b>Chip plan</b>", page)
        self.assertIn('<span class="k">Chips</span>Bench Boost left, to GW19; no week yet.', page)
        page = rb.render(s, {"chip_plan": [{"chip": "Bench Boost", "gw": 13}]})
        self.assertIn("<b>Chip plan</b>", page)  # planned within two weeks

    def test_no_plan_without_chips_left(self):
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
        s["squad"][2]["club"] = "T9"  # Middle plays for Newboy's club
        move = {"out": "Striker", "in": "Newboy", "reason": "clearly better"}
        problems = rb.check_transfers(s, {"transfers": [move]})
        self.assertTrue(any("shares" in p and "Middle" in p for p in problems), problems)
        move["same_club"] = "Different roles: Middle is the set-piece taker, Newboy the striker."
        self.assertFalse([p for p in rb.check_transfers(s, {"transfers": [move]}) if "shares" in p])

    def test_swapping_teammates_is_fine(self):
        s = snap()
        s["squad"][3]["club"] = "T9"  # Striker and Newboy are teammates
        problems = rb.check_transfers(s, {"transfers": [
            {"out": "Striker", "in": "Newboy", "reason": "clearly better"}]})
        self.assertFalse([p for p in problems if "shares" in p], problems)

    def test_like_for_like_swap_with_other_teammates_owned_is_fine(self):
        """Regression for the GW15 solver run (9 Dec 2026): Calafiori -> Gabriel, Arsenal
        defender for Arsenal defender, was flagged because Konsa and Odegaard (Arsenal) are
        owned, though the Arsenal count and the Arsenal defenders stay the same."""
        s = snap()
        s["squad"][1]["club"] = s["squad"][2]["club"] = s["squad"][3]["club"] = "T9"
        problems = rb.check_transfers(s, {"transfers": [
            {"out": "Striker", "in": "Newboy", "reason": "clearly better"}]})
        self.assertFalse([p for p in problems if "shares" in p], problems)

    def test_second_player_from_a_club_in_one_line_needs_a_reason(self):
        s = snap()
        s["squad"][1]["club"] = s["squad"][2]["club"] = "T9"  # Back (DEF) and Middle (MID)
        s["candidates"]["DEF"] = [player("Newback", "DEF", club="T9")]
        problems = rb.check_transfers(s, {"transfers": [
            {"out": "Middle", "in": "Newback", "reason": "clearly better"}]})
        self.assertTrue(any("shares" in p and "Back" in p for p in problems), problems)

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
