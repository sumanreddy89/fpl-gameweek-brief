#!/usr/bin/env python3
"""What the top of the overall league did at the last deadline.

Samples the top N managers (default 200) of FPL's overall league and reports, for the
last gameweek whose deadline has passed: who they own, start and captain, effective
ownership, chips played and hits taken. With --team-id it also compares a manager's
squad: players most of them own that he doesn't, his rare picks, and their captain
against his.

One request per 50 managers for the standings and one per manager for the picks,
paced and cached on disk for the day. Picks are public only after a deadline, so this
is always the last deadline, never the next one. Standard library only.

    python3 fpl_elite.py
    python3 fpl_elite.py --top 100 --team-id 1234567
"""

import argparse
import json
import math
import os
import sys
import tempfile
from datetime import date, datetime, timezone

import fpl_snapshot as snap
from fpl_leagues import name_of, position_of

OVERALL = 314  # FPL's overall league
PAGE = 50  # managers per standings page
CHIPS = {**snap.CHIP_NAMES, "manager": "Assistant Manager"}
TEMPLATE_SHARE = 50  # % of the sample: "most of them own him"
RARE_SHARE = 10  # %: one of the manager's picks few of them have
LISTED = 20


def last_locked(boot, now):
    """The last gameweek whose deadline has passed, or None before the first."""
    done = [ev["id"] for ev in boot["events"]
            if datetime.fromisoformat(ev["deadline_time"].replace("Z", "+00:00")) <= now]
    return max(done) if done else None


def sample(src, top, gaps):
    """Entry ids of the top `top` managers, best first."""
    entries = []
    for page in range(1, math.ceil(top / PAGE) + 1):
        data = src.get(f"leagues-classic/{OVERALL}/standings/?page_standings={page}")
        entries += [r["entry"] for r in data["standings"]["results"]]
        if not data["standings"].get("has_next"):
            break
    if len(entries) < top:
        gaps.append(f"The overall league listed only {len(entries)} managers.")
    return entries[:top]


def pct(n, total):
    return round(100 * n / total, 1) if total else None


