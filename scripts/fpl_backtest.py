#!/usr/bin/env python3
"""Backtest FPL points predictions against gameweeks that have already been played.

For each finished gameweek, every regular player's points are predicted from earlier
gameweeks only, by each model below, and compared with what he actually scored. The
report gives the mean absolute error (MAE, average points a prediction is off by),
RMSE, bias and rank correlation for predictions 1 to 5 gameweeks ahead, and the next
week's MAE by position and by gameweek.

Models:
  heuristic        fpl_snapshot.projected_points, the number the snapshot ranks
                   transfer candidates by, fed with form, points per game and minutes
                   rebuilt as they stood at each deadline. Next week is FPL's ep_next,
                   which equals form for every available player, so it is rebuilt as
                   form; injury flags from the time are not public, so it can't be
                   scaled down for them.
  last_4_gameweeks points per match over the club's last 4 gameweeks, 0 for a match
                   the player missed.
  last_4_apps      points per match over the player's last 4 appearances.

everyone_scores_2 is a reference, not a model: 2 points a match for everyone. It
can't tell players apart, so a model worth using must beat it.

A regular player played in at least 2 of his club's last 4 gameweeks before the
prediction. Blank gameweeks predict 0 and double gameweeks count both matches.

All of it comes from one event/<gw>/live/ request per finished gameweek, plus
bootstrap-static and fixtures: no per-player histories. Live responses are cached on
disk (one folder per day) and requests are spaced out. Standard library only.

    python3 fpl_backtest.py
    python3 fpl_backtest.py --data-dir ./saved_json     # offline
"""

import argparse
import json
import os
import sys
import tempfile
from datetime import date, datetime, timedelta

import fpl_snapshot as snap

FORM_DAYS = 30
HORIZON = 5
WINDOW = 4
MIN_APPEARANCES = 2


def parse_time(text):
    return datetime.fromisoformat(text.replace("Z", "+00:00")) if text else None


class Season:
    """Every player's points per match in the finished gameweeks, and the schedule.

    Methods that look at results take `upto`, the last gameweek a prediction may see,
    so a model can't read the gameweek it is predicting."""

    def __init__(self, boot, fixtures, live):
        self.players = {e["id"]: e for e in boot["elements"]}
        self.teams = {t["id"]: t["short_name"] for t in boot["teams"]}
        self.deadlines = {ev["id"]: parse_time(ev["deadline_time"]) for ev in boot["events"]}
        self.fixtures = fixtures
        self.fixture_by_id = {f["id"]: f for f in fixtures if "id" in f}
        self.finished = sorted(live)
        # matches[pid][gw] = [(fixture id, minutes, points)]; gw_points[pid][gw] = total
        self.matches, self.gw_points, self.gw_stats = {}, {}, {}
        for gw, data in live.items():
            for row in data.get("elements", []):
                pid = row["id"]
                if pid not in self.players:
                    continue
                per_fixture = []
                for part in row.get("explain", []):
                    stats = {s["identifier"]: s for s in part.get("stats", [])}
                    minutes = stats.get("minutes", {}).get("value", 0)
                    points = sum(s.get("points", 0) + s.get("points_modification", 0)
                                 for s in part.get("stats", []))
                    per_fixture.append((part.get("fixture"), minutes, points))
                self.matches.setdefault(pid, {})[gw] = per_fixture
                self.gw_points.setdefault(pid, {})[gw] = row.get("stats", {}).get("total_points", 0)
                self.gw_stats.setdefault(pid, {})[gw] = row.get("stats", {})

    def games_in(self, pid, gw):
        """The player's club's matches in a gameweek: [(opponent, is_home, difficulty)]."""
        return snap.team_fixtures(self.players[pid]["team"], gw, self.fixtures)

    def club_gameweeks(self, pid, upto):
        """Finished gameweeks up to `upto` in which the player's club played."""
        return [gw for gw in self.finished if gw <= upto and self.games_in(pid, gw)]

    def appearances(self, pid, upto):
        """(gameweek, minutes, points) for each match he played in, oldest first."""
        out = []
        for gw in self.finished:
            if gw > upto:
                break
            for _, minutes, points in self.matches.get(pid, {}).get(gw, []):
                if minutes > 0:
                    out.append((gw, minutes, points))
        return out

    def points(self, pid, gw):
        return self.gw_points.get(pid, {}).get(gw, 0)

    def minutes(self, pid, upto):
        return sum(m for _, m, _ in self.appearances(pid, upto))

    def is_regular(self, pid, upto, window=WINDOW, needed=MIN_APPEARANCES):
        recent = self.club_gameweeks(pid, upto)[-window:]
        played = {gw for gw, _, _ in self.appearances(pid, upto)}
        return len(recent) == window and len(played.intersection(recent)) >= needed

    def form(self, pid, upto, at):
        """FPL's form at time `at`: points per club match over the last 30 days."""
        since = at - timedelta(days=FORM_DAYS)
        team = self.players[pid]["team"]
        games = [f for f in self.fixtures
                 if f.get("event") is not None and f["event"] <= upto and f["event"] in self.finished
                 and team in (f["team_h"], f["team_a"])
                 and since < (parse_time(f.get("kickoff_time")) or since) <= at]
        if not games:
            return 0.0
        ids = {f["id"] for f in games}
        total = sum(points for gw in self.finished if gw <= upto
                    for fid, _, points in self.matches.get(pid, {}).get(gw, []) if fid in ids)
        return round(total / len(games), 1)

    def points_per_game(self, pid, upto):
        apps = self.appearances(pid, upto)
        return round(sum(p for _, _, p in apps) / len(apps), 1) if apps else 0.0


