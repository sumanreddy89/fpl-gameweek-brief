#!/usr/bin/env python3
"""Is the brief working? Outcome and cause, one gameweek at a time.

Prints one JSON object per line, one per gameweek played, oldest first.

Outcome: points after hits, gameweek rank and percentile, overall rank and percentile,
points against the gameweek average, and against the top managers' average when that
was recorded (from fpl_elite.py output or --top-average).

Cause: three point totals for the same gameweek, all after hits.
- actual: what the manager scored.
- did_nothing: last week's squad, XI, bench order, captain and vice, no transfers, no chip.
- followed: the brief's recorded call, applied to last week's squad.
advice_value = followed - did_nothing. execution_gap = actual - followed.

Transfers over several weeks: the advice value credits a transfer only in its own week.
Each row also lists every recorded transfer for that gameweek with points for the player
in and the player out over the next 3 and 5 gameweeks finished so far (from the transfer's
week), and whether the manager made it. The summary totals them for calls made and skipped.

Calls come from --call lines and --calls-file, as for fpl_scorecard.py. This script
stores nothing: whatever keeps the calls can keep the rows too. With --summary it
prints one object instead: rolling percentile, before and after the brief, totals by
decision type, sample sizes and a one-line strip for the brief.

Requests: the entry history, then one picks and one live request per gameweek, paced
and cached on disk for the day. No per-player requests. Standard library only.

    python3 scripts/fpl_outcomes.py --team-id 1234567 --calls-file calls.txt
    python3 scripts/fpl_outcomes.py --team-id 1234567 --brief-since 9 --summary
"""

import argparse
import json
import math
import os
import statistics
import sys
import tempfile
from datetime import date, datetime, timezone

import fpl_snapshot as snap
from fpl_scorecard import load_calls

HIT = 4
ROLLING = 5
WINDOWS = (3, 5)  # gameweeks a transfer is scored over, from its own week
MIN_WEEKS = 6  # weeks on each side before a before-and-after difference may be called
MIN_FORMATION = {"GK": 1, "DEF": 3, "MID": 2, "FWD": 1}
CHIP_NAMES = {**snap.CHIP_NAMES, "none": "no chip"}
CAVEATS = [
    "Percentiles are rank over today's number of managers. Managers who joined later "
    "make early gameweeks look slightly better than they were.",
    "actual_minus_did_nothing counts every change the manager made, the brief's and their "
    "own, so it is not the advice value. The advice value needs the recorded calls.",
    "A before-and-after gap is only called when each side has at least "
    f"{MIN_WEEKS} gameweeks and the gap is more than two standard errors.",
    "Transfers over several weeks count the player in and the player out whether or not "
    "they started, before hits, and even if one of them was later sold. A recent call has "
    "fewer weeks played than its window: see each total's complete count.",
]


class Missing(Exception):
    """The call can't be turned into a lineup."""


# --- scoring a lineup -------------------------------------------------------

def valid(ids, pos):
    counts = {k: sum(pos[p] == k for p in ids) for k in MIN_FORMATION}
    return counts["GK"] == 1 and all(counts[k] >= MIN_FORMATION[k] for k in MIN_FORMATION)


def score(lineup, chip, stats, pos):
    """Points for 15 picks (FPL picks format) under FPL's rules, before hits: automatic
    substitutions in bench order keeping a valid formation, the vice-captain if the
    captain didn't play, Bench Boost and Triple Captain."""
    order = sorted(lineup, key=lambda p: p["position"])

    def played(pid):
        return stats.get(pid, {}).get("minutes", 0) > 0

    playing = [p["element"] for p in order]
    if chip != "bboost":
        playing, bench = playing[:11], playing[11:]
        for i in range(11):
            starter = playing[i]
            if played(starter):
                continue
            for sub in bench:
                if not played(sub) or (pos[sub] == "GK") != (pos[starter] == "GK"):
                    continue
                trial = playing[:i] + [sub] + playing[i + 1:]
                if valid(trial, pos):
                    playing = trial
                    bench = [b for b in bench if b != sub]
                    break
    captain = next((p["element"] for p in order if p.get("is_captain")), None)
    vice = next((p["element"] for p in order if p.get("is_vice_captain")), None)
    armband = next((p for p in (captain, vice) if p is not None and played(p) and p in playing), None)
    times = 3 if chip == "3xc" else 2
    return sum(stats.get(p, {}).get("total_points", 0) * (times if p == armband else 1) for p in playing)


