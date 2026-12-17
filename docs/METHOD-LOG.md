# Method log

One row per change to how the brief decides: when, in which version, the evidence behind it, and what would make us reverse it. Each recorded call line carries the version (`Version: v1.6`), so results before and after a change can be compared call by call with `fpl_scorecard.py` and `fpl_outcomes.py --summary`.

Changes to what the brief measures or how the page looks don't go here; they're in `CHANGELOG.md`.

| Date | Version | Change | Evidence | Reverse if |
|---|---|---|---|---|
| 16 Dec 2026 | v1.6 | **Default captain.** The armband stays on `captain_default` (available, a game this gameweek, 70%+ of the season's minutes, then the most points per game) unless the case for someone else is rated `strong` and its reason is named. The renderer flags a switch below strong. | The brief moved the armband to Barnes on a lean in GW14 and GW15: 2 and 3 points, Haaland 6 both times. Over GW9–15, always captaining Haaland beat the brief's picks by 9 points (only two switches). The stronger reason: the points backtest (`fpl_backtest.py` on the `brief-layout` branch, GW5–14) found that among players who played 60+ minutes, no model ranks one week's points much better than chance. | Over 10 or more gameweeks from v1.6, the alternative the brief showed outscores the default by more than two standard errors; or a backtest finds a measure that ranks starters' one-week points clearly better than chance. |

## Notes

- **The 10 January 2027 trial.** It was meant to judge an unchanged brief. v1.6 changes the captain call from GW16, so the trial's after-period mixes v1.5.x calls (GW9–15) and v1.6 calls (GW16 on). Compare them by the version on each call rather than as one block.
- **How to check the captain rule each week.** From v1.6.1 each call line records the default (`Default:`) and the alternative the brief showed (`Alternative:`). The scorecard gives, for each gameweek, the points of the captain picked, the default and the alternative, and `summary.captain_vs_default` totals them with the alternative's mean lead over the default and its standard error, so the reversal test runs from the record. Lines from before v1.6.1 have neither field and are left out of that total. The test is due once 10 finished gameweeks carry both fields (`alternative_ahead_by_two_se` stays null until then).
