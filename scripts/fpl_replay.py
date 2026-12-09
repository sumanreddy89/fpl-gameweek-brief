#!/usr/bin/env python3
"""Research: replay the solver at past deadlines on real managers' squads.

For each sampled manager and each past deadline, the solver gets the squad, bank,
estimated free transfers and selling prices the manager really had, and projections made
only from data before that deadline (the backtest's model). Its plans are then scored on
actual points over the next gameweeks, against doing nothing and against what the
manager really did. Each week's XI is picked by that week's projections and scored with
FPL's substitution rules, with no captain on either side.

Managers: about 10 from the top of the overall league and 15 spread (log-spaced) between
two deeper ranks, reported as separate groups. Requests: one standings page per manager,
the manager's history, transfers and picks, and one price history per player in a squad
or the solver's pool. Everything is cached on disk (default ~/.cache/fpl-replay), so a
re-run fetches nothing. This is a research script: nothing in the brief reads it.

    python3 scripts/fpl_replay.py --rows rows.json            # run, then print the report
    python3 scripts/fpl_replay.py --report rows.json          # the report from saved rows
"""

import argparse
import json
import os
import statistics
import sys

import fpl_model as model
import fpl_outcomes as oc
import fpl_snapshot as snap
import fpl_solve as solver

OVERALL = 314
PAGE = 50


class Replay:
    """The season and the projections as they stood before each deadline."""

    def __init__(self, src, horizon):
        self.src, self.horizon = src, horizon
        self.boot = src.get("bootstrap-static/")
        self.by_id = {e["id"]: e for e in self.boot["elements"]}
        self.pos = {p: snap.POS[e["element_type"]] for p, e in self.by_id.items()}
        finished = [ev["id"] for ev in self.boot["events"] if ev.get("finished") and ev.get("data_checked", True)]
        live = {g: src.get(f"event/{g}/live/") for g in finished}
        self.stats = {g: {e["id"]: e["stats"] for e in live[g]["elements"]} for g in finished}
        self.season = model.Season(self.boot, src.get("fixtures/"), live)
        self.last = max(finished)
        self.limits = solver.formation_limits(self.boot)
        settings = self.boot.get("game_settings", {})
        self.club_limit = settings.get("squad_team_limit", snap.DEFAULT_CLUB_LIMIT)
        extra = settings.get("max_extra_free_transfers")
        self.cap = extra + 1 if extra is not None else snap.DEFAULT_MAX_FREE_TRANSFERS
        self._projectors, self._proj, self._ranked = {}, {}, {}

    def proj(self, pid, g, w):
        """Projected points in gameweek w, from data before gameweek g's deadline."""
        key = (pid, g, w)
        if key not in self._proj:
            if g not in self._projectors:
                self._projectors[g] = model.Projector(self.season, g - 1)
            self._proj[key] = self._projectors[g].gameweek(pid, w)[0]
        return self._proj[key]

    def horizon_points(self, pid, g):
        return [self.proj(pid, g, w) for w in range(g, g + self.horizon)]

    def ranked(self, g):
        """Every player with a positive projection, best first, per position."""
        if g not in self._ranked:
            out = {}
            for p in self.by_id:
                out.setdefault(self.pos[p], []).append((sum(self.horizon_points(p, g)), p))
            self._ranked[g] = {k: [p for t, p in sorted(v, reverse=True) if t > 0] for k, v in out.items()}
        return self._ranked[g]

    def price(self, pid, g):
        """The player's price in gameweek g, from his price history."""
        try:
            rows = self.src.get(f"element-summary/{pid}/").get("history", [])
        except snap.NotFound:
            rows = []
        before = [r for r in rows if r["round"] <= g]
        if before:
            return max(before, key=lambda r: (r["round"], r.get("kickoff_time") or ""))["value"]
        if rows:
            return rows[0]["value"]
        e = self.by_id[pid]
        return e["now_cost"] - e.get("cost_change_start", 0)

    def lineup(self, ids, w):
        """Best XI by that week's projections, then the bench: goalkeeper first. No captain."""
        values = {p: self.proj(p, w, w) for p in ids}
        by_pos = {}
        for p in sorted(ids, key=lambda p: -values[p]):
            by_pos.setdefault(self.pos[p], []).append(p)
        xi, rest = [], []
        for k, (low, high) in self.limits.items():
            xi += by_pos.get(k, [])[:low]
            rest += by_pos.get(k, [])[low:high]
        rest.sort(key=lambda p: -values[p])
        xi += rest[:11 - len(xi)]
        bench = sorted([p for p in ids if p not in xi], key=lambda p: (self.pos[p] != "GK", -values[p]))
        return [{"element": p, "position": n} for n, p in enumerate(xi + bench, 1)]

    def actual(self, squads, g):
        """Actual points: squads[i] is the squad in gameweek g+i."""
        return sum(oc.score(self.lineup(ids, g + i), None, self.stats[g + i], self.pos)
                   for i, ids in enumerate(squads))