# --- the call as a lineup ---------------------------------------------------

def resolve(name, ids, by_id):
    """The one player among `ids` that `name` means."""
    key = snap.norm(name)
    for match in (lambda e: snap.norm(e["web_name"]) == key,
                  lambda e: key in snap.norm(e["web_name"])
                  or key in snap.norm(f"{e.get('first_name', '')} {e.get('second_name', '')}")):
        found = [i for i in ids if match(by_id[i])]
        if len(found) == 1:
            return found[0]
        if len(found) > 1:
            # Two of the same name: take the most-owned, the one a brief would mean.
            return max(found, key=lambda i: float(by_id[i].get("selected_by_percent") or 0))
    raise Missing(f"'{name}' doesn't match a player (for a transfer in: one in the same position)")


def armband(lineup, captain=None, vice=None):
    """A copy of the lineup with the captain and vice moved, when given."""
    out = [dict(p) for p in lineup]
    for p in out:
        if captain is not None:
            p["is_captain"] = p["element"] == captain
        if vice is not None:
            p["is_vice_captain"] = p["element"] == vice
    return out


def arrange(xi, bench, pos, captain, vice):
    """Picks from an XI and a bench in the given order (the bench goalkeeper first)."""
    rank = {"GK": 0, "DEF": 1, "MID": 2, "FWD": 3}
    xi = sorted(xi, key=lambda p: rank[pos[p]])  # stable: keeps the call's order within a line
    bench = sorted(bench, key=lambda p: pos[p] != "GK")
    return [{"element": p, "position": n, "is_captain": p == captain, "is_vice_captain": p == vice}
            for n, p in enumerate(xi + bench, 1)]


def follow(call, base, history, started, by_id, pos, stats):
    """The call applied to last week's squad. Returns the lineup, chip, hits, points after
    hits, and the points each decision added over doing nothing, in this order: transfers
    (with their hits), captain and vice, XI and bench order, chip. A Wildcard or Free Hit
    call replaces the squad at once, so it has one "squad" step. Raises Missing when the
    call can't be built."""
    chip = None if call.get("chip") in (None, "none") else call["chip"]
    steps = {}
    before = score(base, None, stats, pos)

    def step(name, lineup, hits):
        nonlocal before
        now = score(lineup, None, stats, pos) - HIT * hits
        steps[name] = now - before
        before = now

    captain_of = {p["element"]: p.get("is_captain") for p in base}
    if chip in ("wildcard", "freehit"):
        if len(call.get("xi") or []) + len(call.get("bench") or []) != 15:
            raise Missing(f"a {CHIP_NAMES[chip]} call needs the whole squad (XI and bench) recorded")
        everyone = list(by_id)
        xi = [resolve(n, everyone, by_id) for n in call["xi"]]
        bench = [resolve(n, everyone, by_id) for n in call["bench"]]
        if not valid(xi, pos):
            raise Missing("the recorded XI isn't a valid formation")
        squad = xi + bench
        captain = resolve(call["captain"], squad, by_id) if call.get("captain") else None
        vice = resolve(call["vice"], squad, by_id) if call.get("vice") else None
        hits = 0
        lineup = arrange(xi, bench, pos, captain, vice)
        step("squad", lineup, hits)
    else:
        squad = [p["element"] for p in base]
        lineup = [dict(p) for p in base]
        for out_name, in_name in call.get("transfers") or []:
            out = resolve(out_name, squad, by_id)
            # FPL swaps like for like, so the player bought is one in the same position.
            inn = resolve(in_name, [e for e in by_id if e not in squad and pos[e] == pos[out]], by_id)
            for p in lineup:
                if p["element"] == out:  # the new player takes the old one's place
                    p.update(element=inn, is_captain=False, is_vice_captain=False)
            squad = [inn if p == out else p for p in squad]
        moves = len(call.get("transfers") or [])
        hits = call["hits"] if call.get("hits") is not None else \
            max(0, moves - snap.estimate_free_transfers(history, started, call["gw"]))
        captain = resolve(call["captain"], squad, by_id) if call.get("captain") else None
        vice = resolve(call["vice"], squad, by_id) if call.get("vice") else None
        # A sold captain hands the armband to the call's captain at once: that's part of the move.
        if not any(captain_of.get(p["element"]) and p["element"] in squad for p in lineup) and captain:
            lineup = armband(lineup, captain=captain)
        step("transfers", lineup, hits)
        lineup = armband(lineup, captain, vice)
        step("captain", lineup, hits)
        if call.get("xi"):
            xi = [resolve(n, squad, by_id) for n in call["xi"]]
            bench = ([resolve(n, squad, by_id) for n in call["bench"]] if call.get("bench")
                     else [p["element"] for p in sorted(lineup, key=lambda p: p["position"])
                           if p["element"] not in xi])
            if sorted(xi + bench) != sorted(squad):
                raise Missing("the recorded XI and bench aren't the squad after the transfers")
            if not valid(xi, pos):
                raise Missing("the recorded XI isn't a valid formation")
            keep_c = next(p["element"] for p in lineup if p.get("is_captain"))
            keep_v = next((p["element"] for p in lineup if p.get("is_vice_captain")), None)
            lineup = arrange(xi, bench, pos, keep_c, keep_v)
            step("lineup", lineup, hits)
    if chip:
        now = score(lineup, chip, stats, pos) - HIT * hits
        steps["chip"] = now - before
        before = now
    return lineup, chip, hits, before, steps


