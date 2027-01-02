#!/usr/bin/env python3
"""Compact snapshot of an FPL team for a pre-deadline brief.

Pulls the public Fantasy Premier League endpoints and prints one small JSON
document with everything a gameweek brief needs: the next deadline, the squad
with form/price/injury news, recent minutes, set-piece roles, estimated selling
prices and upcoming fixtures, bank, an estimate of free transfers, chips,
blank/double gameweeks, and affordable transfer candidates per position.

The full bootstrap file is several MB, which is too big for most agent web
readers; this script exists so the agent only reads the part that matters.

Standard library only. Examples:
    python3 fpl_snapshot.py --team-id 1234567
    python3 fpl_snapshot.py --team-id 1234567 --squad "Raya,Saka,Haaland,..."
    python3 fpl_snapshot.py --team-id 1234567 --data-dir ./saved_json   # offline

Public data shows a squad as it was locked at the LAST deadline. Transfers made
since then are private until the next deadline; pass --squad to override.
"""

import argparse
import difflib
import json
import os
import re
import sys
import time
import unicodedata
import urllib.error
import urllib.request
from datetime import datetime, timezone

import fpl_chips

BASE = "https://fantasy.premierleague.com/api/"
POS = {1: "GK", 2: "DEF", 3: "MID", 4: "FWD"}
CHIP_NAMES = {"wildcard": "Wildcard", "freehit": "Free Hit",
              "bboost": "Bench Boost", "3xc": "Triple Captain"}
DEFAULT_MAX_FREE_TRANSFERS = 5
DEFAULT_CLUB_LIMIT = 3
HIT_COST = 4
RETRY_STATUS = {429, 500, 502, 503, 504}
ATTEMPTS = 3
# How a later fixture's FPL difficulty scales a player's expected points.
FDR_WEIGHT = {1: 1.25, 2: 1.1, 3: 1.0, 4: 0.85, 5: 0.7}


class FetchError(Exception):
    """An endpoint could not be read."""


class NotFound(FetchError):
    """The endpoint does not exist (404, or no saved file for it)."""


def saved_name(path):
    """The file name an endpoint is saved under: entry/1/history/ -> entry_1_history.json."""
    return re.sub(r"[/?=&]+", "_", path.strip("/")).strip("_") + ".json"


class Source:
    """Fetches an endpoint from the live API, or from saved JSON files.

    With cache_dir, each live response is also written there under the same name a
    data_dir uses, and read back instead of fetched again, so a re-run or a later script
    doesn't ask FPL twice. pause is the wait in seconds before each live request."""

    def __init__(self, data_dir=None, cache_dir=None, pause=0.0):
        self.data_dir = data_dir
        self.cache_dir = cache_dir
        self.pause = pause
        self.fetched = 0
        self.cache = {}

    def get(self, path):
        if path not in self.cache:
            if self.data_dir:
                self.cache[path] = self._read_file(self.data_dir, path)
            elif self.cache_dir and os.path.exists(os.path.join(self.cache_dir, saved_name(path))):
                self.cache[path] = self._read_file(self.cache_dir, path)
            else:
                if self.pause and self.fetched:
                    time.sleep(self.pause)
                self.fetched += 1
                self.cache[path] = self._fetch(path)
                if self.cache_dir:
                    os.makedirs(self.cache_dir, exist_ok=True)
                    with open(os.path.join(self.cache_dir, saved_name(path)), "w", encoding="utf-8") as f:
                        json.dump(self.cache[path], f)
        return self.cache[path]

    @staticmethod
    def _read_file(folder, path):
        try:
            with open(os.path.join(folder, saved_name(path)), encoding="utf-8") as f:
                return json.load(f)
        except FileNotFoundError:
            raise NotFound(f"No saved file for {path}.") from None

    def _fetch(self, path):
        req = urllib.request.Request(
            BASE + path, headers={"User-Agent": "fpl-gameweek-brief/1.1"})
        problem = "unknown error"
        for attempt in range(ATTEMPTS):
            if attempt:
                time.sleep(2 ** (attempt - 1))
            try:
                with urllib.request.urlopen(req, timeout=30) as r:
                    return json.load(r)
            except urllib.error.HTTPError as e:
                if e.code == 404:
                    raise NotFound(f"{path} was not found (HTTP 404).") from None
                problem = f"HTTP {e.code}"
                if e.code not in RETRY_STATUS:
                    break
            except (urllib.error.URLError, OSError) as e:
                problem = str(getattr(e, "reason", e))
            except ValueError:
                # FPL serves a non-JSON holding page while the game updates.
                problem = "the response was not JSON (the game may be updating)"
        raise FetchError(f"Could not read {path} from the FPL API: {problem}.")


FOLD = str.maketrans({"ø": "o", "Ø": "o", "ß": "ss", "æ": "ae", "Æ": "ae", "ł": "l",
                      "Ł": "l", "đ": "d", "Đ": "d", "ı": "i", "œ": "oe", "Œ": "oe"})
SHAPE = {"GK": 2, "DEF": 5, "MID": 5, "FWD": 3}


def norm(s):
    s = unicodedata.normalize("NFKD", s.translate(FOLD))
    return "".join(c for c in s if not unicodedata.combining(c)).lower().replace(".", "").strip()


def find_player(elements, name):
    """Match a player by web_name, then by full name; raise if ambiguous."""
    n = norm(name)
    exact = [e for e in elements if norm(e["web_name"]) == n]
    if len(exact) == 1:
        return exact[0]
    pool = exact or [e for e in elements
                     if n in norm(e["web_name"])
                     or n in norm(f'{e["first_name"]} {e["second_name"]}')]
    if len(pool) == 1:
        return pool[0]
    if not pool:
        raise SystemExit(f"No player matches '{name}'.")
    opts = ", ".join(f'{e["web_name"]} (id {e["id"]})' for e in pool[:6])
    raise SystemExit(f"'{name}' is ambiguous: {opts}. Use a fuller name or an id.")


