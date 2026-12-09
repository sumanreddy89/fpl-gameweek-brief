# Changelog

What changed, newest first. Releases are tagged; the Claude app gets a change only when a new release ZIP is uploaded, while Claude Code and scheduled routines get `main` directly.

## Unreleased

**Docs**
- The README example image and `examples/brief.json` show the deadline in London time (18:30) instead of the author's local time. Only the image's heading was re-rendered; the rest is unchanged.
- `docs/EXAMPLE-IMAGE.md`: how the example image is made, and to keep its snapshot and settings outside the repo so it can be re-rendered.

**The brief page**
- The page leads with what to do: transfer or roll, captain, vice and chip, each with a confidence and a one-line reason. Only the deadline, points and rank, bank and free transfers sit above it.
- Flags go on the pitch as a short tag on the player, with one sentence underneath. Form shows only where returns and chances disagree, as a tag and one line.
- The solver plans, transfers in detail and the form check are one Transfers section. It holds the move with its bank sums, the plan's adjusted gain, what waiting a week costs, what drives the gain, and the roll-or-move paths.
- "Also this week" gives a line each for chips and the top managers. The chip plan, with each chip's week, shows when a chip is due within two weeks or the chip deadline is six gameweeks away or fewer with a chip unused. It warns when more chips are left than gameweeks.
- Last week is one line, followed by the outcomes strip. The track-record table moved to `fpl_outcomes.py`'s full report.
- The solver's recommendation carries `best_by_size`, the best adjusted gain for each number of transfers. The page shows what a second transfer adds over the best smaller plan.
- `render_brief.py` takes `--solve`, `--elite` and `--outcomes`, and no longer takes `--scorecard`. Sections with nothing to say are left out.
- SKILL.md defines "clearly better" through the solver's adjusted gain. Team news can override the solver either way, and when it does it must be named.

**Evals**
- The eval data has finished-gameweek fixtures and live files in the API's full shape (per-fixture explain, expected goals and assists, the points broken down). The projections, solver and outcome scoring now run on it, with minutes and points unchanged. The fixture list runs to GW38, so the chip plan no longer reads missing fixtures as blanks. Three new graders cover the layout. Grader 03 asks for a bank sum on recommended transfers only. Grader 11 accepts a short chip list when the chip deadline is near. `evals/save_traces.py` keeps each run's trace next to its results.