def predict_heuristic(season, pid, upto, target):
    """fpl_snapshot.projected_points, with its inputs rebuilt as of the deadline after `upto`."""
    games = season.games_in(pid, target)
    if not games:
        return 0.0
    form = season.form(pid, upto, season.deadlines[upto + 1])
    if target == upto + 1:
        return form * len(games)  # ep_next, which FPL sets to form for an available player
    element = {"ep_next": 0, "form": form, "points_per_game": season.points_per_game(pid, upto),
               "minutes": season.minutes(pid, upto), "team": season.players[pid]["team"]}
    return snap.projected_points(element, [upto + 1, target], season.fixtures, upto)


def predict_last_gameweeks(season, pid, upto, target, window=WINDOW):
    games = season.games_in(pid, target)
    recent = season.club_gameweeks(pid, upto)[-window:]
    matches = sum(len(season.games_in(pid, gw)) for gw in recent)
    if not games or not matches:
        return 0.0
    return sum(season.points(pid, gw) for gw in recent) / matches * len(games)


def predict_last_appearances(season, pid, upto, target, window=WINDOW):
    games = season.games_in(pid, target)
    apps = season.appearances(pid, upto)[-window:]
    if not games or not apps:
        return 0.0
    return sum(p for _, _, p in apps) / len(apps) * len(games)


def predict_constant(season, pid, upto, target, per_match=2.0):
    """A reference, not a model: everyone scores 2 a match, about a regular's median."""
    return per_match * len(season.games_in(pid, target))


MODELS = {
    "heuristic": predict_heuristic,
    "last_4_gameweeks": predict_last_gameweeks,
    "last_4_apps": predict_last_appearances,
}
REFERENCE = {"everyone_scores_2": predict_constant}


def ranks(values):
    """Ranks from 1, ties sharing their average rank."""
    order = sorted(range(len(values)), key=values.__getitem__)
    out = [0.0] * len(values)
    i = 0
    while i < len(order):
        j = i
        while j + 1 < len(order) and values[order[j + 1]] == values[order[i]]:
            j += 1
        for k in range(i, j + 1):
            out[order[k]] = (i + j) / 2 + 1
        i = j + 1
    return out


def rank_correlation(predicted, actual):
    """Spearman's rank correlation: 1 means the order was exactly right, 0 no better than chance."""
    if len(predicted) < 3:
        return None
    a, b = ranks(predicted), ranks(actual)
    ma, mb = sum(a) / len(a), sum(b) / len(b)
    num = sum((x - ma) * (y - mb) for x, y in zip(a, b))
    den = (sum((x - ma) ** 2 for x in a) * sum((y - mb) ** 2 for y in b)) ** 0.5
    return num / den if den else None


def summarise(pairs):
    """MAE, RMSE and bias for (predicted, actual) pairs, or None if there are none."""
    if not pairs:
        return None
    errors = [p - a for p, a in pairs]
    return {"mae": round(sum(abs(e) for e in errors) / len(errors), 3),
            "rmse": round((sum(e * e for e in errors) / len(errors)) ** 0.5, 3),
            "bias": round(sum(errors) / len(errors), 3)}