def number(e, key):
    """A numeric API field as a float, or None if it's absent or blank."""
    value = e.get(key)
    return None if value in (None, "") else float(value)


def team_fixtures(team_id, gw, fixtures):
    """(opponent, is_home, difficulty) for each of a team's games in a gameweek."""
    out = []
    for f in fixtures:
        if f.get("event") != gw:
            continue
        if f["team_h"] == team_id:
            out.append((f["team_a"], True, f["team_h_difficulty"]))
        elif f["team_a"] == team_id:
            out.append((f["team_h"], False, f["team_a_difficulty"]))
    return out


def fixtures_for(team_id, gws, fixtures, teams):
    out = []
    for gw in gws:
        games = team_fixtures(team_id, gw, fixtures)
        if not games:
            out.append(f"GW{gw}: BLANK")
            continue
        parts = [f'{teams[opp]} ({"H" if home else "A"}) {fdr}' for opp, home, fdr in games]
        out.append(f"GW{gw}: " + " + ".join(parts))
    return out


def projected_points(e, gws, fixtures, last_gw, since=None, est=None):
    """A rough points total across the horizon, for ranking only.

    The next gameweek uses FPL's own ep_next. Later gameweeks use the average of
    form and points per game, scaled by share of minutes and fixture difficulty.
    Blanks score nothing and double gameweeks count both games. For a player back
    from injury (`since`, from since_return, when it's used), form and the minutes
    share come from the games since his return instead of the whole season.

    Goalkeepers and defenders (v1.7.1), when `est` (fpl_chips.Estimates) is given: every
    gameweek of the horizon is his chip-week estimate, rated mainly by clean-sheet chance
    against each opponent, not points per game, so hard fixtures count against him.
    """
    if est is not None and e["element_type"] in (1, 2):
        return round(sum(est.week(e["id"], gw) for gw in gws), 1)
    total = number(e, "ep_next") or 0.0
    form = since["form"] if since and since.get("used") else (number(e, "form") or 0.0)
    base = (form + (number(e, "points_per_game") or 0.0)) / 2
    if since and since.get("used"):
        minutes_share = since["minutes_share"]
    else:
        minutes_share = min(1.0, e["minutes"] / (90 * max(1, last_gw)))
    for gw in gws[1:]:
        for _, _, fdr in team_fixtures(e["team"], gw, fixtures):
            total += base * minutes_share * FDR_WEIGHT.get(fdr, 1.0)
    return round(total, 1)


# Returns from injury (v1.6.2). The snapshot reads event/<gw>/live/ for this many finished
# gameweeks: one request each, with every player's minutes and points that week.
RETURN_LOOKBACK = 8
MISSED_FOR_RETURN = 3  # gameweeks in a row on 0 minutes (with a game) before a return
SINCE_RETURN_MIN = 2  # gameweeks since the return before its figures replace the season's
FLAG_KEEP = 75  # candidates flagged at this chance of playing or higher stay in


def gameweek_minutes(src, last_gw, lookback=RETURN_LOOKBACK):
    """({player id: {gw: (minutes, points)}}, gameweeks read) for the last `lookback`
    finished gameweeks. A player missing from a week's data has no entry for it."""
    out, read = {}, []
    for gw in range(max(1, last_gw - lookback + 1), last_gw + 1):
        try:
            live = src.get(f"event/{gw}/live/")
        except FetchError:
            continue
        read.append(gw)
        for el in live.get("elements") or []:
            st = el.get("stats") or {}
            out.setdefault(el["id"], {})[gw] = (st.get("minutes") or 0, st.get("total_points") or 0)
    return out, read


def since_return(e, weeks, read, fixtures):
    """Minutes share and form since a return from 3+ gameweeks on 0 minutes, or None.

    Only gameweeks his club played count. The latest return is used. `used` is true
    once SINCE_RETURN_MIN gameweeks have passed since it; before that the season's
    figures stand (fewer games say too little)."""
    rows = []
    for gw in read:
        games = len(team_fixtures(e["team"], gw, fixtures))
        if games and gw in weeks:
            rows.append((gw, games) + weeks[gw])
    ret, missed, run = None, 0, 0
    for i, (_gw, _, minutes, _) in enumerate(rows):
        if minutes > 0:
            if run >= MISSED_FOR_RETURN:
                ret, missed = i, run
            run = 0
        else:
            run += 1
    if ret is None:
        return None
    since = rows[ret:]
    games = sum(r[1] for r in since)
    return {"label": "since return", "returned_gw": since[0][0], "missed_gameweeks": missed,
            "gameweeks": len(since), "minutes_share": round(min(1.0, sum(r[2] for r in since) / (90 * games)), 2),
            "form": round(sum(r[3] for r in since) / len(since), 1), "used": len(since) >= SINCE_RETURN_MIN}


def flag(e):
    """'75%: Knee injury - 75% chance of playing' for a flagged player, else None."""
    chance = e.get("chance_of_playing_next_round")
    if e["status"] == "a" and chance in (None, 100):
        return None
    head = f"{chance}%" if chance is not None else {"d": "doubtful", "i": "injured", "s": "suspended",
                                                     "u": "unavailable", "n": "not available"}.get(e["status"], e["status"])
    return f"{head}: {e['news']}" if e.get("news") else head


def candidate_available(e):
    """Fit enough to consider buying: available, or flagged at FLAG_KEEP% or higher."""
    chance = e.get("chance_of_playing_next_round")
    if e["status"] == "a":
        return chance is None or chance >= FLAG_KEEP
    return e["status"] == "d" and chance is not None and chance >= FLAG_KEEP


def set_pieces(e):
    """Set-piece duties as {role: order in the club's pecking order}, or None."""
    roles = {"penalties": e.get("penalties_order"),
             "corners": e.get("corners_and_indirect_freekicks_order"),
             "free_kicks": e.get("direct_freekicks_order")}
    return {k: v for k, v in roles.items() if v} or None


