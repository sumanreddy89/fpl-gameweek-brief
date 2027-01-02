# Changelog

What changed, newest first. Releases are tagged; the Claude app gets a change only when a new release ZIP is uploaded, while Claude Code and scheduled routines get `main` directly.

## v1.7.1 (2 Jan 2027)

**How the brief decides**
- **Goalkeepers and defenders ranked by clean-sheet chance in ordinary transfers too.** Their `projected_horizon`, which sorts the transfer candidates, is now the same estimate the chip weeks use, summed over the horizon: appearance points plus clean-sheet chance against each opponent (the club's goals conceded per game against the opponent's goals scored per game, home or away), plus attacking returns from xGI per 90, scaled by FPL's chance of playing next gameweek and by the start rate on short rest. Points per game no longer drives it, so a defender with high points per game and hard fixtures now ranks below one with easy fixtures. Midfielders and forwards are unchanged. On the live GW20 snapshot the defender list changes (Bogle first; Elvedi, first before, drops out of the top six) and the captain default and chip plan don't.

**Is the brief working?**
- **A Free Hit week isn't scored as transfers.** `fpl_scorecard.py` scored any swaps on a `Chip: Free Hit` line over three gameweeks, like normal transfers, though a Free Hit's changes revert after one. They're now scored for the Free Hit's gameweek only (`free_hit: true`), totalled apart in `summary.free_hit_net_points`, and kept out of `transfer_net_points` and `transfers_scored`. A Wildcard's moves still count over three gameweeks. `fpl_outcomes.py` already left Free Hit weeks out of its 3- and 5-gameweek windows (the week itself is in the single-week advice value); a test now holds it there.
- SKILL.md: in a Free Hit week, the call line records `Transfer: Free Hit (one week) · Chip: Free Hit` in place of the swaps.

## v1.7.0 (1 Jan 2027)

For the second-half chips, from GW20. Transfers outside chip weeks are unchanged.

**How the brief decides**
- **Free Hit builds the whole squad.** The snapshot's `free_hit` is the best one-week 15 from scratch, not a few swaps. The budget is the squad's selling value plus the bank, less £0.5m because selling prices are estimates. Owned players count at their selling price. It keeps 2/5/5/3, at most 3 per club and a valid XI, maximises the XI's one-week estimate and gives the bench a weight of 0.1. Players running hot (returns well above chances over their last 4 appearances) aren't bought. The captain rule applies to the Free Hit squad's own `captain_default`. On the page, a Free Hit week shows the 15, who's kept from the squad, and the XI estimate against the current squad and against three ordinary transfers.
- **Congestion and rotation risk.**
  - `congestion`: for each club, days since its last Premier League game, days to its next, and the rest before it, from FPL's kickoff times. FPL lists no cup or European games, so SKILL.md searches the week's fixtures when a club looks crowded and names the source.
  - Per player, `rotation`: how often he started his club's recent games on 3 or fewer days' rest (the last 8 gameweeks), as low (80%+), medium (50%+) or high, or "not enough data" under 3 such games.
  - `chip_plan` weeks list the squad's `crowded_clubs` and `rotation_risks`.
- **Chip timing.** `chip_timing` suggests a week for Bench Boost (the 15's highest one-week total) and Triple Captain (the default captain's best week), leaving out weeks where 2 or more of the 15, or the captain, play on short rest with high rotation risk, and says which weeks it left out and why. Neither takes the window's last week, and they don't share one. A chip that expires this gameweek is played anyway, with rotation-safe picks: the best low-risk captain for Triple Captain, the rotation risks to bench or sell for Bench Boost. A Free Hit in a crowded week picks low-risk starters first, because a short-rest game counts at the player's short-rest start rate.
- **Goalkeepers and defenders by clean-sheet chance.** In these chip estimates, a goalkeeper or defender is rated mainly by his clean-sheet chance: his club's goals conceded per game (at home or away, as the game is) against the opponent's goals scored per game (at its venue), and a clean sheet is exp(−expected goals against). Points per game isn't used for them; their own xGI per 90 adds attacking returns. Squad and candidate rows carry `clean_sheet_next`, shown as "CS 34%" next to each goalkeeper and defender on the pitch and in the Free Hit squad. Candidate ranking outside chip weeks is unchanged.
- The helpers are in a new stdlib module, `scripts/fpl_chips.py`. They need no extra requests: they use the fixture list and the live data the snapshot already reads.

## v1.6.2 (28 Dec 2026)