def summarise(picks, by_id):
    """Ownership, starts, captaincy, effective ownership, chips and hits across the sample."""
    n = len(picks)
    owned, started, captain, vice, eo, kept = {}, {}, {}, {}, {}, {}
    persistent = 0
    chips, hits, transfers, banks, points = {}, 0, 0, [], []
    for data in picks:
        for p in data["picks"]:
            pid = p["element"]
            owned[pid] = owned.get(pid, 0) + 1
            started[pid] = started.get(pid, 0) + (p["multiplier"] > 0)
            captain[pid] = captain.get(pid, 0) + bool(p["is_captain"])
            vice[pid] = vice.get(pid, 0) + bool(p["is_vice_captain"])
            eo[pid] = eo.get(pid, 0) + p["multiplier"]
        chip = data.get("active_chip")
        if chip != "freehit":  # a Free Hit squad reverts next week, so it isn't their squad
            persistent += 1
            for p in data["picks"]:
                kept[p["element"]] = kept.get(p["element"], 0) + 1
        if chip:
            chips[chip] = chips.get(chip, 0) + 1
        history = data.get("entry_history") or {}
        hits += (history.get("event_transfers_cost") or 0) > 0
        transfers += history.get("event_transfers") or 0
        if history.get("bank") is not None:
            banks.append(history["bank"] / 10)
        if history.get("points") is not None:
            points.append(history["points"] - (history.get("event_transfers_cost") or 0))

    def row(pid):
        e = by_id.get(pid, {})
        return {"player": name_of(pid, by_id), "pos": position_of(pid, by_id), "id": pid,
                "club_id": e.get("team"), "owned_pct": pct(owned[pid], n), "started_pct": pct(started[pid], n),
                "captain_pct": pct(captain[pid], n),
                # effective ownership: starts plus extra captain multipliers, per 100 managers
                "effective_ownership_pct": pct(eo[pid], n)}

    by_owned = sorted(owned, key=lambda p: (-owned[p], -eo[p]))
    banks.sort()
    return {
        "ownership": [row(p) for p in by_owned[:LISTED]],
        "captains": [{"player": name_of(p, by_id), "captain_pct": pct(captain[p], n)}
                     for p in sorted(captain, key=lambda p: -captain[p]) if captain[p]],
        "vice_captains": [{"player": name_of(p, by_id), "vice_pct": pct(vice[p], n)}
                          for p in sorted(vice, key=lambda p: -vice[p])[:5] if vice[p]],
        "chips": {CHIPS.get(c, c): {"managers": k, "pct": pct(k, n)} for c, k in
                  sorted(chips.items(), key=lambda kv: -kv[1])} or None,
        "took_a_hit_pct": pct(hits, n),
        "average_transfers": round(transfers / n, 2) if n else None,
        "median_bank": banks[len(banks) // 2] if banks else None,
        # Final only once the gameweek has finished (gameweek_finished).
        "average_points": round(sum(points) / len(points), 1) if points else None,
        "_owned": owned, "_eo": eo, "_kept": kept, "_persistent": persistent,
    }


def compare(mine, summary, by_id, n):
    """The manager's squad against the sample: template players he lacks, his rare picks,
    and their captain against his."""
    # Squads they keep: Free Hit squads are left out, as they revert next week.
    owned, n = summary["_kept"], summary["_persistent"]
    ids = [p["element"] for p in mine["picks"]]
    lacking = [p for p in sorted(owned, key=lambda p: -owned[p])
               if pct(owned[p], n) >= TEMPLATE_SHARE and p not in ids]
    rare = [p for p in ids if pct(owned.get(p, 0), n) < RARE_SHARE]
    my_captain = next((p["element"] for p in mine["picks"] if p["is_captain"]), None)
    return {
        "compared_with": f"{n} squads they keep (Free Hit squads left out)",
        "they_own_you_dont": [{"player": name_of(p, by_id), "pos": position_of(p, by_id),
                               "owned_pct": pct(owned[p], n)} for p in lacking],
        "your_rare_picks": [{"player": name_of(p, by_id), "owned_pct": pct(owned.get(p, 0), n)} for p in rare],
        "your_captain": None if my_captain is None else {
            "player": name_of(my_captain, by_id),
            "their_captain_pct": next((c["captain_pct"] for c in summary["captains"]
                                       if c["player"] == name_of(my_captain, by_id)), 0.0)},
    }


def highlights(summary, you, n):
    """The two or three facts worth a line in a brief."""
    out = []
    if summary["captains"]:
        top = summary["captains"][0]
        out.append(f"{top['captain_pct']:.0f}% of the top {n} captained {top['player']}.")
    for chip, row in (summary["chips"] or {}).items():
        if row["pct"] >= 20:
            out.append(f"{row['pct']:.0f}% of them played {chip}.")
    if you:
        lacking = you["they_own_you_dont"][:3]
        if lacking:
            out.append("Most of them own " + ", ".join(f"{p['player']} ({p['owned_pct']:.0f}%)" for p in lacking)
                       + ", and you don't.")
    return out


def parse_args(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--top", type=int, default=200, help="Managers to sample from the top (default 200).")
    ap.add_argument("--team-id", type=int, help="Compare this manager's squad with the sample.")
    ap.add_argument("--gameweek", type=int, help="A past gameweek instead of the last locked one.")
    ap.add_argument("--pause", type=float, default=1.0, help="Seconds between live requests (default 1).")
    ap.add_argument("--cache-dir", help="Where responses are saved (default: a folder per day in the "
                    "system temp folder).")
    ap.add_argument("--data-dir", help="Read saved JSON instead of the live API.")
    ap.add_argument("--now", help="Override the current time (ISO 8601), for testing.")
    return ap.parse_args(argv)


def build(args, src):
    if args.top < 1:
        raise SystemExit("--top must be at least 1.")
    boot = src.get("bootstrap-static/")
    by_id = {e["id"]: e for e in boot["elements"]}
    now = (datetime.fromisoformat(args.now.replace("Z", "+00:00")) if args.now
           else datetime.now(timezone.utc))
    gw = args.gameweek or last_locked(boot, now)
    if gw is None:
        raise SystemExit("No deadline has passed yet, so no squads are public.")
    gaps = []
    entries = sample(src, args.top, gaps)
    picks, missing = [], 0
    for entry in entries:
        try:
            picks.append(src.get(f"entry/{entry}/event/{gw}/picks/"))
        except snap.NotFound:
            missing += 1
    if missing:
        gaps.append(f"{missing} of the sampled managers had no picks for GW{gw}.")
    if not picks:
        raise SystemExit(f"No picks could be read for GW{gw}.")
    n = len(picks)
    summary = summarise(picks, by_id)
    you = None
    if args.team_id:
        try:
            you = compare(src.get(f"entry/{args.team_id}/event/{gw}/picks/"), summary, by_id, n)
        except snap.NotFound:
            gaps.append(f"Team {args.team_id} has no public picks for GW{gw}.")
    for key in ("_owned", "_eo", "_kept", "_persistent"):
        summary.pop(key)
    event = next((ev for ev in boot["events"] if ev["id"] == gw), {})
    return {
        "gameweek": gw,
        "gameweek_finished": bool(event.get("finished")),
        "sample": f"top {n} of the overall league (league {OVERALL}), standings as of now",
        "managers": n,
        "highlights": highlights(summary, you, n),
        **summary,
        "you": you,
        "data_gaps": gaps or None,
        "note": ("Ownership is information, not a recommendation: 'most of them own him' is never by "
                 "itself a reason for a transfer; the rule checks and the solver decide. Squads are as locked at the GW deadline; FPL publishes picks only after it. The sample "
                 "is today's top managers, so it shows what managers who are doing well did, not what "
                 "caused it. effective_ownership_pct counts a captain twice (three times with Triple "
                 "Captain): above 100 means they gain on anyone without him. average_points is "
                 "after hits, and final only when gameweek_finished is true."),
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
