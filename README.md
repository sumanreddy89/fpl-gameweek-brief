# FPL Gameweek Brief

A Claude skill that preps your Fantasy Premier League team before every deadline. Give it your team ID and it tells you who's injured, who to bring in, who to captain and who to bench.

<p align="center"><img src="docs/example-brief.png" alt="Example Gameweek 12 brief: your moves with a roll recommendation and confidence, the Gameweek 11 review of the captain and blanks, and the starting XI on a pitch" width="480"></p>

## Try it in 2 minutes

1. **Download the skill.** Get `fpl-gameweek-brief.zip` from the [latest release](https://github.com/sumanreddy89/fpl-gameweek-brief/releases/latest). Use this file rather than **Code → Download ZIP**: Claude needs the folder inside the ZIP to be named exactly `fpl-gameweek-brief`, and GitHub's own download adds `-main` to it.
2. **Add it to Claude.** First turn on **Code execution and file creation** in **Settings → Capabilities**. Then go to **Customize → Skills**, click **+**, choose **Create skill → Upload a skill**, and pick the ZIP. In Claude Code, clone it into your skills folder instead:
   ```bash
   git clone https://github.com/sumanreddy89/fpl-gameweek-brief ~/.claude/skills/fpl-gameweek-brief
   ```
3. **Find your team ID.** On the FPL website, open **Points** and copy the number from the address bar: `fantasy.premierleague.com/entry/`**`1234567`**`/event/8`
4. **Ask Claude:**
   > Prep my FPL team for the next gameweek. My team ID is 1234567.

Made transfers since the last deadline? FPL keeps them private until the deadline passes, so paste your current 15 players or a screenshot of your Pick Team screen along with the question. Any list works: one per line or comma-separated, with or without prices and clubs. If a name doesn't match, the brief tells you every one that didn't, with the closest names.

### Which way to install

The three ways give different features, because the scripts need to run and to reach the FPL site.

| | Claude app (upload the release ZIP) | Claude Code (clone into your skills folder) | Scheduled routine (repository attached) |
|---|---|---|---|
| Brief on request | Yes | Yes | Yes |
| Scripts run (exact bank sums, price alerts, mini-leagues, chip plan, track record, the designed page) | Only if code execution is on and the app's sandbox can reach `fantasy.premierleague.com`. If not, a thinner brief from smaller endpoints. | Yes | Yes, once the FPL site is an allowed domain |
| Runs on its own every evening | No | No | Yes, see [docs/SCHEDULING.md](docs/SCHEDULING.md) |
| Gets updates | Download and upload each new release | `git pull` | Automatically, from `main` |

## What you get

Every brief includes:

- **Squad flags:** injuries, suspensions, doubts and players losing minutes, each with a dated source
- **Transfer options:** one to three moves that fit your bank and free transfers, plus whether to roll or take a hit
- **Captain and vice-captain picks,** with one alternative
- **A starting XI and bench order** that works with the auto-sub rules
- **Chip timing and a price-change watch,** using FPL's own price predictor
- **Mini-league insight:** who your rivals start and you don't, your differentials, and which players swung each gameweek in your small private leagues
- **An after-deadline note,** when run on a schedule: who you want to score and to blank in each league

The skill only recommends. It never signs in to FPL or changes your team.

See a [full sample brief](examples/sample-brief.md), built from real FPL data from November 2026.

## What's inside

```
fpl-gameweek-brief/
├── SKILL.md                 # instructions the agent follows
├── docs/
│   ├── example-brief.png    # the example above
│   ├── EXAMPLE-IMAGE.md     # how the example image is made, and where its inputs are kept
│   └── SCHEDULING.md        # routine setup and a ready-to-paste prompt
├── scripts/                 # Python 3, standard library only
│   ├── fpl_snapshot.py      # pulls and trims the public FPL data
│   ├── fpl_daily.py         # says if a brief or note is due and flags price moves
│   ├── fpl_leagues.py       # compares your picks with your mini-leagues
│   ├── fpl_model.py         # projected points per player per gameweek
│   ├── fpl_backtest.py      # scores points predictions on gameweeks already played
│   ├── fpl_solve.py         # finds the transfers that add the most projected points
│   ├── fpl_elite.py         # what the top managers owned, captained and played
│   ├── fpl_outcomes.py      # is the brief working: outcome and cause per gameweek
│   ├── fpl_replay.py        # research: the solver replayed on real managers' past squads
│   ├── render_brief.py      # turns the agent's decisions into the brief page
│   └── fpl_scorecard.py     # scores past calls against the real points
├── tests/                   # offline tests on invented data
├── evals/                   # checks an agent follows SKILL.md; see evals/README.md
├── CHANGELOG.md             # what changed in each release
└── examples/
    ├── sample-brief.md      # what a finished brief looks like
    └── brief.json           # the decisions file render_brief.py reads
```

`fpl_snapshot.py` exists because FPL's main data file is several megabytes, which is too big for most agents to read whole. The script cuts it down to about 80 KB: your squad with recent minutes, set-piece roles and estimated selling prices, fixtures, chips, an estimate of your free transfers, blank and double gameweeks, and the best transfer candidates you can afford in each position, ranked by projected points over the next five gameweeks (see [Projections](#projections)). It also reviews the last gameweek: for the captain and every blank, it compares goals and assists with expected goal involvement (xGI) to tell bad luck from bad form.

`render_brief.py` draws the brief as one consistent phone page from the agent's decisions in a small JSON file and the numbers from the snapshot, the solver, the top managers and the outcomes. The page puts what to do first (transfer or roll, captain, vice, chip, each with a confidence), then the team on a pitch with flags on the players, the transfer working with the solver's numbers, a line each for chips and top managers (the chip plan when the chip deadline is near), last week with the outcomes strip, and the sources. Sections with nothing to say are left out. For one GW15 brief the page went from about 5,100px to 3,300px tall on a phone.

```bash
python3 scripts/fpl_snapshot.py --team-id 1234567
```

Useful options:

| Option | What it does |
|---|---|
| `--squad "Raya,Saka,..."` | Uses these 15 players instead of the public squad, which is needed after mid-week transfers |
| `--bank 1.5` | Sets the bank in £m. Without it, `--squad` estimates the bank from your changes |
| `--all-prices` | Lists candidates even if one transfer can't afford them, for planning two-transfer moves |
| `--horizon 4` | How many gameweeks of fixtures to show |
| `--candidates 6` | How many transfer candidates to list per position |
| `--min-minutes 450` | Leaves out candidates with fewer season minutes than this, so one big game doesn't top the list |
| `--data-dir DIR` | Reads saved JSON files instead of the live API, for offline testing |

## Projections

`fpl_model.py` estimates each player's expected points for each of the next five gameweeks, one fixture at a time, using FPL's scoring rules for his position:

- **Minutes.** How often he has played 60+ minutes, and how often he came off the bench, over his club's matches so far. Recent matches count most (a half-life of 3 gameweeks), because injuries and new signings change who plays quickly.
- **Attack.** His xG and xA per 90, scaled by how many chances the opponent concedes, times the points for a goal (10 GK, 6 DEF, 5 MID, 4 FWD) or an assist (3).
- **Clean sheet and goals conceded.** His club's chance of keeping a clean sheet, from its xG against and the opponent's xG for, with a league-wide home advantage.
- **The rest.** Saves for goalkeepers, defensive contribution (2 points at 10+ for defenders, 12+ for midfielders and forwards), bonus and yellow cards, each from his own rate.

Two kinds of shrinkage stop a few big games from making a star. Every per-90 rate starts as 450 minutes at his position's average. Each club's xG for and against starts as six average matches, so club strength means little in August and much more by December. The parameters were set from the rules and football priors, not fitted to results. The snapshot then scales each week by FPL's chance of playing, assuming a flagged player is fully fit four gameweeks later.

It needs one `event/<gw>/live/` request per finished gameweek. Those are cached on disk for the day. If they can't be read, the snapshot falls back to the old heuristic and lists that under `data_gaps`.

**How well it does.** `python3 scripts/fpl_backtest.py` predicts every regular player's points for GW5 onwards, using only earlier gameweeks, and compares the model with the old heuristic, two "last 4" averages and a flat "everyone scores 2" guess. On 2026/27 GW5–14 it had the best RMSE and rank correlation at every horizon from 1 to 5 weeks ahead, and it beat both "last 4" baselines on both measures in every gameweek. Its rank correlation was 0.42 one week ahead and 0.35 five weeks ahead, against 0.35 and 0.31 for "last 4 gameweeks". Across all its predictions it runs about 2% high, though its top tenth ran about 13% high. Most of its edge in a single week comes from predicting minutes. Among players who did play 60+ minutes, no model ranks one week's points much better than chance. Run the backtest for the current numbers. They are estimates for comparing players, not forecasts.

**Team news the model can't see.** The model knows who has been playing, not who will. Pass what the news says with `--availability` (to the snapshot or the solver): `"Saka=15-16:0"` means out for GW15–16, and `"Isak=15:50"` means a 50% chance in GW15. Listed gameweeks replace FPL's flag, unlisted ones count as fully fit, and the output names every player overridden.

### Transfer solver

`python3 scripts/fpl_solve.py --team-id <ID>` searches the transfers you could make now for the ones that add the most projected points over the next five gameweeks (`--horizon`). It scores each plan by your best valid starting XI each week (no captain: that stays a judgment call) and takes 4 off for every transfer beyond your free ones. Every plan has to fit your bank at the estimated selling prices, the 15-man shape and the 3-per-club limit. It tries every single transfer, every pair from each position's top 30 projected players, and longer plans grown from the best pairs. `--lock` keeps or buys players, and `--ignore` rules players out. It shows the best three plans, each with a different set of players sold, and always shows rolling alongside them.

Projected gains run high, and a solver picks the biggest, which are the likeliest overestimates. The backtest's pair test measured what a projected gain has been worth: one projected point has turned into about 0.7–0.8 real points. So every plan shows its raw gain and an adjusted gain (the projected gain × 0.71, then minus any hit). The solver recommends rolling unless the adjusted gain is at least 3, the point below which the player the model preferred outscored the other only 53–62% of the time. A plan with a −4 hit must also add 5 more adjusted points per hit than the best plan with fewer hits. From there, past hits paid for themselves at least two times in three. `fpl_backtest.py` prints the factor and both thresholds that today's data would suggest, next to the ones in use.

Each transfer says what drives its gain: minutes (including FPL's flag or your override), points per match, or fixtures. Rolling isn't scored as zero either. The recommendation answers two questions. Is a move worth making at all? Only if the best plan's adjusted gain over five weeks reaches the noise floor. If it is, now or next week? The solver compares two paths over the same gameweeks: move now, then use next week's free transfer; or roll, then make the best free transfers next week. It takes the higher, and a gap of 0.5 or less goes to rolling. Rolling wins when next week's best plan needs both transfers together, for budget or because it's a different pair, or when the player to buy doesn't play this week. The output gives the plan's adjusted gain, what waiting a week costs (`waiting_a_week_costs`), and what drives each move, so the brief can apply its own rules: a move needs a named reason, and team news can argue for waiting.

#### Rolling or moving: why this rule

The first version applied the noise floor (3 points, calibrated on five-week gains) to the gap between moving now and moving next week. That gap is roughly one gameweek's share of the gain, so it almost never reached 3: at 1 free transfer the solver rolled in 60 of 60 replayed decisions, whatever the move was worth. The current rule puts the floor on the gain and compares the timing on equal terms. `ROLL_RULE` in `fpl_solve.py` (or `--roll-rule floor_on_gap`) switches back.

**The choice rests on reasoning plus weak evidence.** Replayed at past deadlines (GW5–10) on 15 managers ranked 100,000–2,000,000, scored on actual points over five weeks against never moving, with standard errors by manager:

| Free transfers | Decisions | Old rule | Current rule | Difference |
|---|---|---|---|---|
| 1 | 44 | +3.4 ±2.4, moves 0 | +4.7 ±3.0, moves 37 | +1.3 ±1.4 |
| 2 | 26 | +7.2 ±4.2, moves 19 | +9.1 ±4.5, moves 26 | +1.9 ±0.9 |
| 3 or more | 20 | +23.7 ±6.7, moves 20 | the same | 0 |
| all | 90 | +10.1 ±2.5, moves 39 | +11.2 ±2.7, moves 83 | +1.1 ±0.8 |

No gap reaches two standard errors, and among today's top 200 the rules don't differ. The replay can't see team news, the main real reason to wait a week, and 90 decisions from 15 managers can't separate rules a point or two apart. Separately, when the old rule rolled, those managers' own moves at the same deadline beat it by 3.9 ±2.3.

The rules were also run as policies. Each of the same 15 managers started from their GW5 squad, and the rule decided every week through GW10, carrying squad, bank and free transfers forward. Each policy was scored on actual points GW5–14, less hits:

| Rule | Against never moving, per manager over 10 GWs | Weeks moved, of 6 |
|---|---|---|
| Old (floor on the timing gap) | +40.6 ±8.4 | 2.7 |
| Current (two questions) | +42.5 ±8.6 | 4.8 |
| Move whenever a plan clears the floor | +44.5 ±7.6 | 5.4 |

Current minus old, per manager: −30, −14, −13, −12, −11, −4, −3, −1, −1, +11, +13, +13, +13, +26, +42. **The current rule is ahead on the mean (+1.9 ±4.7) and behind on the median (−1), behind for 9 managers of 15.** Three tests have not separated the two rules, and more replay won't. What the policy run does show is that any of these rules beats never moving by about 40 points over ten gameweeks, so making sensible moves at all matters far more than the timing rule. The weekly measuring (`fpl_outcomes.py`) judges the rule from here. The pools in that run left out 266 players whose past prices weren't cached.

#### Tested and dropped: extra transfers must add the noise floor

Two checks suggested the solver overrates plans with more transfers. Recommended pairs fell short of their prediction in the replay, and in the backtest a second swap was predicted at +7.5 and scored +2.4 ±4.7. Neither supported a new discount, so we tried a rule instead: a second or later free transfer must add 3 adjusted points over the best plan with one fewer, otherwise make the smaller plan and bank the rest. It didn't hold.

- Replayed decision by decision, the rule changed 21 of 90 recommendations for managers ranked 100,000–2,000,000. It cost −10.8 ±3.7 points per manager over six decisions: 7 managers were worse off, none better and 8 unaffected. The loss grew with transfers held, to −8.3 a decision at 4 free and −14 at 5. In the top 200 sample it made no difference (−0.7 ±4.9).
- Run as a 10-week policy, which credits the banked transfers, it scored −4.7 ±4.1 per manager with a median of 0. Two managers lost 45 and 41 points.

It cut the larger plans, and those were the ones that did best, so the solver doesn't use it. Hits still need 5 adjusted points per hit over the best plan with fewer hits.

The solver only proposes. The brief's rules (rolling is the default, never buy a player running hot, same-club overlap) still decide, so each plan lists what those rules would flag. Chips are out of scope.

### Top managers

`python3 scripts/fpl_elite.py --team-id <ID>` samples the top 200 managers of FPL's overall league (`--top`) and reports, for the last deadline: who they own, start and captain, effective ownership (a captain counts twice), chips played and hits taken. It also compares your squad: players most of them own and you don't, your rare picks, and how many of them captained your captain. `highlights` gives the two or three lines worth putting in a brief. That's one request per 50 managers plus one per manager, paced a second apart and cached for the day, so about three and a half minutes for 200. It shows what managers who are doing well did, not what made them do well.

### Is the brief working?

`python3 scripts/fpl_outcomes.py --team-id <ID> --calls-file <calls>` prints one JSON line per gameweek played.

- **Outcome.** Points after hits; gameweek rank and percentile; overall rank and percentile; points against the gameweek average; and points against the top managers' average, if an `fpl_elite.py` output for that finished gameweek is passed with `--elite`.
- **Cause.** Three totals: `actual`; `did_nothing` (last week's squad, lineup, captain and vice, no transfers, no chip); and `followed` (the recorded call applied to last week's squad). From these, `advice_value` = followed − did nothing, split into transfers, captain, lineup and chip; and `execution_gap` = actual − followed, with a yes or no for each decision the manager did or didn't follow.
- **`--summary`.** Prints the rolling five-week percentile; before and after the brief (`--brief-since`, by default the first recorded call), with sample sizes; totals by decision type and version; and a one-line strip for the brief.

The split of the advice value depends on the order the decisions are applied in: transfers, then captain, then XI and bench, then chip. A captain call is valued on the squad after the transfers, for example. So the parts are a guide and only the total is exact. The strip for the brief has three things: this gameweek's percentile, the rolling five-week percentile, and the season's advice value with the number of gameweeks behind it. Before and after stays in the full report.

A before-and-after difference is only called when each side has six gameweeks and the gap is more than two standard errors. Lineups are scored with FPL's rules (automatic substitutions, vice-captain, chips), and every week the real picks are replayed against FPL's own total as a check.

It costs one picks request and one live request per gameweek, cached for the day; nothing per player. Calls come from `--call` lines or a file, and the script stores nothing, so whatever keeps the calls can keep the rows. Older one-line calls (captain and top transfer) still score, on the decisions they recorded.

**Two things the FPL API doesn't make obvious.** This season `ep_next` (FPL's own expected points) equals `form` for every available player: it is simply points per match over the last 30 days. And the club strength fields in `bootstrap-static` are empty: `strength` is null and every `strength_attack_*` and `strength_defence_*` is 0, with only the coarse `strength_overall_*` (2–5) filled in. That's why club strength here comes from match xG.

## Mini-leagues and daily checks

```bash
python3 scripts/fpl_leagues.py --team-id 1234567   # how your picks did against each small private league
python3 scripts/fpl_daily.py --team-id 1234567     # is a brief due today, and any price moves to act on tonight
```

`fpl_leagues.py` shows where your rivals have an edge, the players who swung each gameweek, and your net gain or loss by position, plus rival captains and chips. It makes about one request per rival per gameweek, so it only covers private leagues of up to 30 managers unless you name one with `--league`. A full season can take a couple of minutes.

### Reading the mini-league numbers

For each gameweek, a player's number is: (your multiplier − the league's average multiplier) × his points. A multiplier is 0 if he's not in your starting XI, 1 if he starts, 2 as captain and 3 with Triple Captain.