def price_outlook(e):
    """FPL's own predictor: progress towards the next price change, or None.

    Percentages are positive towards a rise and negative towards a fall. FPL
    expects a change at the next 00:00 UK update when the size reaches 100.
    """
    progress = number(e, "price_change_percent")
    projections = e.get("price_change_projections") or []
    projected = number(projections[0], "projected_percent") if projections else None
    if progress is None and projected is None:
        return None
    return {"progress_pct": progress, "projected_next_update_pct": projected,
            "locked_until": e.get("price_change_locked_until")}


def player_row(e, teams, fixtures, gws, last_gw, since=None, est=None):
    row = {
        "id": e["id"],
        "name": e["web_name"],
        "club": teams[e["team"]],
        "pos": POS[e["element_type"]],
        "price": e["now_cost"] / 10,
        "price_change_this_gw": e["cost_change_event"] / 10,
        "status": e["status"],  # a=available d=doubtful i=injured s=suspended u=unavailable
        "chance_next": e["chance_of_playing_next_round"],
        "news": e["news"] or None,
        "news_added": e.get("news_added") if e["news"] else None,
        "flag": flag(e),
        "form": float(e["form"]),
        "points_per_game": number(e, "points_per_game"),
        "ep_next": float(e["ep_next"] or 0),
        "projected_horizon": projected_points(e, gws, fixtures, last_gw, since, est),
        "total_points": e["total_points"],
        "minutes": e["minutes"],
        "starts": e.get("starts"),
        "xgi_per_90": number(e, "expected_goal_involvements_per_90"),
        "defensive_contribution_per_90": number(e, "defensive_contribution_per_90"),
        "set_pieces": set_pieces(e),
        "owned_pct": float(e["selected_by_percent"]),
        "transfers_in_gw": e["transfers_in_event"],
        "transfers_out_gw": e["transfers_out_event"],
        "price_outlook": price_outlook(e),
        "fixtures": fixtures_for(e["team"], gws, fixtures, teams),
        # Rolling fixture runs for transfer and captain planning (doubles count twice).
        "run_4": fixture_run(e["team"], gws[0], 4, fixtures, 99) if gws else None,
        "run_6": fixture_run(e["team"], gws[0], 6, fixtures, 99) if gws else None,
    }
    if since:
        row["since_return"] = since
    return row


RELIABLE_MINUTES_SHARE = 0.7  # of the minutes his club has played: a reliable starter


def captain_default(squad, last_gw):
    """The captain the brief keeps unless it has a strong case to move the armband
    (SKILL.md step 3). Among squad players who are available (no flag), have a game in the
    coming gameweek and have played at least RELIABLE_MINUTES_SHARE of the season's minutes,
    the one with the most points per game; minutes break a tie. Season numbers only: last
    week's points and form don't enter it. None if no one qualifies."""
    if not last_gw:
        return None
    rows = []
    for p in squad:
        next_fixture = (p.get("fixtures") or ["BLANK"])[0]
        share = (p.get("minutes") or 0) / (90 * last_gw)
        if p.get("status") != "a" or next_fixture.endswith("BLANK") or share < RELIABLE_MINUTES_SHARE:
            continue
        rows.append((p.get("points_per_game") or 0.0, p.get("minutes") or 0, p, share))
    if not rows:
        return None
    rows.sort(key=lambda r: (r[0], r[1]), reverse=True)
    ppg, _, best, share = rows[0]
    return {
        "name": best["name"], "points_per_game": ppg, "minutes_share": round(min(share, 1.0), 2),
        "next_fixture": best["fixtures"][0],
        "runners_up": [{"name": p["name"], "points_per_game": g} for g, _, p, _ in rows[1:3]],
        "rule": (f"Available, a game this gameweek, {RELIABLE_MINUTES_SHARE:.0%}+ of the season's "
                 "minutes, then the most points per game. Captain someone else only on a strong "
                 "case, and name it in over_default."),
    }


def _xgi(r):
    """Expected goal involvement for one match, or None if the API didn't send it."""
    if r.get("expected_goal_involvements") not in (None, ""):
        return float(r["expected_goal_involvements"])
    if r.get("expected_goals") in (None, "") and r.get("expected_assists") in (None, ""):
        return None
    return float(r.get("expected_goals") or 0) + float(r.get("expected_assists") or 0)


def match_line(r):
    x = _xgi(r)
    returns = r.get("goals_scored", 0) + r.get("assists", 0)
    return (f'GW{r.get("round")}: {r.get("minutes", 0)} min, {r.get("total_points", 0)} pts'
            + (f", G+A {returns}, xGI {x:.2f}" if x is not None else ""))


def underlying(rows, pos):
    """Is a poor run bad luck or bad form? Compares goals+assists with xGI over the matches given.

    Only attackers get a verdict: for goalkeepers and most defenders, points come from
    clean sheets and saves, which xGI says nothing about."""
    played = [r for r in rows if r.get("minutes", 0) > 0]
    xs = [_xgi(r) for r in played]
    if not played or any(x is None for x in xs):
        return None
    mins = sum(r["minutes"] for r in played)
    xgi = sum(xs)
    returns = sum(r.get("goals_scored", 0) + r.get("assists", 0) for r in played)
    per90 = xgi * 90 / mins if mins else 0.0
    out = {"matches": len(played), "minutes": mins, "goals_assists": returns,
           "xgi": round(xgi, 2), "xgi_per_90": round(per90, 2), "verdict": None}
    if pos not in ("MID", "FWD"):
        out["verdict"] = "not judged on xGI (goalkeeper or defender)"
    elif mins < 180:
        out["verdict"] = "too few minutes to judge"
    elif returns <= xgi - 1.0 and per90 >= 0.4:
        out["verdict"] = "unlucky: chances are there, returns aren't"
    elif per90 < 0.25:
        out["verdict"] = "poor form: few chances created or taken"
    elif returns >= xgi + 1.5:
        out["verdict"] = "running hot: returns well above chances"
    else:
        out["verdict"] = "in line with chances"
    return out


