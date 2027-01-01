# What's in a brief, and what's inside the repo

## What a brief includes

Every brief includes:

- **Squad flags:** injuries, suspensions, doubts and players losing minutes, each with a dated source
- **Transfer options:** one to three moves that fit your bank and free transfers, plus whether to roll or take a hit
- **Captain and vice-captain picks,** with one alternative
- **A starting XI and bench order** that works with the auto-sub rules
- **Chip timing and a price-change watch,** using FPL's own price predictor
- **Mini-league insight:** who your rivals start and you don't, your differentials, and which players swung each gameweek in your small private leagues
- **An after-deadline note,** when run on a schedule: who you want to score and to blank in each league
- **A track record of past calls:** how each captain and transfer scored against the real points, plus a weekly check you can run of whether the brief is working (see [Is the brief working?](IS-THE-BRIEF-WORKING.md))

## Files

```
fpl-gameweek-brief/
├── SKILL.md                 # instructions the agent follows
├── docs/
│   ├── example-brief.png    # the README's example image
│   ├── EXAMPLE-IMAGE.md     # how the example image is made, and where its inputs are kept
│   ├── INSTALL.md           # the install routes compared, Claude Code, other agents
│   ├── MINI-LEAGUES.md      # mini-league and daily-check scripts, how to read them
│   ├── IS-THE-BRIEF-WORKING.md  # scoring calls against what happened
│   ├── WHATS-INSIDE.md      # this page
│   ├── METHOD-LOG.md        # changes to the method, and why
│   └── SCHEDULING.md        # routine setup and a ready-to-paste prompt
├── scripts/                 # Python 3, standard library only
│   ├── fpl_snapshot.py      # pulls and trims the public FPL data
│   ├── fpl_chips.py         # chip timing, rotation risk and the Free Hit squad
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

## Scripts

`fpl_snapshot.py` exists because FPL's main data file is several megabytes, which is too big for most agents to read whole. The script cuts it down to about 75 KB: your squad with recent minutes, set-piece roles and estimated selling prices, fixtures, chips, an estimate of your free transfers, blank and double gameweeks, and the best transfer candidates you can afford in each position, ranked over the coming fixtures (players flagged 75% stay in, with the flag shown), and players back from injury, with their minutes and form since the return. It also reviews the last gameweek: for the captain and every blank, it compares goals and assists with expected goal involvement (xGI) to tell bad luck from bad form.

`render_brief.py` draws the brief as one consistent phone page (your moves, the last-gameweek review, the XI on a pitch, form bars) from the agent's decisions in a small JSON file and the snapshot's numbers.

```bash
python3 scripts/fpl_snapshot.py --team-id 1234567
```

## Script options

Useful options for `fpl_snapshot.py`:

| Option | What it does |
|---|---|
| `--squad "Raya,Saka,..."` | Uses these 15 players instead of the public squad, which is needed after mid-week transfers |
| `--bank 1.5` | Sets the bank in £m. Without it, `--squad` estimates the bank from your changes |
| `--all-prices` | Lists candidates even if one transfer can't afford them, for planning two-transfer moves |
| `--horizon 4` | How many gameweeks of fixtures to show |
| `--candidates 6` | How many transfer candidates to list per position |
| `--min-minutes 450` | Leaves out candidates with fewer season minutes than this, so one big game doesn't top the list |
| `--data-dir DIR` | Reads saved JSON files instead of the live API, for offline testing |

Mini-league and daily-check scripts are in [MINI-LEAGUES.md](MINI-LEAGUES.md); `fpl_outcomes.py` is in [IS-THE-BRIEF-WORKING.md](IS-THE-BRIEF-WORKING.md).