**How the brief decides**
- **Players back from injury reach the transfer list.** In GW17 João Pedro, back after six gameweeks out and flagged 75%, never showed up as a target: any flag dropped a candidate, and his season minutes and form sank his ranking. Now:
  - Candidates flagged 75% stay in, and their flag (`flag`, such as "75%: Knee injury - 75% chance of playing") is shown next to the name on the page. 50% and below are still left out.
  - For a player who missed 3 or more gameweeks in a row (gameweeks his club played) and has played since, the minutes share and form in the ranking come only from the games since his return, once there are at least 2 of them; before that the season figures stand. The snapshot labels them `since_return` ("since return").
  - A new `back_from_injury` list: players who played in one of the last two gameweeks after 3 or more on 0 minutes, best points per game (per appearance, so when fit) first, with their flag, the since-return figures and who they could replace. SKILL.md searches team news for the top 3, shows them as a "Back from injury" line, and offers one as a transfer only if team news confirms he's fit to start. The page has a "Back from injury" section.
  - The snapshot reads `event/<gw>/live/` for the last 8 finished gameweeks for this (8 requests, about 0.5 MB each). If they can't be read, it says so in `data_gaps` and the list is missing.
- Unchanged: the running-hot and unlucky guards, the captain rule (`captain_default` still uses season minutes) and the chip logic. A long absence for any reason (dropped, suspended) also counts as a return.

**Docs**
- README: one recommended route to a first brief (Claude app upload) as numbered steps, then short limits and one "More" section. The install-route comparison, mini-league maths and "Is the brief working?" moved to `docs/INSTALL.md`, `docs/MINI-LEAGUES.md` and `docs/IS-THE-BRIEF-WORKING.md`. "Try it in 2 minutes" is now "Get your first brief": no time claim until someone has been timed. "What you get" is folded into the first line; the full list, "What's inside" and the script options moved to `docs/WHATS-INSIDE.md`. The upload step names the new **Plugins → Add → Upload plugin** path, with the older **Customize → Skills** path as a fallback, and the first prompt names a city so the deadline shows in local time.

## v1.6.1 (17 Dec 2026)

**Safety**
- **Recommendations only, even if asked.** SKILL.md no longer allows a change the manager asks for and confirms: the skill never signs in to FPL and never makes transfers, captain changes or chip plays. If asked, it says so and tells the manager to make the change in the FPL app. The brief's closing line now says the same ("I'll check it with you. You make the changes in the FPL app."), and the README, the scheduling prompt, the sample brief and the closing-line eval grader match.