def recent_matches(summary, pos=None, last_gw=None):
    """The last five matches, whether minutes are falling, bad luck vs bad form over the
    last four, and the last gameweek in detail (for the captain and blank review)."""
    rows = sorted(summary.get("history", []),
                  key=lambda r: (r.get("round", 0), r.get("kickoff_time") or ""))
    last5 = rows[-5:]
    minutes = [r.get("minutes", 0) for r in last5]
    trend = "not enough matches"
    if len(minutes) >= 4:
        recent = sum(minutes[-2:]) / 2
        earlier = sum(minutes[:-2]) / len(minutes[:-2])
        trend = "falling" if earlier >= 45 and recent <= 0.6 * earlier else "steady"
    out = {"matches": [match_line(r) for r in last5], "minutes_trend": trend,
           "underlying_last_4": underlying(rows[-4:], pos)}
    if last_gw is not None:
        gw = [r for r in rows if r.get("round") == last_gw]
        if gw:
            xs = [_xgi(r) for r in gw]
            out["last_gw"] = {
                "gw": last_gw, "matches": len(gw),
                "minutes": sum(r.get("minutes", 0) for r in gw),
                "points": sum(r.get("total_points", 0) for r in gw),
                "goals": sum(r.get("goals_scored", 0) for r in gw),
                "assists": sum(r.get("assists", 0) for r in gw),
                "bonus": sum(r.get("bonus", 0) for r in gw),
                "xgi": None if any(x is None for x in xs) else round(sum(xs), 2),
            }
        else:
            out["last_gw"] = {"gw": last_gw, "matches": 0, "minutes": 0, "points": 0}
    return out


def selling_price(bought, now):
    """FPL's selling price in tenths: half of any profit, rounded down."""
    return bought + (now - bought) // 2 if now > bought else now


def purchase_prices(squad_ids, new_ids, by_id, transfers, free_hit_weeks):
    """Estimate what the manager paid for each player, in tenths of £m.

    Uses the most recent real purchase. Free Hit transfers are skipped because
    those squads revert. Players with no purchase came from the opening squad,
    at the season's start price. Moves made since the deadline aren't public,
    so those players are taken to be bought at today's price.
    """
    latest = {}
    for t in sorted(transfers, key=lambda t: t.get("time") or ""):
        if t["event"] not in free_hit_weeks:
            latest[t["element_in"]] = t["element_in_cost"]
    prices = {}
    for pid in squad_ids:
        e = by_id[pid]
        if pid in new_ids:
            prices[pid] = e["now_cost"]
        else:
            prices[pid] = latest.get(pid, e["now_cost"] - e["cost_change_start"])
    return prices


def replaceable_by(candidate, squad_ids, by_id, selling, bank, club_counts, club_limit):
    """Names of squad players this candidate could directly replace."""
    names = []
    for pid in squad_ids:
        out = by_id[pid]
        if out["element_type"] != candidate["element_type"]:
            continue
        if candidate["now_cost"] > bank + selling[pid]:
            continue
        if (candidate["team"] != out["team"]
                and club_counts.get(candidate["team"], 0) >= club_limit):
            continue
        names.append(out["web_name"])
    return names


def estimate_free_transfers(history, started_event, next_gw, cap=DEFAULT_MAX_FREE_TRANSFERS):
    """Replay the season under current rules: +1 per gameweek, capped. A Wildcard or
    Free Hit week neither uses free transfers nor adds one: the count carries over
    unchanged. (Checked against 26 managers' hits: treating a chip week as +1 overstated
    free transfers after every chip that was followed by a hit.) An estimate only."""
    chip_weeks = {c["event"] for c in history.get("chips", [])
                  if c["name"] in ("wildcard", "freehit")}
    made = {c["event"]: c["event_transfers"] for c in history.get("current", [])}
    ft = 1  # available for the gameweek after the one you joined in
    for gw in range(started_event + 1, next_gw):
        if gw in chip_weeks:
            continue
        ft = max(1, min(cap, ft - made.get(gw, 0) + 1))
    return ft


def chips_status(bootstrap, history, next_gw):
    used = history.get("chips", [])
    status = []
    for c in bootstrap.get("chips", []):
        start, stop = c.get("start_event"), c.get("stop_event")
        if start is None or stop is None or not (start <= next_gw <= stop):
            continue
        played = [u for u in used if u["name"] == c["name"] and start <= u["event"] <= stop]
        status.append({
            "chip": CHIP_NAMES.get(c["name"], c["name"]),
            "window": f"GW{start}-{stop}",
            "available": not played,
            "played_in": played[0]["event"] if played else None,
        })
    return status


def blank_double(fixtures, teams, gws):
    notes = []
    for gw in gws:
        count = {t: 0 for t in teams}
        for f in fixtures:
            if f.get("event") == gw:
                count[f["team_h"]] += 1
                count[f["team_a"]] += 1
        blanks = [teams[t] for t, n in count.items() if n == 0]
        doubles = [teams[t] for t, n in count.items() if n > 1]
        if blanks or doubles:
            notes.append({"gw": gw, "blank": blanks, "double": doubles})
    return notes


def fixture_run(team_id, start_gw, n, fixtures, final_gw):
    """Games and average difficulty over the next n gameweeks (doubles count twice)."""
    fdrs = [fdr for gw in range(start_gw, min(start_gw + n, final_gw + 1))
            for _, _, fdr in team_fixtures(team_id, gw, fixtures)]
    return {"games": len(fdrs), "avg_fdr": round(sum(fdrs) / len(fdrs), 2) if fdrs else None}


