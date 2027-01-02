#!/usr/bin/env python3
"""Score past brief calls against what actually happened.

Each brief records one line like
    "GW11 · Captain: Haaland · Transfer: Calvert-Lewin out, N.Jackson in"
This script reads those lines, looks up the real points, and reports for each gameweek:
- the captain call: his points, the manager's actual captain, and the best-scoring player
  in the manager's starting XI that week (the hindsight pick); from v1.6.1 lines, also the
  points of the default captain and of the alternative the brief showed;
- the transfer call: points for the player bought and the player sold over that gameweek
  and the next two that have been played, and whether the manager made the move.

    python3 scripts/fpl_scorecard.py --team-id 1234567 \\
        --call "GW11 · Captain: Haaland · Transfer: Calvert-Lewin out, N.Jackson in"

Standard library only. It reports facts; it doesn't grade the manager.
"""

import argparse
import json
import os
import re
import subprocess
import sys
from datetime import datetime, timezone

from fpl_snapshot import FetchError, Source, find_player

CALL = re.compile(r"GW\s*(?P<gw>\d+)")
CAPTAIN = re.compile(r"Captain:\s*(?P<name>[^·(]+?)\s*(?:·|\(|$)")
TRANSFER = re.compile(r"(?P<out>[^·,:;()]+?)\s+out,\s*(?P<inn>[^·,;()]+?)\s+in\b")
# Fields added in v1.5 (Default and Alternative in v1.6.1). Older lines lack them and still read.
FIELD = re.compile(r"(?:^|·)\s*(?P<key>Vice|Default|Alternative|XI|Bench|Chip|Hits|Version):\s*(?P<value>[^·]*)")
CHIPS = {"bench boost": "bboost", "triple captain": "3xc", "wildcard": "wildcard", "free hit": "freehit"}
HORIZON = 3  # the transfer gameweek and the next two


def parse_call(text):
    """'GW11 · Captain: X · Transfer: A out, B in (2nd: C out, D in)' -> dict, or None.

    A full call line also carries the vice-captain, the default captain (the snapshot's
    captain_default) and the captain alternative the brief showed, the XI and bench in
    order, the chip, the hits and the repo version:
    'GW16 · Captain: X · Vice: Y · Default: X · Alternative: Z · Transfer: A out, B in ·
     Hits: 0 · Chip: none · XI: GK, D1, ... · Bench: GK2, S1, S2, S3 · Version: v1.6.1'
    Fields the line doesn't have come back as None."""
    m = CALL.search(text or "")
    if not m:
        return None
    cap = CAPTAIN.search(text)
    moves = [(t.group("out").strip(), t.group("inn").strip()) for t in TRANSFER.finditer(text)]
    fields = {f.group("key").lower(): f.group("value").strip() for f in FIELD.finditer(text)}

    def names(key):
        value = fields.get(key)
        return [x.strip() for x in value.split(",") if x.strip()] if value else None

    chip = fields.get("chip")
    hits = fields.get("hits")
    return {"gw": int(m.group("gw")), "captain": cap.group("name").strip() if cap else None,
            "transfers": moves, "vice": fields.get("vice") or None,
            "default": fields.get("default") or None, "alternative": fields.get("alternative") or None,
            "xi": names("xi"),
            "bench": names("bench"),
            "chip": None if chip is None else CHIPS.get(chip.lower(), "none" if chip.lower() in ("none", "") else chip),
            "hits": int(hits) if hits and hits.isdigit() else None,
            "version": fields.get("version") or None, "text": text}