def swap(squad, outs, ins):
    return [ins[list(outs).index(p)] if p in outs else p for p in squad]


def decide(rp, team_id, g, history, transfers):
    """One decision: the solver at gameweek g's deadline with the manager's real state,
    and what each option scored. None when there's no squad to start from."""
    src, H = rp.src, rp.horizon
    current = history.get("current", [])
    started = min(r["event"] for r in current)
    if g <= started:
        return None
    fh = snap.free_hit_weeks(history)
    base_gw = g - 1
    while base_gw in fh:
        base_gw -= 1
    try:
        picks = src.get(f"entry/{team_id}/event/{base_gw}/picks/")
    except snap.NotFound:
        return None
    squad = [p["element"] for p in picks["picks"]]
    bank = picks["entry_history"]["bank"]
    free = snap.estimate_free_transfers(history, started, g, rp.cap)
    latest = {}
    for t in sorted(transfers, key=lambda t: t.get("time") or ""):
        if t["event"] < g and t["event"] not in fh:
            latest[t["element_in"]] = t["element_in_cost"]
    bought = {p: latest.get(p, rp.by_id[p]["now_cost"] - rp.by_id[p].get("cost_change_start", 0)) for p in squad}
    selling = {p: snap.selling_price(bought[p], rp.price(p, g)) for p in squad}
    pool = []
    for ordered in rp.ranked(g).values():
        pool += [p for p in ordered if p not in squad][:solver.POOL]
    ids = set(squad) | set(pool)
    players = {p: dict(rp.by_id[p], now_cost=rp.price(p, g)) for p in ids}
    team = solver.Team(squad, bank, selling, players, {p: rp.horizon_points(p, g) for p in ids},
                       rp.limits, rp.club_limit)
    found = solver.search(team, pool, min(5, max(2, free + 1)))
    scored = []
    for (outs, ins), weekly in found.items():
        r = solver.score(team, outs, ins, weekly, free)
        r.update(outs=outs, ins=ins)
        scored.append(r)
    scored.sort(key=lambda r: (-r["adjusted_gain"], -r["raw_gain"], len(r["ins"])))
    distinct, seen = [], set()
    for r in scored:
        if r["outs"] not in seen:
            seen.add(r["outs"])
            distinct.append(r)
    choice, _ = solver.recommend(distinct, free, rp.cap)
    waiting = solver.then_next(team, pool, (), (), min(rp.cap, free + 1))
    best = distinct[choice] if choice is not None else None
    moving = None
    if best:
        moving = solver.then_next(team, pool, best["outs"], best["ins"],
                                  min(rp.cap, max(free - len(best["ins"]), 0) + 1), best["hits"])
    # The live solver's rule: roll unless moving beats rolling by the noise floor (not at the cap).
    rolled = bool(moving and waiting and free < rp.cap
                  and moving["adjusted_gain"] - waiting["adjusted_gain"] < solver.NOISE_FLOOR)
    nothing = rp.actual([squad] * H, g)

    def outcome(plan):
        return rp.actual([swap(squad, plan["outs"], plan["ins"])] * H, g) - nothing - solver.HIT * plan["hits"]

    by_hits = {}
    for r in distinct:
        by_hits.setdefault(r["hits"], r)
    row = {"team": team_id, "gw": g, "free": free,
           "move": best is not None and not rolled, "rolled_by_two_step": rolled,
           "best_by_hits": {str(h): {"pred": r["adjusted_gain"], "points_gain": r["points_gain"],
                                     "actual": outcome(r), "n": len(r["ins"])}
                            for h, r in by_hits.items() if h <= 2}}
    if best:
        row["recommended"] = {"hits": best["hits"], "pred": best["adjusted_gain"], "actual": outcome(best),
                              "n": len(best["ins"])}
    if waiting:
        later = swap(squad, waiting["outs"], waiting["ins"])
        row["roll_path"] = {"pred": waiting["adjusted_gain"],
                            "actual": rp.actual([squad] + [later] * (H - 1), g) - nothing}
    if moving:
        now = swap(squad, best["outs"], best["ins"])
        later = swap(now, moving["outs"], moving["ins"])
        row["move_path"] = {"pred": moving["adjusted_gain"],
                            "actual": rp.actual([now] + [later] * (H - 1), g) - nothing - solver.HIT * best["hits"]}
    # The manager's own decision at this deadline, held for the horizon like the solver's
    # plan (a Free Hit squad lasts its one gameweek, then the squad reverts), less its hits.
    try:
        chosen = [p["element"] for p in src.get(f"entry/{team_id}/event/{g}/picks/")["picks"]]
        squads = [chosen] + ([squad] if g in fh else [chosen]) * (H - 1)
        hit = next((r.get("event_transfers_cost") or 0 for r in current if r["event"] == g), 0)
        row["real_decision"] = {"actual": rp.actual(squads, g) - nothing - hit, "hits_cost": hit,
                                "transfers": next((r.get("event_transfers") or 0 for r in current
                                                   if r["event"] == g), 0)}
    except snap.NotFound:
        pass
    # What the manager really did over the same gameweeks, scored the same way, less real hits.
    real, cost = [], 0
    for w in range(g, g + H):
        try:
            real.append([p["element"] for p in src.get(f"entry/{team_id}/event/{w}/picks/")["picks"]])
        except snap.NotFound:
            return row
        cost += next((r.get("event_transfers_cost") or 0 for r in current if r["event"] == w), 0)
    row["real"] = {"actual": rp.actual(real, g) - nothing - cost, "hits_cost": cost,
                   "chips": sorted({c["name"] for c in history.get("chips", []) if g <= c["event"] < g + H})}
    return row


