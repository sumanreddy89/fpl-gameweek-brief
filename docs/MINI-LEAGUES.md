# Mini-leagues and daily checks

```bash
python3 scripts/fpl_leagues.py --team-id 1234567   # how your picks did against each small private league
python3 scripts/fpl_daily.py --team-id 1234567     # is a brief due today, and any price moves to act on tonight
```

`fpl_leagues.py` shows where your rivals have an edge, the players who swung each gameweek, and your net gain or loss by position, plus rival captains and chips. It makes about one request per rival per gameweek, so it only covers private leagues of up to 30 managers unless you name one with `--league`. A full season can take a couple of minutes.

## Reading the mini-league numbers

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