- You captain a player who scores 10, and the league's average multiplier for him is 1.2: (2 − 1.2) × 10 = **+8**.
- You don't own a player who scores 6, and the league's average multiplier for him is 0.7: (0 − 0.7) × 6 = **−4.2**.

The script reports three views for each league:

- **Each gameweek:** the player who gave you the biggest upside and the biggest downside against the league that week.
- **Each position:** your net gain or loss for goalkeepers, defenders, midfielders and forwards, over the season and the last five gameweeks.
- **Each player, across the season:** the total, split into what came from owning him and what came from captaining him.

The script leads with `decisions`, which shows the gaps as facts rather than a score: who your rivals start and you don't, who you bench and they start, your differentials, rival captains, and each transfer target's coming fixtures with a good, mixed or tough run label. Rival lineups are from the last deadline. Past losses and costly benchings are included as context.

After a deadline, `--after-deadline` shows who you want to score and to blank in each league. Each player's `swing_per_point` is exact: −0.7 means every point he scores moves you 0.7 further behind the league's average.

Read season totals by position. Players in one position replace each other, so choosing Verbruggen over Raya shows up as a gain and a loss, but it's one decision. A negative number only means your rivals got more from that player than you did. All the numbers in a league add up to your gap to its average, before hits.

### Running it on a schedule