def execution(call, followed, chip, actual, actual_chip, by_id):
    """Did the manager do what was called? One yes/no per decision the call recorded."""
    out = {}
    have = {p["element"] for p in actual}
    want = {p["element"] for p in followed}
    if call.get("transfers") is not None:
        out["transfers"] = have == want
        if have != want:
            out["transfers_differ"] = {
                "called_but_not_owned": sorted(by_id[p]["web_name"] for p in want - have),
                "owned_but_not_called": sorted(by_id[p]["web_name"] for p in have - want)}

    def who(lineup, key):
        return next((p["element"] for p in lineup if p.get(key)), None)

    if call.get("captain"):
        out["captain"] = who(actual, "is_captain") == who(followed, "is_captain")
    if call.get("vice"):
        out["vice"] = who(actual, "is_vice_captain") == who(followed, "is_vice_captain")
    if call.get("xi"):
        order = sorted(actual, key=lambda p: p["position"])
        called = sorted(followed, key=lambda p: p["position"])
        out["lineup"] = ({p["element"] for p in order[:11]} == {p["element"] for p in called[:11]}
                         and [p["element"] for p in order[11:]] == [p["element"] for p in called[11:]])
    if call.get("chip") is not None:
        out["chip"] = (actual_chip or None) == chip
    return out


# --- transfers over several weeks --------------------------------------------

def transfer_windows(call, squad, owned_after, finals, live_points, by_id, pos):
    """Each recorded transfer in `call`, scored over WINDOWS gameweeks from its own week:
    points for the player in and out, the net, and whether the manager made it (the player
    in owned at the deadline and the player out not). `squad` is the squad the call was
    made for, or None when there's none (the players are then looked up among everyone);
    `owned_after` the manager's squad at that deadline, or None."""
    out = []
    if call.get("chip") in ("wildcard", "freehit"):
        return out  # a whole new squad: no one-for-one transfers to follow
    for out_name, in_name in call.get("transfers") or []:
        move = {"out": out_name, "in": in_name}
        try:
            o = resolve(out_name, squad or list(by_id), by_id)
            i = resolve(in_name, [e for e in by_id if e not in (squad or [o]) and pos[e] == pos[o]], by_id)
        except Missing as e:
            move["missing"] = str(e)
            out.append(move)
            continue
        move["made"] = None if owned_after is None else (i in owned_after and o not in owned_after)
        for n in WINDOWS:
            weeks = [g for g in range(call["gw"], call["gw"] + n) if g in finals]
            in_pts = sum(live_points(g).get(i, 0) for g in weeks)
            out_pts = sum(live_points(g).get(o, 0) for g in weeks)
            move[f"next_{n}"] = {
                "gameweeks": f"GW{weeks[0]}-{weeks[-1]}" if weeks else None, "played": len(weeks),
                "in_points": in_pts, "out_points": out_pts, "net": in_pts - out_pts}
        out.append(move)
    return out


def transfer_totals(rows):
    """Season totals of the transfer windows, for calls made and calls skipped."""
    moves = [m for r in rows for m in r.get("transfer_windows") or [] if "missing" not in m]
    if not moves:
        return None
    out = {}
    for label, made in (("made", True), ("skipped", False), ("made_unknown", None)):
        group = [m for m in moves if m["made"] is made]
        if not group and made is None:
            continue
        entry = {"calls": len(group)}
        for n in WINDOWS:
            entry[f"net_{n}"] = sum(m[f"next_{n}"]["net"] for m in group)
            entry[f"complete_{n}"] = sum(m[f"next_{n}"]["played"] == n for m in group)
        out[label] = entry
    out["not_scored"] = sum(1 for r in rows for m in r.get("transfer_windows") or [] if "missing" in m)
    return out


