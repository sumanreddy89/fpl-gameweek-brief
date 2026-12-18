# Ways to install

The [README](../README.md) walks through the recommended route: upload the release ZIP to the Claude app. This page covers the others and what each one gives.

## Which way to install

The three ways give different features, because the scripts need to run and to reach the FPL site.

| | Claude app (upload the release ZIP) | Claude Code (clone into your skills folder) | Scheduled routine (repository attached) |
|---|---|---|---|
| Brief on request | Yes | Yes | Yes |
| Scripts run (exact bank sums, price alerts, mini-leagues, chip plan, track record, the designed page) | Only if code execution is on and Claude's code can reach `fantasy.premierleague.com`. If not, a thinner brief from smaller endpoints. | Yes | Yes, once the FPL site is an allowed domain |
| Runs on its own every evening | No | No | Yes, see [SCHEDULING.md](SCHEDULING.md) |
| Gets updates | Download and upload each new release | `git pull` | Automatically, from `main` |

## Claude app

1. Download `fpl-gameweek-brief.zip` from the latest release (see below for why not GitHub's own download).
2. In Claude, go to **Settings → Capabilities** and turn on **Code execution and file creation**.
3. Open **Plugins** in Claude's sidebar, click **Add → Upload plugin**, and pick the ZIP. (If your account still shows **Customize**, go to **Customize → Skills**, click **+**, then **Create skill → Upload a skill**.)

### Updating to a new version

Open the skill in Claude (**Plugins → Skills → fpl-gameweek-brief**), choose **Upload new version** and pick the new release ZIP. Always upload the ZIP, never SKILL.md by itself: uploading the file alone replaces the whole skill and removes its scripts, and the brief then runs without its data.

### Troubleshooting

If Claude can't find `fpl_snapshot.py`, the skill was uploaded without its scripts. Upload the release ZIP again.

### Why the release ZIP

Use `fpl-gameweek-brief.zip` from the [latest release](https://github.com/sumanreddy89/fpl-gameweek-brief/releases/latest) rather than **Code → Download ZIP**: Claude needs the folder inside the ZIP to be named exactly `fpl-gameweek-brief`, and GitHub's own download adds `-main` to it.

## Claude Code

Clone the repository into your skills folder:

```bash
git clone https://github.com/sumanreddy89/fpl-gameweek-brief ~/.claude/skills/fpl-gameweek-brief
```

Run `git pull` in that folder to update.

## Scheduled routine

See [SCHEDULING.md](SCHEDULING.md).

## Other agents

The skill uses the open Agent Skills layout: a folder containing a `SKILL.md`. Agents that support the same format can load it from wherever they keep skills.

## Limits in more detail

- **Recent transfers aren't visible.** FPL only publishes a squad after each deadline, so transfers made since the last one won't appear. Paste your current 15 players or a screenshot of your Pick Team screen along with the question. Any list works: one per line or comma-separated, with or without prices and clubs. If a name doesn't match, the brief tells you every one that didn't, with the closest names.
- **Free transfers are an estimate,** based on the current rules: +1 each gameweek and a maximum of 5. A Wildcard or Free Hit week neither uses one nor adds one. Check the number in the app.
- **Selling prices are an estimate,** worked out from your public transfer log. Check the app if a move is tight on budget.
- **Claude can't always reach the FPL site.** Some accounts limit which websites Claude's code can open. The skill then falls back to a browser tool or to smaller endpoints when that happens. Price alerts and mini-league analysis need the scripts to reach the site.
- **Price predictions are a guide.** FPL's predictor doesn't guarantee a price change.
