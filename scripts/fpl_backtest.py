#!/usr/bin/env python3
"""Backtest FPL points predictions against gameweeks that have already been played.

For each finished gameweek, every regular player's points are predicted from earlier
gameweeks only, by each model below, and compared with what he actually scored. The
report gives, for predictions 1 to 5 gameweeks ahead:

  - mean absolute error (MAE, average points a prediction is off by), RMSE, bias and
    rank correlation, for every regular and for those who then played 60+ minutes
  - the decision test: in each position, how many points the model's top 20 players
    actually scored over the next 5 gameweeks
  - calibration: predicted against actual points by tenth of the predictions
  - how many gameweeks each model beats each baseline in, and the ship test

Models:
  model            fpl_model.py: minutes, xG and xA per 90, clean-sheet chance from
                   club xG for and against, and the rest of FPL's scoring rules.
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

The ship test for the model: at every horizon from 1 to 5 gameweeks, better rank
correlation and RMSE than both baselines, and better RMSE than everyone_scores_2.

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
from datetime import date

import fpl_model as model
import fpl_snapshot as snap
from fpl_model import Season  # noqa: F401  (tests and callers build a Season from here)

HORIZON = 5
WINDOW = 4
MIN_APPEARANCES = 2
TOP_N = 20
PLAYED = 60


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


def predict_model(season, pid, upto, target):
    projectors = season.__dict__.setdefault("_projectors", {})
    if upto not in projectors:
        projectors[upto] = model.Projector(season, upto)
    return projectors[upto].gameweek(pid, target)[0]


def predict_constant(season, pid, upto, target, per_match=2.0):
    """A reference, not a model: everyone scores 2 a match, about a regular's median."""
    return per_match * len(season.games_in(pid, target))


BASELINES = {"last_4_gameweeks": predict_last_gameweeks, "last_4_apps": predict_last_appearances}
MODELS = {"model": predict_model, "heuristic": predict_heuristic, **BASELINES}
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


def mean_rank_correlation(rows):
    """Rank correlation within each predicted gameweek, averaged: what matters for a
    transfer is the order of the players that week."""
    per_gw = {}
    for r in rows:
        per_gw.setdefault(r["target"], []).append(r)
    values = [rank_correlation([r["pred"] for r in rs], [r["actual"] for r in rs]) for rs in per_gw.values()]
    values = [v for v in values if v is not None]
    return round(sum(values) / len(values), 3) if values else None


def scores(rows, ranked=True):
    out = summarise([(r["pred"], r["actual"]) for r in rows])
    if out is not None and ranked:
        out["rank_correlation"] = mean_rank_correlation(rows)
    return out