# --- the season -------------------------------------------------------------

def top_averages(files, texts):
    """{gw: (average points, managers)} from fpl_elite.py outputs and GW=POINTS texts.
    An fpl_elite output counts only if its gameweek had finished when it ran."""
    out = {}
    for path in files:
        with open(os.path.expanduser(path), encoding="utf-8") as f:
            data = json.load(f)
        if data.get("gameweek_finished") and data.get("average_points") is not None:
            out[data["gameweek"]] = (data["average_points"], data.get("managers"))
    for text in texts:
        gw, _, points = text.partition("=")
        try:
            out[int(gw.strip().upper().lstrip("GW"))] = (float(points), None)
        except ValueError:
            raise SystemExit(f"--top-average takes GW=POINTS, like 14=61.5: {text!r}") from None
    return out


def percentile(rank, total):
    return round(100 * rank / total, 1) if rank and total else None


def season(src, team_id, calls, tops, now):
    boot = src.get("bootstrap-static/")
    by_id = {e["id"]: e for e in boot["elements"]}
    pos = {e["id"]: snap.POS[e["element_type"]] for e in boot["elements"]}
    events = {ev["id"]: ev for ev in boot["events"]}
    total = boot.get("total_players")
    history = src.get(f"entry/{team_id}/history/")
    current = sorted(history.get("current", []), key=lambda r: r["event"])
    if not current:
        raise SystemExit(f"Team {team_id} hasn't played a gameweek yet.")
    started = current[0]["event"]
    fh = snap.free_hit_weeks(history)
    by_gw = {}
    for c in calls:
        by_gw[c["gw"]] = c  # a later line for the same gameweek wins, as with --record
    picks = {}
    lives = {}

    def live_points(gw):
        if gw not in lives:
            lives[gw] = {e["id"]: e["stats"] for e in src.get(f"event/{gw}/live/")["elements"]}
        return {pid: s.get("total_points", 0) for pid, s in lives[gw].items()}

    def base_week(gw):
        base_gw = gw - 1
        while base_gw in fh:
            base_gw -= 1
        return base_gw

    def picks_for(gw):
        if gw not in picks:
            try:
                picks[gw] = src.get(f"entry/{team_id}/event/{gw}/picks/")
            except snap.NotFound:
                picks[gw] = None
        return picks[gw]

    rows = []
    for h in current:
        gw = h["event"]
        ev = events.get(gw, {})
        if datetime.fromisoformat(ev.get("deadline_time", "1970-01-01T00:00:00Z").replace("Z", "+00:00")) > now:
            continue
        final = bool(ev.get("finished")) and ev.get("data_checked", True) is not False
        cost = h.get("event_transfers_cost") or 0
        net = h["points"] - cost
        average = ev.get("average_entry_score")
        top = tops.get(gw)
        call = by_gw.get(gw)
        row = {
            "gw": gw,
            "status": "final" if final else "in progress",
            "version": call.get("version") if call else None,
            "outcome": {
                "points": h["points"], "hits_cost": cost, "net": net,
                "gw_rank": h.get("rank"), "gw_percentile": percentile(h.get("rank"), total),
                "fpl_gw_percentile": h.get("percentile_rank"),
                "overall_rank": h.get("overall_rank"),
                "overall_percentile": percentile(h.get("overall_rank"), total),
                "average": average, "vs_average": None if average is None else net - average,
                "top_average": top[0] if top else None,
                "top_managers": top[1] if top else None,
                "vs_top_average": round(net - top[0], 1) if top else None,
            },
            "actual": net, "did_nothing": None, "followed": None,
            "advice_value": None, "execution_gap": None, "actual_minus_did_nothing": None,
            "decisions": None, "execution": None, "missing": [],
        }
        rows.append(row)
        if not final:
            row["missing"].append("cause: the gameweek isn't finished")
            continue
        base_gw = base_week(gw)
        base = picks_for(base_gw) if base_gw >= started else None
        actual = picks_for(gw)
        live_points(gw)
        stats = lives[gw]
        if actual:
            replayed = score(actual["picks"], actual.get("active_chip"), stats, pos)
            if replayed != h["points"]:
                row["missing"].append(f"check: replaying the real picks gives {replayed}, FPL says "
                                      f"{h['points']}; the other totals may be off by as much")
        if base is None:
            row["missing"].append("did_nothing: no squad from the gameweek before")
        else:
            row["did_nothing"] = score(base["picks"], None, stats, pos)
            row["actual_minus_did_nothing"] = net - row["did_nothing"]
        if call is None:
            row["missing"].append(f"followed: no recorded call for GW{gw}")
            continue
        if base is None:
            row["missing"].append("followed: no squad to apply the call to")
            continue
        try:
            lineup, chip, hits, followed, steps = follow(call, base["picks"], history, started, by_id, pos, stats)
        except Missing as e:
            row["missing"].append(f"followed: {e}")
            continue
        row.update(followed=followed, advice_value=followed - row["did_nothing"],
                   execution_gap=net - followed, decisions=steps, called_hits=hits)
        if actual:
            row["execution"] = execution(call, lineup, chip, actual["picks"], actual.get("active_chip"), by_id)
    finals = {r["gw"] for r in rows if r["status"] == "final"}
    for row in rows:
        call = by_gw.get(row["gw"])
        if call and call.get("transfers"):
            base_gw = base_week(row["gw"])
            base = picks_for(base_gw) if base_gw >= started else None
            squad = [p["element"] for p in base["picks"]] if base else None
            after = picks_for(row["gw"])
            owned = {p["element"] for p in after["picks"]} if after else None
            row["transfer_windows"] = transfer_windows(call, squad, owned, finals, live_points, by_id, pos) or None
        row["missing"] = row["missing"] or None
    return rows