def chip_plan(fixtures, teams, by_id, order, xi_ids, chips, next_gw, final_gw, extra=None):
    """Week-by-week facts for timing the remaining chips, up to the last chip deadline.

    For each gameweek: blanks and doubles across the league, how many games the squad
    and the starting XI have, the XI's average difficulty, and which squad players blank
    or double. Fixtures without a gameweek yet (postponed) are counted per club, because
    that's usually where later double gameweeks come from."""
    left = [c for c in chips if c.get("available")]
    if not left:
        return None
    stops = []
    for c in left:
        try:
            stops.append(int(c["window"].split("-")[1]))
        except (KeyError, IndexError, ValueError):
            pass
    end = min(max(stops) if stops else final_gw, final_gw)
    weeks = []
    for gw in range(next_gw, end + 1):
        count = {t: 0 for t in teams}
        for f in fixtures:
            if f.get("event") == gw:
                count[f["team_h"]] = count.get(f["team_h"], 0) + 1
                count[f["team_a"]] = count.get(f["team_a"], 0) + 1

        def games(ids, count=count):
            return sum(count.get(by_id[i]["team"], 0) for i in ids)

        def fdrs(ids, gw=gw):
            return [fdr for i in ids for _, _, fdr in team_fixtures(by_id[i]["team"], gw, fixtures)]

        def avg(xs):
            return round(sum(xs) / len(xs), 2) if xs else None

        bench_ids = [i for i in order if i not in xi_ids]
        xi_fdr = fdrs(xi_ids)
        # Triple Captain candidates: squad midfielders and forwards with an easy game (2 or less).
        cap_options = []
        for i in order:
            if by_id[i]["element_type"] not in (3, 4):
                continue
            for opp, home, fdr in team_fixtures(by_id[i]["team"], gw, fixtures):
                if fdr <= 2:
                    cap_options.append(f'{by_id[i]["web_name"]} v {teams.get(opp, opp)} ({"H" if home else "A"}) {fdr}')
        weeks.append({
            "gw": gw,
            "double": sorted(teams[t] for t, n in count.items() if n > 1 and t in teams),
            "blank": sorted(teams[t] for t, n in count.items() if n == 0 and t in teams),
            "squad_games": games(order),
            "xi_games": games(xi_ids),
            "bench_games": games(bench_ids),
            "xi_avg_fdr": avg(xi_fdr),
            "bench_avg_fdr": avg(fdrs(bench_ids)),
            "squad_avg_fdr": avg(fdrs(order)),
            "captain_options": cap_options,
            "squad_blanks": [by_id[i]["web_name"] for i in order if count.get(by_id[i]["team"], 0) == 0],
            "squad_doubles": [by_id[i]["web_name"] for i in order if count.get(by_id[i]["team"], 0) > 1],
        })
        if extra:
            weeks[-1].update(extra(gw))
    unscheduled = {}
    for f in fixtures:
        if f.get("event") is None:
            for t in (f["team_h"], f["team_a"]):
                if t in teams:
                    unscheduled[teams[t]] = unscheduled.get(teams[t], 0) + 1
    return {
        "window": f"GW{next_gw}-{end}",
        "chips_left": [c["chip"] for c in left],
        "weeks": weeks,
        "unscheduled_fixtures": unscheduled or None,
        "note": ("Doubles and blanks are often announced late. Clubs with unscheduled fixtures "
                 "are the likeliest to get a double gameweek. Treat the plan as provisional and "
                 "re-check it every week."),
    }


def free_hit_weeks(history):
    return {c["event"] for c in history.get("chips", []) if c["name"] == "freehit"}


def locked_squad(src, team_id, last_gw, fh_weeks):
    """(gameweek, picks) for the manager's real squad, or None if there isn't one.

    A Free Hit squad lasts one gameweek and then reverts, so its picks are
    skipped in favour of the gameweek before.
    """
    gw = last_gw
    while gw in fh_weeks:
        gw -= 1
    if gw < 1:
        return None
    try:
        return gw, src.get(f"entry/{team_id}/event/{gw}/picks/")
    except NotFound:
        return None


NOISE = re.compile(r"\([^)]*\)|\[[^]]*\]|£\s*\d+(?:\.\d+)?m?|\b\d+(?:\.\d+)?m\b|^\s*\d+[.)]\s*|^\s*(?:GK|GKP|DEF|MID|FWD)\s*[:-]\s*|\(C\)|\(V\)",
                   re.IGNORECASE)


def squad_tokens(text):
    """Split a pasted squad into player names: commas, semicolons or new lines; prices,
    clubs in brackets, numbering, position labels and captain marks are dropped."""
    out = []
    for raw in re.split(r"[,;\n]+", text or ""):
        token = NOISE.sub(" ", raw).strip(" -•*\t")
        token = re.sub(r"\s{2,}", " ", token)
        if token:
            out.append(token)
    return out


def parse_squad(text, elements, by_id, teams=None):
    """Turn the manager's list into 15 ids. Every name that doesn't match is reported at
    once, with the closest names, so one paste is enough to fix them all."""
    teams = teams or {}
    label = lambda e: f'{e["web_name"]} ({teams.get(e["team"], "?")}, id {e["id"]})'
    ids, problems = [], []
    for token in squad_tokens(text):
        if token.isdigit():
            if int(token) in by_id:
                ids.append(int(token))
            else:
                problems.append(f"'{token}': no player has this id.")
            continue
        try:
            ids.append(find_player(elements, token)["id"])
        except SystemExit as e:
            n = norm(token)
            if "ambiguous" in str(e):
                same = [x for x in elements if n == norm(x["web_name"]) or n in norm(x["web_name"])
                        or n in norm(f'{x["first_name"]} {x["second_name"]}')]
                problems.append(f"'{token}' matches {len(same)} players: " + ", ".join(label(x) for x in same[:5])
                                + ". Use the id.")
            else:
                names = {norm(x["web_name"]): x for x in elements}
                close = difflib.get_close_matches(n, list(names), n=3, cutoff=0.6)
                problems.append(f"'{token}': no match." + (" Closest: " + ", ".join(label(names[c]) for c in close) + "."
                                                           if close else ""))
    if problems:
        raise SystemExit(f"Couldn't use {len(problems)} of the names in --squad:\n- " + "\n- ".join(problems)
                         + "\nFix those (an id always works) and run again.")
    if len(set(ids)) != 15:
        raise SystemExit(f"--squad needs 15 different players; got {len(set(ids))}.")
    shape = {p: 0 for p in SHAPE}
    for i in ids:
        shape[POS[by_id[i]["element_type"]]] += 1
    if shape != SHAPE:
        got = ", ".join(f"{n} {p}" for p, n in shape.items())
        raise SystemExit(f"--squad must be 2 GK, 5 DEF, 5 MID, 3 FWD; got {got}.")
    return ids


