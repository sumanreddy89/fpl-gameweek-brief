# Method log

One row per change to how the brief decides: when, in which version, the evidence behind it, and what would make us reverse it. Each recorded call line carries the version (`Version: v1.6`), so results before and after a change can be compared call by call with `fpl_scorecard.py` and `fpl_outcomes.py --summary`.

Changes to what the brief measures or how the page looks don't go here; they're in `CHANGELOG.md`.

| Date | Version | Change | Evidence | Reverse if |
|---|---|---|---|---|
| 16 Dec 2026 | v1.6 | **Default captain.** The armband stays on `captain_default` (available, a game this gameweek, 70%+ of the season's minutes, then the most points per game) unless the case for someone else is rated `strong` and its reason is named. The renderer flags a switch below strong. | The brief moved the armband to Barnes on a lean in GW14 and GW15: 2 and 3 points, Haaland 6 both times. Over GW9–15, always captaining Haaland beat the brief's picks by 9 points (only two switches). The stronger reason: the points backtest (`fpl_backtest.py` on the `brief-layout` branch, GW5–14) found that among players who played 60+ minutes, no model ranks one week's points much better than chance. | Over 10 or more gameweeks from v1.6, the alternative the brief showed outscores the default by more than two standard errors; or a backtest finds a measure that ranks starters' one-week points clearly better than chance. |

## Notes

- **The 10 January 2027 trial.** It was meant to judge an unchanged brief. v1.6 changes the captain call from GW16, so the trial's after-period mixes v1.5.x calls (GW9–15) and v1.6 calls (GW16 on). Compare them by the version on each call rather than as one block.
- **How to check the captain rule each week.** The scorecard gives each captain call's points against the best starter that week. For the reversal test, also note the default's and the shown alternative's points each week: the scorecard doesn't record the alternative yet.