# --- the summary ------------------------------------------------------------

def side(rows):
    pct = [r["outcome"]["gw_percentile"] for r in rows if r["outcome"]["gw_percentile"] is not None]
    vs = [r["outcome"]["vs_average"] for r in rows if r["outcome"]["vs_average"] is not None]
    return {
        "gameweeks": f"GW{rows[0]['gw']}-{rows[-1]['gw']}" if rows else None, "n": len(rows),
        "mean_percentile": round(statistics.mean(pct), 1) if pct else None,
        "median_percentile": round(statistics.median(pct), 1) if pct else None,
        "mean_vs_average": round(statistics.mean(vs), 1) if vs else None,
        "sd_vs_average": round(statistics.stdev(vs), 1) if len(vs) > 1 else None,
    }


def compare(before, after):
    """The gap in points against the average, and whether it may be called."""
    if not before["n"] or not after["n"]:
        return None, "Nothing to compare yet."
    gap = round(after["mean_vs_average"] - before["mean_vs_average"], 1)
    if min(before["n"], after["n"]) < MIN_WEEKS or None in (before["sd_vs_average"], after["sd_vs_average"]):
        return gap, (f"Too few gameweeks to call ({before['n']} before, {after['n']} after; "
                     f"{MIN_WEEKS} each are needed).")
    se = math.sqrt(before["sd_vs_average"] ** 2 / before["n"] + after["sd_vs_average"] ** 2 / after["n"])
    ratio = abs(gap) / se if se else float("inf")
    if ratio < 2:
        return gap, f"Within noise: the gap is {ratio:.1f} standard errors."
    return gap, (f"{'Better' if gap > 0 else 'Worse'} since the brief by {abs(gap)} points a gameweek "
                 f"({ratio:.1f} standard errors).")