def repo_version():
    """The repo's version: `git describe` in a checkout, otherwise the latest release in
    CHANGELOG.md (with +dev if there are unreleased changes)."""
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    try:
        out = subprocess.run(["git", "-C", root, "describe", "--tags", "--always", "--dirty"],
                             capture_output=True, text=True, timeout=5)
        if out.returncode == 0 and out.stdout.strip():
            return out.stdout.strip()
    except (OSError, subprocess.SubprocessError):
        pass
    try:
        with open(os.path.join(root, "CHANGELOG.md"), encoding="utf-8") as f:
            heads = [x[3:].split()[0] for x in f if x.startswith("## ")]
    except OSError:
        return None
    releases = [h for h in heads if h.startswith("v")]
    if not releases:
        return None
    return releases[0] + ("+dev" if heads and heads[0] == "Unreleased" else "")


def with_version(line):
    """The call line with the repo version added, unless it already has one."""
    if parse_call(line) and parse_call(line)["version"] is None:
        version = repo_version()
        if version:
            return f"{line.strip()} · Version: {version}"
    return line.strip()


def load_calls(lines=(), path=None):
    """Call lines from repeated arguments and an optional file (missing file = none yet),
    parsed; lines that aren't calls are skipped."""
    texts = list(lines)
    if path:
        try:
            with open(os.path.expanduser(path), encoding="utf-8") as f:
                texts += [x.strip() for x in f if x.strip()]
        except FileNotFoundError:
            pass  # no calls recorded yet
    return [c for c in (parse_call(t) for t in texts) if c]


