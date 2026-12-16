# Release plan: projections, solver and measuring

Written 9 Dec 2026. Nothing is pushed. A trial of the current brief is judged on 10 January 2027, so nothing that changes what the brief recommends ships before then. The one exception is `measure`, which is separate (see the end).

## The PRs, in order

Nine branches form a stack, each one built on the one before. Open one PR per branch, in this order, and merge each into `main` before opening the next. As each merges, the next branch's diff shrinks to its own commits.

| # | Branch | What changes for someone using the skill | What it leaves alone |
|---|---|---|---|
| 1 | `backtest` | Nothing in the brief. Adds `fpl_backtest.py`, which scores points predictions on finished gameweeks, and an on-disk cache and pause for the shared fetcher. | SKILL.md, the snapshot, the page |
| 2 | `projections` | **The snapshot changes.** Each player gets a projection for each of the next five gameweeks (`fpl_model.py`), replacing `projected_horizon`. Candidates are sorted by the new projection, and SKILL.md tells the agent to use it to compare players. The snapshot is about 80 KB instead of 40 KB. | The rules, the page, the scorecard |
| 3 | `solver` | Nothing in the brief. Adds `fpl_solve.py`, with adjusted gains, gain drivers and a value for rolling. SKILL.md doesn't mention it yet. | SKILL.md, the page |
| 4 | `elite` | Nothing in the brief. Adds `fpl_elite.py`, which reports what the top 200 owned, captained and played. | SKILL.md, the page |
| 5 | `roll-fairness` | Solver only. Rolling and moving are compared fairly, and the hit margin is 5. | The brief |
| 6 | `outcomes` | **Call lines carry more.** SKILL.md asks for the full line (vice, every transfer, hits, chip, XI, bench) with the repo version. Adds `fpl_outcomes.py`, which reports whether the brief is working. | What the brief recommends |
| 7 | `replay` | **The free-transfer estimate drops by one after a Wildcard or Free Hit week.** Before, it was overstated. Also: price watch and the "rolling adds nothing at the cap" line in the solver, transfers in matched within the outgoing player's position in outcomes, and the research replay script. | Everything else |
| 8 | `roll-rule` | Solver only. The roll rule becomes two questions (`ROLL_RULE` switches back), and the backtest gains a plan-size check. README: the replay and policy tables, and the extra-transfer rule recorded as tested and dropped. | The brief: SKILL.md doesn't use the solver yet |
| 9 | `brief-layout` | **The brief changes.** SKILL.md runs the solver and defines "clearly better" through its adjusted gain. Named team news can override the solver either way. The page is redesigned (decisions first, flags on the pitch, one Transfers section, a line each for chips and top managers, then last week and sources), and `render_brief.py` takes `--solve`, `--elite` and `--outcomes` instead of `--scorecard`. The eval data and graders are updated. | The scripts' data sources, the call-line format |

## Where the trial boundary sits

- **PR 2 (`projections`) is the first that changes what the brief recommends.** It doesn't touch the rules, but the agent sees new numbers and a new order of candidates, and SKILL.md tells it to use them. Anything from PR 2 on waits until after 10 January.
- **PR 9 (`brief-layout`) is the big change:** the solver becomes part of the decision, and the page changes.
- **PR 7's free-transfer fix also changes recommendations,** but only for a manager in the weeks after a Wildcard or Free Hit, and only as a correction. The same fix is already on `measure` (below).

## Version and changelog heading

- `measure`, before 10 January: **v1.5**, under `## v1.5 (<date>)`. Its contents: "Is the brief working?" and the free-transfer fix under **Fixes**.
- The stack, after 10 January: **v2.0**, under `## v2.0 (<date>)`. It changes how the brief decides and what the page looks like, and a user of the Claude app has to upload a new ZIP to get it. The Unreleased sections on the branches become this heading.

## The release ZIP for the Claude app

Checked against the Agent Skills rules (platform.claude.com/docs, "Agent Skills", 9 Dec 2026) and the README's own rule:

| Rule | Status |
|---|---|
| One folder inside the ZIP, named exactly `fpl-gameweek-brief` | Build it so (GitHub's own download adds `-main`) |
| `SKILL.md` with `name` and `description` frontmatter | Yes |
| `name`: up to 64 characters, lowercase letters, numbers and hyphens, no "anthropic" or "claude" | `fpl-gameweek-brief`: yes |
| `description`: not empty, up to 1,024 characters, no XML tags; our own rule is 200 or fewer with no colon followed by a space | 193 characters, parsed with a YAML parser: yes |
| SKILL.md body loaded "under 5k tokens" | **About 5,100 on `brief-layout`** (4,300 on main), estimated at characters ÷ 4. Trim before v2.0, for example by moving the mini-league guidance into a reference file the agent reads only when asked. |

Include in the ZIP:
- `SKILL.md`, `LICENSE`, `README.md`
- `examples/brief.json`, which SKILL.md points to
- `scripts/`: `fpl_snapshot.py`, `fpl_model.py`, `fpl_solve.py`, `fpl_elite.py`, `fpl_outcomes.py`, `fpl_scorecard.py`, `fpl_daily.py`, `fpl_leagues.py`, `render_brief.py`, `fpl_backtest.py`. The snapshot's projection notes point to the backtest.

Leave out:
- `tests/` and `evals/`
- `docs/` and `.github/`
- `scripts/fpl_replay.py`: it's research, with a cache in the home folder
- `CHANGELOG.md` can stay out, since the README links the releases

I couldn't see what the v1.4 ZIP held, because it isn't in the repo, so compare against it before uploading.

### Cache and network in Claude's cloud sandbox

- **The cache doesn't depend on the home folder.** Every script that caches writes to the system temp folder, in one folder per day (`fpl-cache-<date>`). Within one run the scripts share it, so live gameweek files are fetched once. A scheduled run in a fresh sandbox starts with an empty cache, which only means it fetches again.
- **Two things use the home folder:**
  - The call log, `~/.fpl-brief/calls.txt`. SKILL.md already says to keep the lines somewhere the next run can read and pass them back with `--call`.
  - `fpl_replay.py`'s `~/.cache/fpl-replay`, which isn't in the ZIP.
- **When the FPL site is blocked, the scripts stop with a clear message rather than guessing.** Checked with an unreachable proxy: snapshot, solver, top managers and outcomes each stop with "Could not read bootstrap-static/ from the FPL API". The renderer works offline. The solver needs the network even when given a snapshot, because it reads the fixtures and live files again (from the cache when they're there). SKILL.md's fallback to a thinner brief still applies.
- **`fpl_elite.py` makes about 200 requests at a 1-second pause (3–4 minutes).** SKILL.md marks it as optional when time or the network is short.
- **Not tested:** a real run inside the Claude app's sandbox. Do one with the release ZIP before announcing v2.0.

## Still open

- **The old call lines (GW9–14) have no hits, vice, XI, bench or chip.** For those weeks the outcome measure infers hits from the transfers made less the estimated free transfers, and scores the transfer and captain steps only. GW10 has two possible lines and is marked uncertain. Lines from GW15 on carry every field.
- **266 players had no cached price history.** This affected only the policy runs, whose transfer pools were smaller as a result; the live solver is unaffected. Filling the gap would take about 266 requests. It's worth doing only if the policy work is run again.
- **Eval misses.**
  - Graders 03 (bank sums for recommended transfers only) and 11 (a short chip list near the chip deadline) were reworded after the last run and haven't been re-run.
  - The single misses in `midweek-transfer-already-made` (01) and `public-mini-league-writeup` (04) can't be explained, because their traces weren't kept. Use `--keep-temp` and `evals/save_traces.py` next time.
  - The eval data's season total (1,432) doesn't match its gameweek history (1,350). An agent noticed it and spent words on it; fix it in `tests/make_eval_fixture.py`.
  - The next run needs the owner's yes: about $7.50 for all four cases without the no-skill comparison, roughly double with it.
- **The evidence behind the solver's rules is thin.** The replay and policy runs used 15 mid-ranked and 10 top managers over GW5–10. The roll rule is ahead on the mean and behind on the median. The weekly measuring judges it from here, and nothing tunes itself.
- **`measure` and the stack overlap.** `measure` carries its own copies of the measuring work and the free-transfer fix. Once it merges, rebase the stack onto `main` before PR 1. Expect conflicts in `fpl_outcomes.py`, `fpl_scorecard.py`, `fpl_snapshot.py`, SKILL.md, the changelog and their tests. Keep the stack's versions, which include later fixes such as position-matched transfers in.
- **v1.6 shipped the captain rule and multi-week transfer scoring on `main` (16 Dec 2026, PRs #26 and #27).** This branch carries the captain rule as its own commit, worded for this branch's SKILL.md (the alternative goes in the captain's reason; a one-week projection counts as a lean). When the stack is rebased onto `main`, expect conflicts in SKILL.md step 3, `render_brief.py`, `fpl_snapshot.py`, `fpl_outcomes.py` and their tests: keep this branch's captain wording, and keep `main`'s `transfer_windows` in `fpl_outcomes.py`. `docs/METHOD-LOG.md` comes from `main`. The SKILL.md body is now about 5,360 tokens (characters ÷ 4), further over the 5k guide.

## `measure`, before 10 January

`measure` sits on `main` and holds two commits:
- The measuring work, which leaves how the brief chooses unchanged.
- The free-transfer fix, as its own commit, with a test for a chip week.

Its diff is 9 files, +975 −33. On the eval data, the output of `fpl_snapshot.py`, `fpl_daily.py` and `fpl_leagues.py` is byte-identical to main's. It changes what the brief recommends only through the free-transfer fix, after a Wildcard or Free Hit week. Ship it as v1.5 when you say so.
