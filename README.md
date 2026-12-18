# FPL Gameweek Brief

A Claude skill that preps your Fantasy Premier League team before each deadline: injury flags, transfers, captain, starting XI and bench, chip timing, price changes and your mini-leagues.

<p align="center"><img src="docs/example-brief.png" alt="Example Gameweek 12 brief: your moves with a roll recommendation and confidence, the Gameweek 11 review of the captain and blanks, and the starting XI on a pitch" width="480"></p>

## Get your first brief

These steps use the Claude app. For Claude Code, a daily schedule or other agents, see [docs/INSTALL.md](docs/INSTALL.md).

1. **Download the skill.** Get `fpl-gameweek-brief.zip` from the [latest release](https://github.com/sumanreddy89/fpl-gameweek-brief/releases/latest). Don't use GitHub's **Code → Download ZIP**: Claude won't accept that one.
2. **Turn on code execution.** In Claude, go to **Settings → Capabilities** and turn on **Code execution and file creation**.
3. **Upload the skill.** Open **Plugins** in Claude's sidebar, click **Add → Upload plugin**, and pick the ZIP. (If your account still shows **Customize**, go to **Customize → Skills**, click **+**, then **Create skill → Upload a skill**.)
4. **Find your team ID.** Sign in at [fantasy.premierleague.com](https://fantasy.premierleague.com) and open the **Points** tab. Your team ID is the number after `/entry/` in the address bar: `fantasy.premierleague.com/entry/`**`1234567`**`/event/8`
5. **Ask Claude:**
   > Prep my FPL team for the next gameweek. My team ID is 1234567. I'm in London.

**Updating to a new version.** Open the skill in Claude (**Plugins → Skills → fpl-gameweek-brief**), choose **Upload new version** and pick the new release ZIP. Always upload the whole ZIP, never SKILL.md by itself: that removes the scripts ([more](docs/INSTALL.md#updating-to-a-new-version)).

## Limits

- **Recommendations only.** The skill never signs in to FPL or changes your team, even if you ask. You make every transfer, captain change and chip yourself in the FPL app.
- **Transfers since the last deadline aren't visible.** FPL publishes squads only after each deadline. If you've made changes, paste your 15 players or a screenshot of your Pick Team screen with the question.
- **Free transfers and selling prices are estimates.** Check the app before a tight move.
- **Claude can't always reach the FPL site.** Some accounts limit which websites Claude's code can open. You then get a thinner brief, without price alerts or mini-leagues.
- **Price predictions are a guide.** FPL's predictor doesn't guarantee a price change.
- **Unofficial.** Not affiliated with the Premier League or Fantasy Premier League; see the [disclaimer](#disclaimer).

## More

- [Ways to install](docs/INSTALL.md): what the Claude app, Claude Code and a scheduled routine each give; other agents; the limits in more detail
- [Mini-leagues and daily checks](docs/MINI-LEAGUES.md): how your picks compare with your rivals', and how to read the numbers
- [Running it on a schedule](docs/SCHEDULING.md): one evening routine that writes the brief and flags price moves
- [Is the brief working?](docs/IS-THE-BRIEF-WORKING.md): how each call scored, and whether following the brief beats doing nothing
- [What's in a brief, and what's inside the repo](docs/WHATS-INSIDE.md): every part of the brief, the files, and the scripts with their options
- [Full sample brief](examples/sample-brief.md), built from real FPL data from November 2026
- [Changelog](CHANGELOG.md)

## Tests

```bash
python3 -m unittest discover -s tests
```

## Disclaimer

This is an unofficial, fan-made project. It is not affiliated with or endorsed by the Premier League or Fantasy Premier League. It uses undocumented public endpoints, which can change without notice. It reads data at run time for your own personal use, and apart from one dated example brief and image, this repository does not redistribute FPL data. Check Fantasy Premier League's terms and conditions, linked from the FPL site, before using it for anything beyond managing your own team.

## License

MIT, see [LICENSE](LICENSE).