def record_call(path, line):
    """Add one call line to the call log, replacing an earlier line for the same gameweek
    (a re-run's call wins). Returns the log's lines."""
    new = parse_call(line)
    if not new:
        raise SystemExit(f"Not a call line (it must start with the gameweek, like 'GW12 · Captain: ...'): {line!r}")
    try:
        with open(path, encoding="utf-8") as f:
            lines = [x.rstrip("\n") for x in f if x.strip()]
    except FileNotFoundError:
        lines = []
    lines = [x for x in lines if (parse_call(x) or {}).get("gw") != new["gw"]] + [line.strip()]
    lines.sort(key=lambda x: parse_call(x)["gw"] if parse_call(x) else 0)
    folder = os.path.dirname(path)
    if folder:
        os.makedirs(folder, exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")
    return lines


def points_by_round(src, pid):
    out = {}
    for r in src.get(f"element-summary/{pid}/").get("history", []):
        out[r["round"]] = out.get(r["round"], 0) + r.get("total_points", 0)
    return out


def score(src, team_id, calls, now=None):
    boot = src.get("bootstrap-static/")
    elements = boot["elements"]
    by_id = {e["id"]: e for e in elements}
    now = now or datetime.now(timezone.utc)
    # A gameweek counts once its deadline has passed; "finished" says whether every match is done.
    started = {ev["id"]: bool(ev.get("finished")) for ev in boot["events"]
               if datetime.fromisoformat(ev["deadline_time"].replace("Z", "+00:00")) < now}
    last_played = max(started) if started else 0
    try:
        transfers = src.get(f"entry/{team_id}/transfers/")
    except FetchError:
        transfers = None
    pts_cache = {}

    def pts(pid):
        if pid not in pts_cache:
            pts_cache[pid] = points_by_round(src, pid)
        return pts_cache[pid]

    def player(name):
        """Find a player; when a short name is shared (two Palmers), take the most-owned one
        and say so, because a brief names the player the manager would recognise."""
        try:
            return find_player(elements, name)
        except SystemExit as e:
            if "ambiguous" not in str(e):
                return {"error": str(e)}
            from fpl_snapshot import norm
            same = [x for x in elements if norm(x["web_name"]) == norm(name)] or \
                   [x for x in elements if norm(name) in norm(x["web_name"])]
            if not same:
                return {"error": str(e)}
            pick = max(same, key=lambda x: float(x.get("selected_by_percent") or 0))
            return dict(pick, matched_note=f"'{name}' matches {len(same)} players; scored the most-owned one ({by_id[pick['id']]['web_name']}, id {pick['id']}).")

    rows = []
    for c in sorted(calls, key=lambda c: c["gw"]):
        gw = c["gw"]
        row = {"gw": gw, "call": c["text"], "played": gw in started,
               "in_progress": gw in started and not started[gw]}
        if not row["played"]:
            rows.append(row)
            continue
        try:
            picks = src.get(f"entry/{team_id}/event/{gw}/picks/")["picks"]
        except FetchError:
            picks = []
        xi = [p for p in picks if p.get("position", 99) <= 11]
        actual_cap = next((p["element"] for p in picks if p.get("is_captain")), None)

        if c.get("captain"):
            p = player(c["captain"])
            cap = {"recommended": c["captain"]}
            if "error" in p:
                cap["error"] = p["error"]
            else:
                cap["recommended_points"] = pts(p["id"]).get(gw, 0)
                cap["followed"] = actual_cap == p["id"] if actual_cap else None
            if actual_cap:
                cap["actual"] = by_id[actual_cap]["web_name"]
                cap["actual_points"] = pts(actual_cap).get(gw, 0)
            # The default and the shown alternative, for the method log's reversal test.
            for key in ("default", "alternative"):
                if c.get(key):
                    q = player(c[key])
                    cap[key] = c[key]
                    if "error" in q:
                        cap[f"{key}_error"] = q["error"]
                    else:
                        cap[f"{key}_points"] = pts(q["id"]).get(gw, 0)
            if xi:
                best = max(xi, key=lambda q: pts(q["element"]).get(gw, 0))
                cap["best_in_xi"] = by_id[best["element"]]["web_name"]
                cap["best_in_xi_points"] = pts(best["element"]).get(gw, 0)
                if "recommended_points" in cap:
                    # What the captaincy cost against the hindsight pick (captain points count double).
                    cap["missed_vs_best"] = cap["best_in_xi_points"] - cap["recommended_points"]
            row["captain"] = cap

        moves = []
        # A Free Hit's changes revert after its own gameweek (v1.7.1), so they're scored for
        # that week only and kept out of the transfer totals; a Wildcard's stay, like transfers.
        free_hit = c.get("chip") == "freehit"
        window = [g for g in range(gw, gw + (1 if free_hit else HORIZON)) if g <= last_played]
        for out_name, in_name in c.get("transfers") or []:
            o, i = player(out_name), player(in_name)
            m = {"out": out_name, "in": in_name, "gameweeks": f"GW{window[0]}-{window[-1]}" if window else None}
            if free_hit:
                m["free_hit"] = True
            if "error" in o or "error" in i:
                m["error"] = o.get("error") or i.get("error")
            else:
                m["out_points"] = sum(pts(o["id"]).get(g, 0) for g in window)
                m["in_points"] = sum(pts(i["id"]).get(g, 0) for g in window)
                m["net"] = m["in_points"] - m["out_points"]
                notes = [x["matched_note"] for x in (o, i) if x.get("matched_note")]
                if notes:
                    m["note"] = " ".join(notes)
                if transfers is not None:
                    m["made"] = any(t["element_in"] == i["id"] and t["element_out"] == o["id"]
                                    and gw - 1 <= t["event"] <= gw for t in transfers)
            moves.append(m)
        if moves:
            row["transfers"] = moves
        rows.append(row)

    done = [r for r in rows if r.get("played")]
    caps = [r["captain"] for r in done if "missed_vs_best" in (r.get("captain") or {})]
    nets = [m["net"] for r in done for m in r.get("transfers", []) if "net" in m and not m.get("free_hit")]
    fh_nets = [m["net"] for r in done for m in r.get("transfers", []) if "net" in m and m.get("free_hit")]
    return {
        "calls": rows,
        "summary": {
            "gameweeks_scored": len(done),
            "in_progress": [r["gw"] for r in done if r.get("in_progress")],
            "captain_points": sum(c["recommended_points"] for c in caps),
            "captain_best_possible": sum(c["best_in_xi_points"] for c in caps),
            "captain_hits": sum(1 for c in caps if c["missed_vs_best"] == 0),
            "transfer_net_points": sum(nets),
            "transfers_scored": len(nets),
            "transfers_that_won": sum(1 for n in nets if n > 0),
            "free_hit_net_points": sum(fh_nets),
            "captain_vs_default": captain_vs_default(done),
        },
        "note": ("Captain points are single (the armband doubles them). The best player in the XI "
                 "is hindsight, so missing him isn't always a mistake. Transfer points cover the "
                 f"move's gameweek and the next {HORIZON - 1} that have been played; a Free Hit's swaps cover "
                 "their one gameweek only and are totalled apart (free_hit_net_points). captain_vs_default "
                 "counts finished gameweeks whose line records the default and the alternative; "
                 "alternative_ahead_by_two_se stays null until there are 10."),
    }


def captain_vs_default(rows):
    """Totals for the method log's reversal test, over finished gameweeks whose line records
    the captain, the default and the alternative (v1.6.1 on): points for each, and the
    alternative minus the default per gameweek with its mean and standard error."""
    weeks = [(r["gw"], r["captain"]) for r in rows if not r.get("in_progress")
             and all(f"{k}_points" in (r.get("captain") or {}) for k in ("recommended", "default", "alternative"))]
    diffs = [c["alternative_points"] - c["default_points"] for _, c in weeks]
    n = len(diffs)
    mean = sum(diffs) / n if n else None
    se = (sum((d - mean) ** 2 for d in diffs) / (n - 1) / n) ** 0.5 if n > 1 else None
    return {
        "gameweeks": [gw for gw, _ in weeks],
        "captain_points": sum(c["recommended_points"] for _, c in weeks),
        "default_points": sum(c["default_points"] for _, c in weeks),
        "alternative_points": sum(c["alternative_points"] for _, c in weeks),
        "alternative_minus_default_mean": None if mean is None else round(mean, 2),
        "standard_error": None if se is None else round(se, 2),
        "alternative_ahead_by_two_se": None if se is None or n < 10 else mean > 2 * se,
    }


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--team-id", type=int, required=True)
    ap.add_argument("--call", action="append", default=[], help="one recorded call line; repeat for each gameweek")
    ap.add_argument("--calls-file", help="call log: one call line per gameweek; read with the --call lines")
    ap.add_argument("--record", metavar="LINE", help="add this call line, with the repo version, to --calls-file "
                    "(replacing that gameweek's line) and stop; without --calls-file, print the line to store")
    ap.add_argument("--data-dir", help="read saved API JSON instead of the live API (tests)")
    ap.add_argument("--now", help="ISO time to treat as now (tests)")
    args = ap.parse_args(argv)
    if args.record:
        line = with_version(args.record)
        if not args.calls_file:
            if not parse_call(line):
                raise SystemExit(f"Not a call line (it must start with the gameweek, like 'GW12 · Captain: ...'): {line!r}")
            print(line)  # the caller stores it wherever it keeps calls
            return 0
        args.calls_file = os.path.expanduser(args.calls_file)
        lines = record_call(args.calls_file, line)
        print(f"recorded; {args.calls_file} has {len(lines)} call(s)")
        return 0
    calls = load_calls(args.call, args.calls_file)
    if not calls:
        raise SystemExit("No calls to score yet. Record each brief's call with --record, or pass --call lines like 'GW11 · Captain: X · Transfer: A out, B in'.")
    # When a gameweek has two recorded calls (a re-run), keep both: the page should show it.
    now = datetime.fromisoformat(args.now.replace("Z", "+00:00")) if args.now else None
    try:
        out = score(Source(args.data_dir), args.team_id, calls, now)
    except FetchError as e:
        raise SystemExit(str(e)) from None
    json.dump(out, sys.stdout, indent=1, ensure_ascii=False)
    print()


if __name__ == "__main__":
    sys.exit(main())