[docs/SCHEDULING.md](docs/SCHEDULING.md) has the setup, a ready-to-paste routine prompt, how to tell it ran, and what happens when a deadline moves or a run is missed. In short: one routine every evening with this repository attached and `fantasy.premierleague.com` allowed; `fpl_daily.py` decides what each run does.

## Other agents

The skill uses the open Agent Skills layout: a folder containing a `SKILL.md`. Agents that support the same format can load it from wherever they keep skills.

## Limits

- **Recent transfers aren't visible.** FPL only publishes a squad after each deadline, so transfers made since the last one won't appear. Tell the agent your current 15 players, or share a screenshot of your Pick Team screen.
- **Free transfers are an estimate,** based on the current rules: +1 each gameweek and a maximum of 5. A Wildcard or Free Hit week neither uses one nor adds one. Check the number in the app.
- **Selling prices are an estimate,** worked out from your public transfer log. Check the app if a move is tight on budget.
- **Some sandboxes block the FPL site.** The skill falls back to a browser tool or to smaller endpoints when that happens. Price alerts and mini-league analysis need the scripts to reach the site.
- **Price predictions are a guide.** FPL's predictor doesn't guarantee a price change.
- **Projections run high at the top.** The players the model rates highest have scored about 13% less than it projected. That's why the solver discounts every gain before it recommends a move, and why a projection is never quoted as a forecast.
- **The model is good at who plays, not at what they score.** Most of its edge comes from predicting minutes. Once a player is on the pitch for 60+ minutes, one week's points are close to luck, and no model here ranks them much better than chance. Trust it over five weeks, not one, and tell it team news it can't know with `--availability`.
- **The solver checks the brief's judgment; it doesn't replace it.** At the same deadline, the solver's call was no better than what managers ranked 100,000 to 2,000,000 chose themselves: −1.9 ±1.9 points per decision over five weeks. They had team news it couldn't see.
- **The solver helps a strong squad least.** Replayed on real managers' squads at past deadlines, its plans gained about what it predicted for managers ranked 100,000 to 2,000,000. For today's top 200 they lost points against doing nothing. For a squad that is already very strong, the solver's edge is small and can be negative. That group was also chosen in a way that favours doing nothing: they're at the top because the squads they had did well afterwards.

## Tests

```bash
python3 -m unittest discover -s tests
```

## Disclaimer

This is an unofficial, fan-made project. It is not affiliated with or endorsed by the Premier League or Fantasy Premier League. It uses undocumented public endpoints, which can change without notice. It reads data at run time for your own personal use, and apart from one dated example brief and image, this repository does not redistribute FPL data. Check Fantasy Premier League's terms and conditions, linked from the FPL site, before using it for anything beyond managing your own team.

## License

MIT, see [LICENSE](LICENSE).