**Is the brief working?**
- **The default and the alternative captain are recorded.** A call line can now carry `Default:` (the snapshot's `captain_default`) and `Alternative:` (the captain alternative the brief showed). `fpl_scorecard.py` reports each gameweek's points for the captain picked, the default and the alternative, and `summary.captain_vs_default` totals them with the alternative's mean lead and its standard error, for the method log's reversal test. Older lines without the fields still read.

## v1.6 (16 Dec 2026)

**How the brief decides**
- **Default captain.** The snapshot names `captain_default`: the reliable starter the season rates highest (available, a game this gameweek, 70% or more of the season's minutes, then the most points per game; last week's points and form don't count). The brief moves the armband to someone else only when that case is rated strong and the reason is named in `over_default`; otherwise the other player is shown as the alternative. The renderer's rule check flags a captain other than the default below strong, or without a reason. In GW14 and GW15 the brief captained Barnes on a lean (2 and 3 points) over Haaland (6 both times), and the points backtest found one week's points among starters close to chance.
- `docs/METHOD-LOG.md`: one row per change to how the brief decides, with the evidence and what would reverse it.

**Is the brief working?**
- **Transfers over several weeks.** The advice value credits a transfer only in the week it's made. `fpl_outcomes.py` now lists each recorded transfer with points for the player in and the player out over the next 3 and 5 gameweeks played so far, and whether the manager made it. `--summary` totals them for calls made and calls skipped (`transfers_over_weeks`). The single-week totals are unchanged, so earlier numbers still compare. No extra requests: it uses the live data the script already reads.

## v1.5.1 (9 Dec 2026)

**Docs**
- The README example image and `examples/brief.json` show the deadline in London time (18:30) instead of the author's local time. Only the image's heading was re-rendered; the rest is unchanged.
- `docs/EXAMPLE-IMAGE.md`: how the example image is made, and to keep its snapshot and settings outside the repo so it can be re-rendered.
- README: "What you get" lists the track record of past calls and the weekly check of whether the brief is working.

## v1.5 (9 Dec 2026)

**Fixes**
- Free transfers were overstated by one after a Wildcard or Free Hit. The estimate added a free transfer in the chip week, but FPL carries the count over unchanged. This affects managers in the gameweek after one of those chips, and every week after it until their transfers fall back to 1 or reach the cap. The brief could call a second transfer free when it costs 4 points. Checked against 26 managers' public histories: the old estimate was too high in all 5 weeks where a hit followed a chip, and the fixed one matches the hits paid in all 300 manager-weeks.

**Is the brief working?**
- `fpl_outcomes.py` prints one JSON line per gameweek. Each line has the outcome (points after hits; gameweek and overall rank and percentile; against the gameweek average, and the top managers' average when recorded) and the cause (Actual, Did nothing, Followed, the advice value split by decision, the execution gap, and whether each decision was followed). `--summary` adds the rolling percentile, before and after the brief with sample sizes and a strict rule for calling a gap, totals by decision and version, and a strip for the brief. Calls come from arguments or a file; nothing is stored.
- Call lines can now record the vice-captain, every transfer, hits, chip, XI and bench, and the repo version (`--record` adds it, and prints the line when there's no file). Older lines still read.
- The snapshot's API reader can cache responses on disk and pause between requests. Both are off unless a script asks for them; the brief's data and choices are unchanged.

## v1.4 (1 Dec 2026)

**Transfer checks**
- Transfer candidates now carry the same luck-vs-form verdict as the squad (`recent.underlying_last_4`), so the "never buy a player running hot" rule can be checked on the incoming player. It was blind before: in GW13 it let Wirtz through (5 goal involvements on 2.78 xGI).
- Candidates list `same_club_in_squad`. The renderer's rule check flags a move that brings in a teammate of an owned player unless the brief explains why in `same_club`. GW12 and GW13 put Wirtz in twice without mentioning Barcola, already owned at the same club.
- A candidate with no match data is a data gap and fails the form check, instead of passing silently.

## v1.3 (22 Nov 2026)

**Scheduling and setup**
- `docs/SCHEDULING.md`: a ready-to-paste routine prompt, setup steps, how to tell it ran, and what happens when a deadline moves or a run is missed.
- `fpl_daily.py --calls-file`: skips a brief already written for the gameweek, and writes a late brief 1–6 hours before the deadline if the evening run was missed. Reports `brief_window_utc`.
- README: a table of what each install route gives (Claude app, Claude Code, scheduled routine).
- `--squad` accepts a pasted list (new lines or commas, with prices, clubs and numbering) and reports every name it can't match at once, with the closest names and ids.
- CI runs `ruff` alongside the tests.

**Evals** (#11)
- Skill evals on invented saved FPL data; `evals/README.md` explains them (#14).

**Track record** (#16, #17)
- `fpl_scorecard.py` scores past calls against real points: captain against the best starter, each transfer over three gameweeks, and whether the manager made it.
- `--record` keeps a call log; the brief records its call after publishing and shows a Track record table.

**Chip plan** (#15)
- `chip_plan` in the snapshot: every gameweek to the chip deadline with doubles, blanks, XI and bench difficulty, easy captain games, and unscheduled fixtures. Each player gets 4- and 6-gameweek fixture runs.
- The brief gives a provisional week for every remaining chip; the page shows them as a strip.

**Better decisions** (#12, #13, #14)
- The last gameweek is reviewed first: each blank is marked unlucky, poor form or running hot, from goals and assists against expected goal involvement.
- Rolling is the default transfer call. A move needs a named reason (red flag, poor form, clearly better), and the rules are checked in code.
- Team-news searches include the season and gameweek; one free expert source per blank.

**One design** (#12, #17)
- `render_brief.py` draws every brief the same way: your moves with confidence, the review, the XI on a pitch, form bars, chip plan, track record and sources. New README image.

## v1.2.1 (9 Nov 2026)
- The sample brief and image use real FPL data (#10).

## v1.2 (9 Nov 2026)
- Mini-league analysis leads with forward-looking gaps, shown as facts, plus an after-deadline view (#5–#7).
- README, sample brief, docs and image brought up to date (#4, #8, #9).

## v1.1.1 (9 Nov 2026)
- One daily routine instead of runs that schedule the next one (#3).

## v1.1 (9 Nov 2026)
- Mini-league pick analysis and daily price alerts (#2). Fix for the squad after a Free Hit, and the data the brief needs (#1).

## v1.0 (23 Oct 2026)
- First release: the skill and `fpl_snapshot.py`.