def managers(src, top, deep, deep_from, deep_to):
    """(group, rank, entry id): top ranks every 200/top, deep ranks log-spaced."""
    def entry_at(rank):
        page = (rank - 1) // PAGE + 1
        results = src.get(f"leagues-classic/{OVERALL}/standings/?page_standings={page}")["standings"]["results"]
        return results[min((rank - 1) % PAGE, len(results) - 1)]["entry"]

    out = [("top", r, entry_at(r)) for r in range(1, 200, max(1, 200 // top))][:top]
    for i in range(deep):
        rank = round(deep_from * (deep_to / deep_from) ** (i / max(1, deep - 1)))
        out.append(("deep", rank, entry_at(rank)))
    return out


def run(src, sample, first_gw, horizon):
    rp = Replay(src, horizon)
    rows = []
    for group, rank, team_id in sample:
        history = src.get(f"entry/{team_id}/history/")
        if not history.get("current"):
            continue
        transfers = src.get(f"entry/{team_id}/transfers/")
        for g in range(first_gw, rp.last - horizon + 2):
            row = decide(rp, team_id, g, history, transfers)
            if row:
                rows.append({"group": group, "rank": rank, **row})
        print(f"{group} {rank}: done, {src.fetched} requests so far", file=sys.stderr, flush=True)
    return rows


# --- the report ----------------------------------------------------------------

def stat(xs):
    """Mean, standard error and n of a list, or None."""
    if not xs:
        return None
    se = statistics.stdev(xs) / len(xs) ** 0.5 if len(xs) > 1 else None
    return {"mean": round(statistics.mean(xs), 1), "se": None if se is None else round(se, 1), "n": len(xs)}


def share(flags):
    return round(100 * sum(flags) / len(flags)) if flags else None


def clustered(rows, key):
    """Per manager: the total and the mean of key over his decisions. The standard error of
    the managers' means treats each manager as one data point."""
    by_team = {}
    for r in rows:
        value = key(r)
        if value is not None:
            by_team.setdefault(r["team"], []).append(value)
    totals = [sum(v) for v in by_team.values()]
    return {"managers": len(by_team), "ahead": sum(t > 0 for t in totals), "behind": sum(t < 0 for t in totals),
            "per_decision_by_manager": stat([statistics.mean(v) for v in by_team.values()])}


def group_report(rows):
    moves = [r for r in rows if r["move"]]
    rec = [r["recommended"]["actual"] for r in moves]
    out = {
        "decisions": len(rows), "managers": len({r["team"] for r in rows}),
        "free_transfers": {str(k): sum(r["free"] == k for r in rows) for k in range(1, 6)},
        "recommended": {"move": len(moves), "roll": len(rows) - len(moves),
                        "hits": sum(r["recommended"]["hits"] > 0 for r in moves)},
        "plan_vs_nothing": {"predicted": stat([r["recommended"]["pred"] for r in moves]), "actual": stat(rec),
                            "beat_nothing_pct": share([a > 0 for a in rec])},
    }
    paths = [r for r in moves if "move_path" in r and "roll_path" in r]
    diff = [r["move_path"]["actual"] - r["roll_path"]["actual"] for r in paths]
    out["move_vs_roll"] = {"predicted": stat([r["move_path"]["pred"] - r["roll_path"]["pred"] for r in paths]),
                           "actual": stat(diff), "moving_won_pct": share([d > 0 for d in diff])}
    out["by_plan_size"] = {}
    for label, keep in (("1", lambda n: n == 1), ("2", lambda n: n == 2), ("3+", lambda n: n >= 3)):
        sel = [r for r in moves if keep(r["recommended"]["n"])]
        out["by_plan_size"][label] = {
            "predicted": stat([r["recommended"]["pred"] for r in sel]),
            "actual": stat([r["recommended"]["actual"] for r in sel]),
            "beat_nothing_pct": share([r["recommended"]["actual"] > 0 for r in sel]),
            "beat_rolling_pct": share([r["move_path"]["actual"] > r["roll_path"]["actual"]
                                       for r in sel if "move_path" in r and "roll_path" in r])}
    # Per manager: the solver's call (the plan when it moves, nothing when it rolls) vs nothing.
    out["by_manager"] = clustered(rows, lambda r: r["recommended"]["actual"] if r["move"] else 0)
    real = [r for r in rows if "real" in r]
    solver_path = [(r["move_path"]["actual"] if r["move"] else r["roll_path"]["actual"]) for r in real
                   if ("move_path" in r if r["move"] else "roll_path" in r)]
    out["against_real_managers"] = {
        "decisions": len(real),
        "real_vs_nothing": stat([r["real"]["actual"] for r in real]),
        "solver_path_vs_nothing": stat(solver_path),
        "solver_path_minus_real": stat([s - r["real"]["actual"] for s, r in zip(solver_path, real)]),
        "solver_beat_real_pct": share([s > r["real"]["actual"] for s, r in zip(solver_path, real)]),
        "by_manager": clustered(real, lambda r: (r["move_path"]["actual"] if r["move"] else
                                                 r["roll_path"]["actual"]) - r["real"]["actual"]
                                if ("move_path" in r if r["move"] else "roll_path" in r) else None),
    }
    # One deadline each: the solver's call (its plan, or nothing when it rolls) against the
    # manager's own decision at the same deadline, both held for the horizon.
    same = [r for r in rows if "real_decision" in r]

    def call(r):
        return r["recommended"]["actual"] if r["move"] else 0

    out["against_real_decision"] = {
        "decisions": len(same),
        "real_decision_vs_nothing": stat([r["real_decision"]["actual"] for r in same]),
        "solver_call_vs_nothing": stat([call(r) for r in same]),
        "solver_minus_real": stat([call(r) - r["real_decision"]["actual"] for r in same]),
        "solver_better_pct": share([call(r) > r["real_decision"]["actual"] for r in same]),
        "tied_pct": share([call(r) == r["real_decision"]["actual"] for r in same]),
        "by_manager": clustered(same, lambda r: call(r) - r["real_decision"]["actual"]),
        "when_solver_moves": stat([call(r) - r["real_decision"]["actual"] for r in same if r["move"]]),
        "when_solver_rolls": stat([call(r) - r["real_decision"]["actual"] for r in same if not r["move"]]),
    }
    best0 = [r["best_by_hits"]["0"] for r in rows if "0" in r["best_by_hits"]]
    out["noise_floor"] = {f"{lo} to {hi}": {"predicted": stat([b["pred"] for b in sel]),
                                            "actual": stat([b["actual"] for b in sel]),
                                            "positive_pct": share([b["actual"] > 0 for b in sel])}
                          for lo, hi in ((-99, 3), (3, 6), (6, 10), (10, 99))
                          for sel in [[b for b in best0 if lo <= b["pred"] < hi]] if sel}
    gain = sum(b["points_gain"] for b in best0)
    out["implied_factor"] = round(sum(b["actual"] for b in best0) / gain, 2) if gain else None
    pairs = [(r["best_by_hits"]["1"], r["best_by_hits"]["0"]) for r in rows
             if "1" in r["best_by_hits"] and "0" in r["best_by_hits"]]
    out["hits"] = {label: {"predicted_margin": stat([a["pred"] - b["pred"] for a, b in sel]),
                           "actual_margin": stat([a["actual"] - b["actual"] for a, b in sel]),
                           "hit_paid_pct": share([a["actual"] > b["actual"] for a, b in sel])}
                   for label, keep in (("below 0", lambda m: m < 0), ("0 to 5", lambda m: 0 <= m < solver.HIT_MARGIN),
                                       ("5 or more", lambda m: m >= solver.HIT_MARGIN))
                   for sel in [[(a, b) for a, b in pairs if keep(a["pred"] - b["pred"])]] if sel}
    return out


def report(rows):
    gws = sorted({r["gw"] for r in rows})
    return {
        "decisions_at": f"GW{gws[0]}-{gws[-1]}" if gws else None,
        "groups": {g: group_report([r for r in rows if r["group"] == g])
                   for g in sorted({r["group"] for r in rows})},
        "notes": [
            "Actual gains are points over doing nothing for the horizon, after hits. Standard errors "
            "by decision understate the uncertainty: a manager's decisions share his squad and every "
            "manager shares the same gameweeks. by_manager treats each manager as one data point.",
            "Past injury flags aren't public, so the replayed solver is blind to team news.",
            "Managers are sampled by today's rank. The top group is chosen in a way that favours "
            "their squads as they were, so doing nothing looks good there by construction.",
            "The adjustment factor was fitted on the backtest's gameweeks, which overlap the replay's, "
            "so agreement with it is partly in-sample.",
            "against_real_decision compares one deadline with one deadline: the solver's call "
            "against the squad the manager really chose then, both held for the horizon, so it's the "
            "fair comparison of a single decision. The managers knew team news; the solver didn't.",
            "against_real_managers: the solver's path is its call now plus next week's free transfers; "
            "the managers made every transfer and chip they really made, but chips aren't scored here "
            "(no captain, no Bench Boost) and their real hits are taken off.",
        ],
    }


def parse_args(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--rows", help="write the per-decision rows here")
    ap.add_argument("--report", metavar="ROWS", help="print the report from saved rows and stop")
    ap.add_argument("--entries", action="append", default=[], metavar="GROUP=ID,ID",
                    help="managers to replay instead of sampling the overall league; repeat")
    ap.add_argument("--top", type=int, default=10, help="managers from the top 200 (default 10)")
    ap.add_argument("--deep", type=int, default=15, help="managers from the deeper ranks (default 15)")
    ap.add_argument("--deep-from", type=int, default=100_000)
    ap.add_argument("--deep-to", type=int, default=2_000_000)
    ap.add_argument("--first-gw", type=int, default=5, help="first deadline to replay (default 5)")
    ap.add_argument("--horizon", type=int, default=solver.HORIZON)
    ap.add_argument("--cache-dir", default=os.path.expanduser("~/.cache/fpl-replay"))
    ap.add_argument("--pause", type=float, default=1.0)
    ap.add_argument("--data-dir", help="read saved JSON instead of the live API (tests)")
    return ap.parse_args(argv)


def main(argv=None):
    args = parse_args(argv)
    if args.report:
        with open(args.report, encoding="utf-8") as f:
            rows = json.load(f)
    else:
        src = snap.Source(args.data_dir, cache_dir=None if args.data_dir else args.cache_dir, pause=args.pause)
        if args.entries:
            sample = [(group, None, int(e)) for text in args.entries
                      for group, _, ids in [text.partition("=")] for e in ids.split(",") if e]
        else:
            sample = managers(src, args.top, args.deep, args.deep_from, args.deep_to)
        rows = run(src, sample, args.first_gw, args.horizon)
        if args.rows:
            with open(args.rows, "w", encoding="utf-8") as f:
                json.dump(rows, f)
    json.dump(report(rows), sys.stdout, indent=1)
    print()


if __name__ == "__main__":
    main()