def summarise(rows, since):
    final = [r for r in rows if r["status"] == "final"]
    rolling = []
    for i in range(ROLLING - 1, len(final)):
        window = [r["outcome"]["gw_percentile"] for r in final[i - ROLLING + 1:i + 1]]
        if None not in window:
            rolling.append({"gw": final[i]["gw"], "percentile": round(statistics.mean(window), 1)})
    before = side([r for r in final if since is None or r["gw"] < since])
    after = side([r for r in final if since is not None and r["gw"] >= since])
    gap, verdict = compare(before, after) if since is not None else (None, "No brief start given.")
    nothing = [r for r in final if r["actual_minus_did_nothing"] is not None]
    scored = [r for r in final if r["advice_value"] is not None]
    by_type = {}
    for r in scored:
        for kind, value in r["decisions"].items():
            entry = by_type.setdefault(kind, {"points": 0, "n": 0, "followed": 0, "followed_of": 0})
            entry["points"] += value
            entry["n"] += 1
            done = (r["execution"] or {}).get("lineup" if kind == "squad" else kind)
            if done is not None:
                entry["followed_of"] += 1
                entry["followed"] += bool(done)
    versions = sorted({r["version"] for r in scored if r["version"]})

    def per_gw(items, key):
        return round(sum(r[key] for r in items) / len(items), 1) if items else None

    last = final[-1] if final else None
    out = {
        "gameweeks": len(final),
        "in_progress": [r["gw"] for r in rows if r["status"] != "final"] or None,
        "rolling_percentile": rolling,
        "brief_since": since,
        "before": before, "after": after,
        "gap_vs_average": gap, "verdict": verdict,
        "actual_minus_did_nothing": {
            "before": {"n": len([r for r in nothing if since is None or r["gw"] < since]),
                       "per_gw": per_gw([r for r in nothing if since is None or r["gw"] < since],
                                        "actual_minus_did_nothing")},
            "after": {"n": len([r for r in nothing if since is not None and r["gw"] >= since]),
                      "per_gw": per_gw([r for r in nothing if since is not None and r["gw"] >= since],
                                       "actual_minus_did_nothing")}},
        "advice_value": {"n": len(scored), "total": sum(r["advice_value"] for r in scored),
                         "per_gw": per_gw(scored, "advice_value")} if scored else None,
        "execution_gap": {"n": len(scored), "total": sum(r["execution_gap"] for r in scored),
                          "per_gw": per_gw(scored, "execution_gap")} if scored else None,
        "by_decision": by_type or None,
        "transfers_over_weeks": transfer_totals(rows),
        "versions": versions or None,
        "followed_missing": [r["gw"] for r in final if r["followed"] is None] or None,
        "caveats": CAVEATS,
    }
    out["strip"] = strip(last, rolling, out["advice_value"])
    return out


def strip(last, rolling, advice):
    """One line for the brief: this gameweek's percentile, the rolling percentile and the
    season's advice value. Before and after stays in the full report."""
    if last is None:
        return None
    parts = []
    if last["outcome"]["gw_percentile"] is not None:
        parts.append(f"GW{last['gw']} top {last['outcome']['gw_percentile']:.0f}%")
    if rolling:
        parts.append(f"last {ROLLING} GWs top {rolling[-1]['percentile']:.0f}%")
    parts.append(f"advice value {advice['total']:+d} pts over {advice['n']} GW{'s' if advice['n'] != 1 else ''}"
                 if advice else "advice value not measured yet")
    return " · ".join(parts)


def parse_args(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--team-id", type=int, required=True)
    ap.add_argument("--call", action="append", default=[], help="one recorded call line; repeat for each gameweek")
    ap.add_argument("--calls-file", help="one call line per gameweek; read with the --call lines")
    ap.add_argument("--brief-since", type=int, help="first gameweek with the brief (default: the first recorded call)")
    ap.add_argument("--elite", action="append", default=[], metavar="FILE",
                    help="an fpl_elite.py output for a finished gameweek; repeat")
    ap.add_argument("--top-average", action="append", default=[], metavar="GW=POINTS",
                    help="the top managers' average for a gameweek, recorded earlier; repeat")
    ap.add_argument("--summary", action="store_true", help="print the summary instead of the rows")
    ap.add_argument("--pause", type=float, default=1.0, help="seconds between live requests (default 1)")
    ap.add_argument("--cache-dir", help="where responses are saved (default: a folder per day in the system temp folder)")
    ap.add_argument("--data-dir", help="read saved JSON instead of the live API (tests)")
    ap.add_argument("--now", help="ISO time to treat as now (tests)")
    return ap.parse_args(argv)


def main(argv=None):
    args = parse_args(argv)
    calls = load_calls(args.call, args.calls_file)
    since = args.brief_since or (min(c["gw"] for c in calls) if calls else None)
    now = (datetime.fromisoformat(args.now.replace("Z", "+00:00")) if args.now
           else datetime.now(timezone.utc))
    cache = None if args.data_dir else (
        args.cache_dir or os.path.join(tempfile.gettempdir(), f"fpl-cache-{date.today()}"))
    src = snap.Source(args.data_dir, cache_dir=cache, pause=args.pause)
    try:
        rows = season(src, args.team_id, calls, top_averages(args.elite, args.top_average), now)
    except snap.FetchError as e:
        raise SystemExit(str(e)) from None
    if args.summary:
        json.dump(summarise(rows, since), sys.stdout, ensure_ascii=False, indent=1)
        print()
    else:
        for row in rows:
            print(json.dumps(row, ensure_ascii=False))


if __name__ == "__main__":
    main()
