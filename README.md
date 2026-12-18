# FPL Gameweek Brief

A Claude skill that preps your Fantasy Premier League team before each deadline: injuries, transfers, captain, starting XI and bench.

<p align="center"><img src="docs/example-brief.png" alt="Example Gameweek 12 brief: your moves with a roll recommendation and confidence, the Gameweek 11 review of the captain and blanks, and the starting XI on a pitch" width="480"></p>

## Get your first brief

These steps use the Claude app. For Claude Code, a daily schedule or other agents, see [docs/INSTALL.md](docs/INSTALL.md).

1. **Download the skill.** Get `fpl-gameweek-brief.zip` from the [latest release](https://github.com/sumanreddy89/fpl-gameweek-brief/releases/latest). Don't use GitHub's **Code → Download ZIP**: Claude won't accept that one.
2. **Turn on code execution.** In Claude, go to **Settings → Capabilities** and turn on **Code execution and file creation**.
3. **Upload the skill.** Go to **Customize → Skills**, click **+**, choose **Create skill → Upload a skill**, and pick the ZIP.
4. **Find your team ID.** Sign in at [fantasy.premierleague.com](https://fantasy.premierleague.com) and open the **Points** tab. Your team ID is the number after `/entry/` in the address bar: `fantasy.premierleague.com/entry/`**`1234567`**`/event/8`
5. **Ask Claude:**
   > Prep my FPL team for the next gameweek. My team ID is 1234567.

## Limits

- **Recommendations only.** The skill never signs in to FPL or changes your team, even if you ask. You make every transfer, captain change and chip yourself in the FPL app.
- **Transfers since the last deadline aren't visible.** FPL publishes squads only after each deadline. If you've made changes, paste your 15 players or a screenshot of your Pick Team screen with the question.
- **Free transfers and selling prices are estimates.** Check the app before a tight move.
- **Some sandboxes block the FPL site.** You then get a thinner brief, without price alerts or mini-leagues.
- **Price predictions are a guide.** FPL's predictor doesn't guarantee a price change.
- **Unofficial.** Not affiliated with the Premier League or Fantasy Premier League; see the [disclaimer](#disclaimer).

## More

- [Ways to install](docs/INSTALL.md): what the Claude app, Claude Code and a scheduled routine each give; other agents; the limits in more detail
- [Mini-leagues and daily checks](docs/MINI-LEAGUES.md): how your picks compare with your rivals', and how to read the numbers
- [Running it on a schedule](docs/SCHEDULING.md): one evening routine that writes the brief and flags price moves
- [Is the brief working?](docs/IS-THE-BRIEF-WORKING.md): how each call scored, and whether following the brief beats doing nothing
- [Full sample brief](examples/sample-brief.md), built from real FPL data from November 2026
- [Changelog](CHANGELOG.md)

## What you get

Every brief includes:

- **Squad flags:** injuries, suspensions, doubts and players losing minutes, each with a dated source
- **Transfer options:** one to three moves that fit your bank and free transfers, plus whether to roll or take a hit
- **Captain and vice-captain picks,** with one alternative
- **A starting XI and bench order** that works with the auto-sub rules
- **Chip timing and a price-change watch,** using FPL's own price predictor
- **Mini-league insight:** who your rivals start and you don't, your differentials, and which players swung each gameweek in your small private leagues
- **An after-deadline note,** when run on a schedule: who you want to score and to blank in each league
- **A track record of past calls:** how each captain and transfer scored against the real points, plus a weekly check you can run of whether the brief is working (see [Is the brief working?](docs/IS-THE-BRIEF-WORKING.md))

## What's inside

```
fpl-gameweek-brief/
├── SKILL.md                 # instructions the agent follows
├── docs/
│   ├── example-brief.png    # the example above
│   ├── EXAMPLE-IMAGE.md     # how the example image is made, and where its inputs are kept
│   ├── INSTALL.md           # the install routes compared, Claude Code, other agents
│   ├── MINI-LEAGUES.md      # mini-league and daily-check scripts, how to read them
│   ├── IS-THE-BRIEF-WORKING.md  # scoring calls against what happened
│   ├── METHOD-LOG.md        # changes to the method, and why
│   └── SCHEDULING.md        # routine setup and a ready-to-paste prompt
├── scripts/                 # Python 3, standard library only
│   ├── fpl_snapshot.py      # pulls and trims the public FPL data
│   ├── fpl_daily.py         # says if a brief or note is due and flags price moves
│   ├── fpl_leagues.py       # compares your picks with your mini-leagues
│   ├── render_brief.py      # turns the agent's decisions into the brief page
│   ├── fpl_scorecard.py     # scores past calls against the real points
│   └── fpl_outcomes.py      # is the brief working: outcome and cause per gameweek
├── tests/                   # offline tests on invented data
├── evals/                   # checks an agent follows SKILL.md; see evals/README.md
├── CHANGELOG.md             # what changed in each release
└── examples/
    ├── sample-brief.md      # what a finished brief looks like
    └── brief.json           # the decisions file render_brief.py reads
```

`fpl_snapshot.py` exists because FPL's main data file is several megabytes, which is too big for most agents to read whole. The script cuts it down to about 40 KB: your squad with recent minutes, set-piece roles and estimated selling prices, fixtures, chips, an estimate of your free transfers, blank and double gameweeks, and the best transfer candidates you can afford in each position, ranked over the coming fixtures. It also reviews the last gameweek: for the captain and every blank, it compares goals and assists with expected goal involvement (xGI) to tell bad luck from bad form.

`render_brief.py` draws the brief as one consistent phone page (your moves, the last-gameweek review, the XI on a pitch, form bars) from the agent's decisions in a small JSON file and the snapshot's numbers.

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

## Tests

```bash
python3 -m unittest discover -s tests
```

## Disclaimer

This is an unofficial, fan-made project. It is not affiliated with or endorsed by the Premier League or Fantasy Premier League. It uses undocumented public endpoints, which can change without notice. It reads data at run time for your own personal use, and apart from one dated example brief and image, this repository does not redistribute FPL data. Check Fantasy Premier League's terms and conditions, linked from the FPL site, before using it for anything beyond managing your own team.

## License

MIT, see [LICENSE](LICENSE).