def calibration(rows, bins=10):
    """Mean predicted against mean actual points in each tenth of the predictions, lowest first."""
    rows = sorted(rows, key=lambda r: r["pred"])
    out = []
    for i in range(bins):
        part = rows[len(rows) * i // bins:len(rows) * (i + 1) // bins]
        if part:
            out.append({"predicted": round(sum(r["pred"] for r in part) / len(part), 2),
                        "actual": round(sum(r["actual"] for r in part) / len(part), 2), "n": len(part)})
    total_pred = sum(r["pred"] for r in rows)
    ratio = round(total_pred / sum(r["actual"] for r in rows), 3) if rows and any(r["actual"] for r in rows) else None
    return {"by_tenth": out, "predicted_over_actual": ratio}


def decision_test(season, rows, names, horizon, top_n=TOP_N):
    """For each prediction date with `horizon` finished gameweeks after it, take each
    model's top_n players per position by predicted points over those gameweeks and
    average what they actually scored. `hindsight` is the best top_n, for scale."""
    preds, actual = {}, {}
    for r in rows:
        if r["target"] - r["upto"] <= horizon:
            key = (r["upto"], r["pid"])
            preds.setdefault(r["model"], {}).setdefault(key, {})[r["target"]] = r["pred"]
            actual.setdefault(key, {})[r["target"]] = r["actual"]
    full = {k for k, v in actual.items() if len(v) == horizon}
    uptos = sorted({u for u, _ in full})
    out = {name: {} for name in [*names, "all_regulars", "hindsight"]}
    for pos in snap.POS.values():
        totals = {name: [] for name in out}
        for upto in uptos:
            keys = [k for k in full if k[0] == upto
                    and snap.POS[season.players[k[1]]["element_type"]] == pos]
            if len(keys) < top_n:
                continue
            got = {k: sum(actual[k].values()) for k in keys}
            for name in names:
                best = sorted(keys, key=lambda k, n=name: (-sum(preds[n][k].values()), k[1]))[:top_n]
                totals[name].append(sum(got[k] for k in best) / top_n)
            totals["all_regulars"].append(sum(got.values()) / len(keys))
            totals["hindsight"].append(sum(sorted(got.values(), reverse=True)[:top_n]) / top_n)
        for name, values in totals.items():
            out[name][pos] = round(sum(values) / len(values), 2) if values else None
    return {"prediction_dates": [f"after GW{u}" for u in uptos], "points_per_player": out}


def head_to_head(rows, name, rivals, horizon, rank=True):
    """In how many predicted gameweeks `name` beat each rival, by RMSE and by rank correlation."""
    by = {}
    for r in rows:
        by.setdefault((r["model"], r["target"] - r["upto"], r["target"]), []).append(r)
    out = {}
    for rival in rivals:
        row = {}
        for h in range(1, horizon + 1):
            gws = sorted(t for m, w, t in by if m == name and w == h)
            rmse_wins = sum(scores(by[(name, h, t)], False)["rmse"] < scores(by[(rival, h, t)], False)["rmse"]
                            for t in gws)
            cell = {"rmse_wins": f"{rmse_wins}/{len(gws)}"}
            if rank:
                rank_wins = sum((rank_correlation([r["pred"] for r in by[(name, h, t)]],
                                                  [r["actual"] for r in by[(name, h, t)]]) or 0)
                                > (rank_correlation([r["pred"] for r in by[(rival, h, t)]],
                                                    [r["actual"] for r in by[(rival, h, t)]]) or 0)
                                for t in gws)
                cell["rank_wins"] = f"{rank_wins}/{len(gws)}"
            row[str(h)] = cell
        out[rival] = row
    return out


def ship_test(report, horizon):
    """The model ships if, at every horizon, it beats both baselines on rank correlation and
    RMSE and beats everyone_scores_2 on RMSE. Lists every comparison it lost."""
    def get(name, h):
        return report[name]["by_weeks_ahead"].get(str(h)) or {}

    def beats(mine, theirs, higher):
        """A missing value (no order to rank, say) counts as a loss, not a pass."""
        if mine is None or theirs is None:
            return mine is not None
        return mine > theirs if higher else mine < theirs

    lost = []
    for h in range(1, horizon + 1):
        mine = get("model", h)
        if not mine:
            continue
        rivals = [(r, "rank_correlation", True) for r in BASELINES] + [(r, "rmse", False) for r in BASELINES]
        rivals.append(("everyone_scores_2", "rmse", False))
        for rival, metric, higher in rivals:
            theirs = get(rival, h).get(metric)
            if not beats(mine.get(metric), theirs, higher):
                lost.append(f"{h} ahead: {metric} {mine.get(metric)} vs {rival} {theirs}")
    return {"passes": not lost, "lost": lost}


def backtest(season, models=None, horizon=HORIZON, first_gw=WINDOW + 1):
    """Every model's prediction for every regular player, scored several ways."""
    models = models or {**MODELS, **REFERENCE}
    rows = []
    for upto in season.finished:
        if upto + 1 < first_gw:
            continue
        regulars = [pid for pid in season.players if season.is_regular(pid, upto)]
        for target in range(upto + 1, upto + horizon + 1):
            if target not in season.finished:
                break
            for pid in regulars:
                actual = season.points(pid, target)
                played = season.minutes_in(pid, target) >= PLAYED
                pos = snap.POS[season.players[pid]["element_type"]]
                for name, predict in models.items():
                    rows.append({"model": name, "upto": upto, "target": target, "pid": pid, "pos": pos,
                                 "pred": predict(season, pid, upto, target), "actual": actual,
                                 "played_60": played})

    def pick(name, **keep):
        return [r for r in rows if r["model"] == name
                and all((r["target"] - r["upto"] if k == "weeks" else r[k]) == v for k, v in keep.items())]

    report = {}
    for name in models:
        ranked = name not in REFERENCE
        mine = pick(name)
        report[name] = {
            "by_weeks_ahead": {str(h): scores(pick(name, weeks=h), ranked) for h in range(1, horizon + 1)
                               if pick(name, weeks=h)},
            "by_weeks_ahead_played_60": {str(h): scores(pick(name, weeks=h, played_60=True), ranked)
                                         for h in range(1, horizon + 1) if pick(name, weeks=h)},
            "next_week_mae_by_position": {p: (scores(pick(name, weeks=1, pos=p), False) or {}).get("mae")
                                          for p in snap.POS.values()},
            "next_week_mae_by_gameweek": {str(gw): (scores(pick(name, weeks=1, target=gw), False) or {}).get("mae")
                                          for gw in season.finished if gw >= first_gw},
            "calibration": calibration(mine),
        }
    counts = {str(h): len(pick(next(iter(models)), weeks=h)) for h in range(1, horizon + 1)}
    ranked_models = [m for m in models if m not in REFERENCE]
    extra = {"decision_test": decision_test(season, rows, ranked_models, horizon)}
    candidates = [m for m in ("model", "heuristic") if m in models]
    extra["gameweeks_won"] = {
        m: {**head_to_head(rows, m, [b for b in BASELINES if b in models], horizon),
            **head_to_head(rows, m, [r for r in REFERENCE if r in models], horizon, rank=False)}
        for m in candidates}
    if "model" in models and all(b in models for b in [*BASELINES, *REFERENCE]):
        extra["ship_test"] = ship_test(report, horizon)
    return report, counts, extra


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
    ap.add_argument("--last-gw", type=int, help="Ignore results after this gameweek (to hold some back).")
    return ap.parse_args(argv)


def build(args, src):
    boot = src.get("bootstrap-static/")
    fixtures = src.get("fixtures/")
    finished = [ev["id"] for ev in boot["events"] if ev.get("finished") and ev.get("data_checked", True)
                and (args.last_gw is None or ev["id"] <= args.last_gw)]
    if len(finished) < args.first_gw:
        raise SystemExit(f"Only {len(finished)} gameweeks are finished: too few to backtest from "
                         f"GW{args.first_gw}.")
    season = Season(boot, fixtures, load(src, finished))
    report, counts, extra = backtest(season, horizon=args.horizon, first_gw=args.first_gw)
    return {
        "gameweeks_predicted": f"GW{args.first_gw}-{season.finished[-1]}",
        "predictions_scored": counts,
        "regular_player": f"played in at least {MIN_APPEARANCES} of his club's last {WINDOW} gameweeks",
        "ship_test": extra.get("ship_test"),
        "models": report,
        "decision_test": extra["decision_test"],
        "gameweeks_won": extra["gameweeks_won"],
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
            "by_weeks_ahead_played_60 keeps only players who then played 60+ minutes, so it shows "
            "how well points were predicted once minutes were right.",
            "decision_test: average actual points per player, over the next "
            f"{HORIZON} gameweeks, of each model's top {TOP_N} per position. all_regulars is the "
            "average regular; hindsight the best possible top 20.",
            "calibration: predicted_over_actual above 1 means the model runs high.",
            "Injury and suspension flags from past deadlines aren't public, so no model here "
            "knows a player was ruled out in advance; the live projections do.",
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