def backtest(season, models=None, horizon=HORIZON, first_gw=WINDOW + 1):
    """Scores per model by weeks ahead, and the next week's MAE by position and gameweek.

    Rank correlation is worked out within each predicted gameweek and then averaged,
    because what matters for a transfer is the order of the players that week."""
    models = models or {**MODELS, **REFERENCE}
    pairs = {name: {} for name in models}  # name -> (weeks ahead, pos, target) -> [(pred, actual)]
    for upto in season.finished:
        if upto + 1 < first_gw:
            continue
        regulars = [pid for pid in season.players if season.is_regular(pid, upto)]
        for target in range(upto + 1, upto + horizon + 1):
            if target not in season.finished:
                break
            for pid in regulars:
                actual = season.points(pid, target)
                pos = snap.POS[season.players[pid]["element_type"]]
                for name, model in models.items():
                    pairs[name].setdefault((target - upto, pos, target), []).append(
                        (model(season, pid, upto, target), actual))

    def pooled(name, keep):
        return [x for key, xs in pairs[name].items() if keep(*key) for x in xs]

    def mean_rank_correlation(name, weeks):
        per_gw = []
        for target in sorted({t for w, _, t in pairs[name] if w == weeks}):
            xs = pooled(name, lambda w, p, t, target=target: w == weeks and t == target)
            value = rank_correlation([x[0] for x in xs], [x[1] for x in xs])
            if value is not None:
                per_gw.append(value)
        return round(sum(per_gw) / len(per_gw), 3) if per_gw else None

    def mae(xs):
        return (summarise(xs) or {}).get("mae")

    report = {}
    for name in models:
        by_weeks = {}
        for h in range(1, horizon + 1):
            row = summarise(pooled(name, lambda w, p, t, h=h: w == h))
            if row is None:
                continue
            if name not in REFERENCE:
                row["rank_correlation"] = mean_rank_correlation(name, h)
            by_weeks[str(h)] = row
        report[name] = {
            "by_weeks_ahead": by_weeks,
            "next_week_mae_by_position": {p: mae(pooled(name, lambda w, q, t, p=p: w == 1 and q == p))
                                          for p in snap.POS.values()},
            "next_week_mae_by_gameweek": {str(gw): mae(pooled(name, lambda w, p, t, gw=gw: w == 1 and t == gw))
                                          for gw in season.finished if gw >= first_gw},
        }
    counts = {str(h): len(pooled(next(iter(models)), lambda w, p, t, h=h: w == h))
              for h in range(1, horizon + 1)}
    return report, counts


def load(src, finished):
    live = {}
    for gw in finished:
        try:
            live[gw] = src.get(f"event/{gw}/live/")
        except snap.NotFound:
            continue
    return live


def parse_args(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--data-dir", help="Read saved JSON instead of the live API.")
    ap.add_argument("--cache-dir", help="Where live responses are saved (default: a folder per day "
                    "in the system temp folder).")
    ap.add_argument("--pause", type=float, default=1.0, help="Seconds between live requests (default 1).")
    ap.add_argument("--horizon", type=int, default=HORIZON, help="Gameweeks ahead to score (default 5).")
    ap.add_argument("--first-gw", type=int, default=WINDOW + 1,
                    help="First gameweek to predict (default 5, so every model has 4 weeks behind it).")
    return ap.parse_args(argv)


def build(args, src):
    boot = src.get("bootstrap-static/")
    fixtures = src.get("fixtures/")
    finished = [ev["id"] for ev in boot["events"] if ev.get("finished") and ev.get("data_checked", True)]
    if len(finished) < args.first_gw:
        raise SystemExit(f"Only {len(finished)} gameweeks are finished: too few to backtest from "
                         f"GW{args.first_gw}.")
    season = Season(boot, fixtures, load(src, finished))
    report, counts = backtest(season, horizon=args.horizon, first_gw=args.first_gw)
    return {
        "gameweeks_predicted": f"GW{args.first_gw}-{season.finished[-1]}",
        "predictions_scored": counts,
        "regular_player": f"played in at least {MIN_APPEARANCES} of his club's last {WINDOW} gameweeks",
        "models": report,
        "reference": "everyone_scores_2 predicts 2 points a match for every player. It can't tell "
                     "players apart, so a model that doesn't beat it adds nothing. It has no rank "
                     "correlation because it ranks nobody.",
        "notes": [
            "MAE is the average number of points a prediction is off by, RMSE the same with big "
            "misses counting more, bias the average over (+) or under (-) prediction.",
            "MAE is smallest for a guess at the typical (median) score, which for a regular is 1 or "
            "2 points, so a model can lower its MAE by predicting less for everyone. RMSE and rank "
            "correlation (did it put the players in the right order that week; 1 is perfect, 0 is "
            "chance) don't reward that.",
            "Injury and suspension flags from past deadlines aren't public, so no model here "
            "knows a player was ruled out in advance; the snapshot's live ep_next does.",
            "Fixture difficulty for past matches is FPL's current figure, which can differ "
            "slightly from the one shown before the match.",
        ],
    }


def main(argv=None):
    args = parse_args(argv)
    cache = None
    if not args.data_dir:
        cache = args.cache_dir or os.path.join(tempfile.gettempdir(), f"fpl-cache-{date.today()}")
    try:
        out = build(args, snap.Source(args.data_dir, cache_dir=cache, pause=args.pause))
    except snap.FetchError as e:
        raise SystemExit(str(e)) from None
    json.dump(out, sys.stdout, ensure_ascii=False, indent=1)
    print()


if __name__ == "__main__":
    main()
