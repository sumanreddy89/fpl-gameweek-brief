# Is the brief working?

`python3 scripts/fpl_outcomes.py --team-id <ID> --calls-file <calls>` prints one JSON line per gameweek played.

- **Outcome.** Points after hits; gameweek rank and percentile; overall rank and percentile; points against the gameweek average; and points against the top managers' average when it was recorded. Pass that as `--top-average GW=POINTS`, or `--elite FILE` with a JSON file holding `gameweek`, `gameweek_finished` and `average_points`.
- **Cause.** Three totals: `actual`; `did_nothing` (last week's squad, lineup, captain and vice, no transfers, no chip); and `followed` (the recorded call applied to last week's squad). From these, `advice_value` = followed − did nothing, split into transfers, captain, lineup and chip; and `execution_gap` = actual − followed, with a yes or no for each decision the manager did or didn't follow.
- **Transfers over several weeks.** The advice value credits a transfer only in its own week. So each row also lists every recorded transfer (`transfer_windows`): points for the player in and the player out over the next 3 and 5 gameweeks finished so far, counting from the transfer's week, and whether the manager made it. A recent call has fewer weeks played (`played`).
- **`--summary`.** Prints the rolling five-week percentile; before and after the brief (`--brief-since`, by default the first recorded call), with sample sizes; totals by decision type and version; season totals of the transfer windows for calls made and calls skipped (`transfers_over_weeks`); and a one-line strip for the brief.

The split of the advice value depends on the order the decisions are applied in: transfers, then captain, then XI and bench, then chip. A captain call is valued on the squad after the transfers, for example. So the parts are a guide and only the total is exact.

A before-and-after difference is only called when each side has six gameweeks and the gap is more than two standard errors. Percentiles are rank over today's number of managers, so early gameweeks look slightly better than they were. Lineups are scored with FPL's rules (automatic substitutions, vice-captain, chips), and every week the real picks are replayed against FPL's own total as a check.

It costs one picks request and one live request per gameweek, cached for the day; nothing per player. Calls come from `--call` lines or a file, and the script stores nothing, so whatever keeps the calls can keep the rows. Older one-line calls (captain and top transfer) still score, on the decisions they recorded. For those, the XI and bench are last week's, so the manager's own lineup changes land in the execution gap.