**Backtest**
- `fpl_backtest.py` scores points predictions on gameweeks already played: every regular player's points from earlier gameweeks only, 1 to 5 weeks ahead, by mean absolute error, RMSE, bias and rank correlation. It scores the snapshot's `projected_horizon` heuristic (with form, points per game and minutes rebuilt as they stood at each deadline; the rebuild matches FPL's own figures exactly), two "last 4" averages, and "everyone scores 2" as a floor any model must beat. One request per gameweek (`event/<gw>/live/`), no per-player histories.
- The shared fetcher can cache live responses on disk and pause between requests (`Source(cache_dir=..., pause=...)`).

**Projections**
- `fpl_model.py` projects each player's expected points per fixture from expected minutes, xG and xA per 90, clean-sheet chance from club xG for and against, and FPL's scoring rules for saves, goals conceded, defensive contribution, bonus and cards. Rates and club strength are shrunk towards average, and nothing is fitted to results.
- The snapshot's `projected_horizon` heuristic is replaced by `projection`: points for each of the next five gameweeks (`projection_gameweeks`), their total, expected minutes, how often he plays 60+, and clean-sheet chances for goalkeepers and defenders, scaled for FPL's chance of playing. Candidates are sorted by it. Without past gameweeks it falls back to the heuristic and says so.
- The backtest adds the model and the tests it has to pass: the actual points of each model's top 20 per position over 5 gameweeks, calibration by tenth of prediction, scores for players who then played 60+ minutes, gameweeks won against each baseline, and a ship test (better rank correlation and RMSE than both baselines at every horizon, and better RMSE than "everyone scores 2"). On GW5–14 the model passed.
- README: FPL's `ep_next` equals `form` this season, and its club strength fields are empty.

**Solver replay (research)**
- `fpl_replay.py` replays the solver at past deadlines on real managers' squads, banks, free transfers and selling prices, with projections from data before each deadline. It scores the plans on actual points against doing nothing and against what the managers really did. It reports rank groups separately, with standard errors clustered by manager. Responses are cached on disk. Nothing in the brief reads it.

**Free transfers**
- The estimate no longer adds a free transfer in a Wildcard or Free Hit week: the count carries over unchanged. Checked against 26 managers' histories (300 manager-weeks). Adding one overstated free transfers after every chip that was followed by a hit (5 weeks); the fixed estimate matches every hit paid.

**Is the brief working?**
- `fpl_outcomes.py` prints one JSON line per gameweek. Each line has the outcome (points after hits, gameweek and overall rank and percentile, against the gameweek average and the top managers' average when recorded) and the cause (Actual, Did nothing, Followed, advice value split by decision, execution gap, with whether each decision was followed). `--summary` adds the rolling percentile, before and after the brief with sample sizes and a strict rule for calling a gap, totals by decision and version, and a strip for the brief. Calls come from arguments or a file; nothing is stored.
- Call lines can now record the vice-captain, every transfer, hits, chip, XI and bench, and the repo version (`--record` adds it, and prints the line when there's no file). Older lines still read.
- `fpl_elite.py` reports the sample's average points after hits, and whether the gameweek has finished.

**Top managers**
- `fpl_elite.py` samples the top 200 of the overall league (league 314, 50 a page) at the last deadline: ownership, starts, captaincy, effective ownership, chips and hits, and with `--team-id` the template players you lack, your rare picks and their captain against yours. `highlights` holds the lines worth a brief. Requests are paced and cached for the day.

**Transfer solver**
- `fpl_solve.py` finds the transfers this gameweek that add the most projected XI points over the next five gameweeks (`--horizon`). It respects the bank at estimated selling prices, squad shape, the club limit, valid formations, free transfers up to the cap and −4 hits, and takes `--lock` and `--ignore` lists. It shows the best three plans and roll. Each plan has its raw and adjusted gain and what SKILL.md's rules would flag. It doesn't pick a captain and leaves chips alone.
- The recommendation is roll unless the adjusted gain (projected gain × 0.71, less hits) is at least 3. A hit must add 5 more adjusted points per hit than the best plan with fewer hits. The backtest prints the values today's data would suggest next to these. A 1-gameweek horizon gives a warning.
- Each transfer in a plan splits its projected difference into minutes, points per match and fixtures, and names the biggest (`main_driver`). It notes when FPL's flag or an override feeds the minutes.
- README: the roll rules run as policies, with the per-manager spread. The current rule is ahead on the mean and behind on the median. Also in the README: a tested idea that didn't hold, requiring each extra free transfer to add 3 adjusted points. It cost points in the replay, and the solver doesn't use it.
- `fpl_backtest.py` adds `plan_test`. It checks whether plans of two or three swaps keep the factor that one swap has. Mock squads are used, the budget is left out, and the standard error is taken by date. The result is reported, never applied.
- The roll rule is now two questions. Is the best plan worth making (adjusted gain at least the noise floor)? If so, is moving now ahead of rolling and moving next week by more than 0.5? The old rule applied the noise floor to that timing gap, so at 1 free transfer it rolled in 60 of 60 replayed decisions. `ROLL_RULE` or `--roll-rule floor_on_gap` switches back. The recommendation now carries `plan_adjusted_gain` and `waiting_a_week_costs` for the brief's own gate. The README has the replay table: the evidence is weak, and the change rests mainly on reasoning.
- `two_step.price_watch` adds one line when the roll path's player to buy is at least 95% of the way to a price rise, or the player to sell is that close to a fall that would cut his selling price. It gives the bank that making those moves now would leave. Prices aren't modelled. With 5 free transfers banked, `two_step.at_cap` says rolling has no extra value.
- `two_step` gives rolling a value. It compares rolling now and then making the best free transfers next gameweek with making the best plan now and then using next week's free transfer, over the same gameweeks. The recommendation is roll unless moving now wins by the noise floor.
- The same-club check (solver and renderer) fires only when a move raises the number of players from a club, or puts a second one from it into the same line. A like-for-like swap inside a club passes.
- `--availability NAME=GW:PCT` on the snapshot and the solver: team news replaces FPL's flag in the projections, and the output lists who was overridden.
- Backtest: a pair test (what a projected gain over 5 gameweeks turned into, by size of gain, fitted on the earlier dates and checked on the later ones), and a top 5 instead of a top 20 for goalkeepers.
- README: the limits section says projections run about 13% high at the top and that the model's edge is in predicting minutes.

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