def parse_args(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--team-id", type=int, required=True)
    ap.add_argument("--squad", help="The current 15 after mid-week transfers: names or ids, separated by commas, "
                    "semicolons or new lines. Prices, clubs in brackets and numbering are ignored.")
    ap.add_argument("--bank", type=float, help="Current bank in £m. Overrides the estimate.")
    ap.add_argument("--candidates", type=int, default=6, help="Candidates per position.")
    ap.add_argument("--horizon", type=int, default=4, help="Gameweeks of fixtures to show.")
    ap.add_argument("--min-minutes", type=int, default=450,
                    help="Minimum season minutes for a transfer candidate (default 450, about 5 full games).")
    ap.add_argument("--all-prices", action="store_true",
                    help="List candidates even if one transfer can't afford them.")
    ap.add_argument("--data-dir", help="Read saved JSON instead of the live API.")
    ap.add_argument("--now", help="Override the current time (ISO 8601), for testing.")
    return ap.parse_args(argv)


def build_snapshot(args, src):
    boot = src.get("bootstrap-static/")
    fixtures = src.get("fixtures/")
    try:
        entry = src.get(f"entry/{args.team_id}/")
    except NotFound:
        raise SystemExit(f"FPL has no team with ID {args.team_id}. Check the number in the "
                         "address bar on the Points page.") from None
    history = src.get(f"entry/{args.team_id}/history/")

    teams = {t["id"]: t["short_name"] for t in boot["teams"]}
    elements = boot["elements"]
    by_id = {e["id"]: e for e in elements}
    settings = boot.get("game_settings", {})
    club_limit = settings.get("squad_team_limit", DEFAULT_CLUB_LIMIT)
    extra = settings.get("max_extra_free_transfers")
    max_ft = extra + 1 if extra is not None else DEFAULT_MAX_FREE_TRANSFERS

    now = (datetime.fromisoformat(args.now.replace("Z", "+00:00")) if args.now
           else datetime.now(timezone.utc))
    upcoming = [ev for ev in boot["events"]
                if datetime.fromisoformat(ev["deadline_time"].replace("Z", "+00:00")) > now]
    if not upcoming:
        return {"season_over": True}
    nxt = upcoming[0]
    next_gw = nxt["id"]
    deadline = datetime.fromisoformat(nxt["deadline_time"].replace("Z", "+00:00"))
    last_gw = next_gw - 1
    final_gw = max(ev["id"] for ev in boot["events"])
    gws = [g for g in range(next_gw, next_gw + args.horizon) if g <= final_gw]

    data_gaps = []
    weeks, read = gameweek_minutes(src, last_gw) if last_gw >= 1 else ({}, [])
    if last_gw >= 1 and not read:
        data_gaps.append("No per-gameweek minutes (event live data), so returns from injury "
                         "aren't measured: since_return and back_from_injury are missing.")
    since = {e["id"]: since_return(e, weeks.get(e["id"], {}), read, fixtures) for e in elements} if read else {}
    # Congestion and rotation (v1.7.0), from the same live data and the fixtures' kickoff times.
    live = {gw: src.get(f"event/{gw}/live/") for gw in read}
    live_stats = {gw: {el["id"]: el.get("stats") or {} for el in live[gw].get("elements") or []} for gw in read}
    rot = fpl_chips.rotation(live, read, fixtures, fpl_chips.rest_days(fixtures), by_id) if read else {}
    est = fpl_chips.Estimates(by_id, fixtures, last_gw, next_gw, since, rot, FDR_WEIGHT, number)

    def add_clean_sheet(row, pid):
        """A goalkeeper's or defender's clean-sheet chance in his next game (v1.7.0)."""
        if by_id[pid]["element_type"] in (1, 2):
            cs = [c for c in est.clean_sheet(pid, next_gw) if c is not None]
            row["clean_sheet_next"] = cs[0] if cs else None

    def running_hot(pid):
        """Returns well above chances over his last 4 appearances, from the live data."""
        rows = []
        for gw in sorted(read, reverse=True):
            st = live_stats[gw].get(pid) or {}
            if (st.get("minutes") or 0) > 0:
                rows.append(st)
            if len(rows) == 4:
                break
        u = underlying(rows, POS[by_id[pid]["element_type"]]) if rows else None
        return bool(u and (u.get("verdict") or "").startswith("running hot"))
    fh_weeks = free_hit_weeks(history)
    started = entry.get("started_event", 1)
    locked = locked_squad(src, args.team_id, last_gw, fh_weeks) if last_gw >= 1 else None

    locked_ids, locked_history, captain, vice = [], {}, None, None
    if locked:
        locked_gw, picks = locked
        ordered = sorted(picks["picks"], key=lambda p: p["position"])
        locked_ids = [p["element"] for p in ordered]
        locked_history = picks.get("entry_history") or {}
        captain = next((p["element"] for p in ordered if p["is_captain"]), None)
        vice = next((p["element"] for p in ordered if p["is_vice_captain"]), None)

    notes = []
    if args.squad:
        order = parse_squad(args.squad, elements, by_id, teams)
        captain = vice = None
        squad_src = "manual (--squad)"
    elif locked:
        order = locked_ids
        squad_src = f"public picks locked at GW{locked_gw} deadline"
        if locked_gw != last_gw:
            squad_src += f" (GW{last_gw} was a Free Hit, and that squad has reverted)"
            notes.append(f"The GW{last_gw} Free Hit squad was ignored because it reverted.")
        notes.append("Transfers made since the last deadline are not visible here. "
                     "Ask the manager, or re-run with --squad.")
    else:
        raise SystemExit(f"Team {args.team_id} has no public squad yet (it started in "
                         f"GW{started}). Pass its 15 players with --squad.")

    # Transfers since the deadline, only knowable when --squad is given.
    locked_set = set(locked_ids)
    new_ids = set(order) - locked_set if locked else set()
    sold_ids = locked_set - set(order) if locked else set()
    if args.squad and not locked:
        data_gaps.append("No locked squad to compare --squad with, so transfers since the "
                         "deadline are unknown.")

    # Selling prices need the transfer log.
    try:
        transfers = src.get(f"entry/{args.team_id}/transfers/")
    except FetchError:
        transfers = None
        data_gaps.append("Transfer log unavailable, so selling prices are unknown.")
    selling = {}
    bought = {}
    if transfers is not None and (locked or not args.squad):
        ids = list(set(order) | sold_ids)
        bought = purchase_prices(ids, new_ids, by_id, transfers, fh_weeks)
        selling = {i: selling_price(bought[i], by_id[i]["now_cost"]) for i in ids}

    # Bank in tenths of £m: --bank, else the locked bank adjusted for known moves.
    locked_bank = locked_history.get("bank", entry.get("last_deadline_bank") if locked else None)
    if args.bank is not None:
        bank = round(args.bank * 10)
        bank_src = "--bank"
    elif not args.squad:
        bank = locked_bank
        bank_src = "public data at the last deadline"
    elif locked_bank is not None and selling:
        bank = (locked_bank + sum(selling[i] for i in sold_ids)
                - sum(by_id[i]["now_cost"] for i in new_ids))
        bank_src = "estimated from the locked bank and the --squad changes"
    else:
        bank = None
        bank_src = None
        data_gaps.append("Bank unknown. Pass --bank.")

    # Free transfers, less any made since the deadline.
    ft_estimate = estimate_free_transfers(history, started, next_gw, max_ft)
    made_since = len(new_ids)
    hit_cost = max(0, made_since - ft_estimate) * HIT_COST
    if started >= next_gw:
        ft_estimate = None
        notes.append("This team hasn't reached its first deadline, so transfers are unlimited.")
        hit_cost = 0
    elif ft_estimate is not None:
        ft_estimate = max(0, ft_estimate - made_since)

    # One recent-match lookup per squad player.
    squad = []
    missing_history = []
    for i, pid in enumerate(order, 1):
        row = player_row(by_id[pid], teams, fixtures, gws, last_gw, since.get(pid), est)
        if pid in rot:
            row["rotation"] = rot[pid]
        add_clean_sheet(row, pid)
        row["slot"] = i if not args.squad else None
        row["role"] = ("captain" if pid == captain else
                       "vice" if pid == vice else None)
        row["selling_price"] = selling[pid] / 10 if pid in selling else None
        row["selling_price_after_fall"] = (
            selling_price(bought[pid], by_id[pid]["now_cost"] - 1) / 10 if pid in bought else None)
        try:
            row["recent"] = recent_matches(src.get(f"element-summary/{pid}/"), row["pos"], last_gw)
        except FetchError:
            row["recent"] = None
            missing_history.append(row["name"])
        squad.append(row)
    if missing_history:
        data_gaps.append("No recent-match data for: " + ", ".join(missing_history) + ".")
    last_gw_review = None
    if last_gw and squad:
        def brief(p):
            r = p.get("recent") or {}
            g = r.get("last_gw") or {}
            u = r.get("underlying_last_4") or {}
            return {"name": p["name"], "points": g.get("points"), "minutes": g.get("minutes"),
                    "xgi": g.get("xgi"), "form_verdict": u.get("verdict")}
        starters = [p for p in squad if p.get("slot") and p["slot"] <= 11]
        cap = next((p for p in squad if p.get("role") == "captain"), None)
        last_gw_review = {
            "gw": last_gw,
            "captain": brief(cap) if cap else None,
            # Starters who played and scored 2 or fewer: the "why did they blank" list.
            "blanks": [brief(p) for p in starters
                       if ((p.get("recent") or {}).get("last_gw") or {}).get("minutes", 0) > 0
                       and ((p.get("recent") or {}).get("last_gw") or {}).get("points", 0) <= 2],
            "note": "Uses the squad locked at the last deadline. xGI shows whether a blank was "
                    "bad luck (high xGI) or a poor pick (low xGI).",
        }

    club_counts = {}
    for pid in order:
        team = by_id[pid]["team"]
        club_counts[team] = club_counts.get(team, 0) + 1

    # Candidates that one transfer could actually bring in, best projection first.
    budget_known = bank is not None and all(pid in selling for pid in order)
    apply_budget = budget_known and not args.all_prices
    if not apply_budget and not args.all_prices:
        data_gaps.append("Bank or selling prices unknown, so candidates are not "
                         "filtered by affordability.")
    owned = set(order)
    candidates = {}
    missing_candidate_history = []
    for pt, label in POS.items():
        pool = [e for e in elements if e["element_type"] == pt and e["id"] not in owned
                and candidate_available(e) and e["minutes"] >= args.min_minutes]
        pool.sort(key=lambda e: projected_points(e, gws, fixtures, last_gw, since.get(e["id"]), est), reverse=True)
        chosen = []
        for e in pool:
            options = None
            if budget_known:
                options = replaceable_by(e, order, by_id, selling, bank, club_counts, club_limit)
                if apply_budget and not options:
                    continue
            row = player_row(e, teams, fixtures, gws, last_gw, since.get(e["id"]), est)
            if e["id"] in rot:
                row["rotation"] = rot[e["id"]]
            add_clean_sheet(row, e["id"])
            row["can_replace"] = options
            # Teammates already owned: they share every fixture, so a second one adds
            # little cover and a lot of correlation.
            row["same_club_in_squad"] = [by_id[pid]["web_name"] for pid in order
                                         if by_id[pid]["team"] == e["team"]]
            # The same luck-vs-form verdict the squad gets, so a player running hot
            # isn't bought on returns alone.
            try:
                row["recent"] = recent_matches(src.get(f"element-summary/{e['id']}/"),
                                               row["pos"], last_gw)
            except FetchError:
                row["recent"] = None
                missing_candidate_history.append(row["name"])
            chosen.append(row)
            if len(chosen) == args.candidates:
                break
        candidates[label] = chosen
    if missing_candidate_history:
        data_gaps.append("No recent-match data for candidates: "
                         + ", ".join(missing_candidate_history)
                         + ". Their luck-vs-form verdict is unknown.")

    # Players back from injury: 3+ gameweeks on 0 minutes, then minutes in one of the last two.
    # Best points per game (per appearance, so when fit) first; the brief checks team news
    # for the top 3.
    back = []
    for e in elements:
        s = since.get(e["id"])
        if not s or s["returned_gw"] < last_gw - 1:
            continue
        options = None
        if budget_known and e["id"] not in owned:
            options = replaceable_by(e, order, by_id, selling, bank, club_counts, club_limit)
        back.append({"name": e["web_name"], "club": teams[e["team"]],
                     "pos": POS[e["element_type"]], "price": e["now_cost"] / 10,
                     "points_per_game": number(e, "points_per_game"), "status": e["status"],
                     "chance_next": e["chance_of_playing_next_round"], "flag": flag(e),
                     "in_squad": e["id"] in owned, "can_replace": options, "since_return": s})
    back.sort(key=lambda r: -(r["points_per_game"] or 0))

    # Chips (v1.7.0): timing that avoids rotation risk, and a Free Hit built from scratch.
    chips = chips_status(boot, history, next_gw)
    xi_ids = [] if args.squad else order[:11]
    names = {e["id"]: e["web_name"] for e in elements}

    def week_extra(gw):
        crowded = sorted({teams[by_id[p]["team"]] for p in order if est.crowded(p, gw)})
        risks = [f'{names[p]} ({est.risk(p, gw)})' for p in order if est.risk(p, gw) in ("high", "medium")]
        return {k: v for k, v in (("crowded_clubs", crowded), ("rotation_risks", risks)) if v}

    plan = chip_plan(fixtures, teams, by_id, order, xi_ids, chips, next_gw, final_gw, week_extra)
    cap = captain_default(squad, last_gw)
    cap_pid = next((p for p in order if cap and names[p] == cap["name"]), None)
    timing = (fpl_chips.chip_timing(chips, [w["gw"] for w in plan["weeks"]], order, xi_ids, est, cap_pid,
                                    next_gw, names) if plan else None)
    free_hit = None
    if any(c["chip"] == "Free Hit" and c.get("available") for c in chips or []):
        if not (budget_known and read):
            data_gaps.append("Free Hit squad not built: it needs the bank, selling prices and live data.")
        else:
            free_hit = fpl_chips.build_free_hit(elements, by_id, order, selling, bank, est, next_gw, club_limit,
                                                candidate_available, lambda p: p not in owned and running_hot(p))
            if free_hit:
                rows = [player_row(by_id[p], teams, fixtures, gws, last_gw, since.get(p), est) for p in free_hit.pop("ids")]
                fh_cap = captain_default(rows, last_gw)
                free_hit["captain_default"] = fh_cap["name"] if fh_cap else None

    if args.bank is not None:
        bank_out = args.bank
    else:
        bank_out = bank / 10 if bank is not None else None
    value = locked_history.get("value", entry.get("last_deadline_value"))
    return {
        "team": {"id": args.team_id, "name": entry.get("name"),
                 "overall_points": entry.get("summary_overall_points"),
                 "overall_rank": entry.get("summary_overall_rank")},
        "next_gameweek": next_gw,
        "deadline_utc": deadline.isoformat(),
        "hours_to_deadline": round((deadline - now).total_seconds() / 3600, 1),
        "squad_source": squad_src,
        "squad_note": " ".join(notes) or None,
        "bank": bank_out,
        "bank_source": bank_src,
        "team_value": (value or 0) / 10 or None,
        "free_transfers_estimate": ft_estimate,
        "transfers_since_deadline": sorted(by_id[i]["web_name"] for i in new_ids) or None,
        "hit_cost_already_taken": hit_cost or None,
        "chips": chips,
        "blank_double_gws": blank_double(fixtures, teams, gws),
        "chip_plan": plan,
        "chip_timing": timing or None,
        "free_hit": free_hit,
        "congestion": fpl_chips.congestion(fixtures, teams, now) or None,
        "clubs_at_limit": [teams[t] for t, n in club_counts.items() if n >= club_limit],
        "last_gw_review": last_gw_review,
        "captain_default": cap,
        "squad": squad,
        "candidates": candidates,
        "back_from_injury": back[:6] if read else None,
        "data_gaps": data_gaps or None,
        "fdr_key": "Fixture number is FPL difficulty, 1 easy to 5 hard.",
        "projection_key": "projected_horizon is a rough ranking heuristic, not a forecast.",
    }


def main(argv=None):
    args = parse_args(argv)
    try:
        out = build_snapshot(args, Source(args.data_dir))
    except FetchError as e:
        raise SystemExit(str(e)) from None
    json.dump(out, sys.stdout, ensure_ascii=False, indent=1)
    print()


if __name__ == "__main__":
    main()
