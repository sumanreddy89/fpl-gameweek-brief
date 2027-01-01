"""Chip helpers for fpl_snapshot.py (v1.7.0): fixture congestion, rotation risk, chip timing
and the Free Hit squad. Standard library only.

Everything here works on data the snapshot already holds: FPL's fixture list (kickoff
times) and the per-gameweek live data it reads for returns from injury. FPL lists Premier
League games only, so cup and European games aren't counted: rest days are an upper bound.
"""

import math
from datetime import datetime

SHORT_REST_DAYS = 3  # a game on this many days' rest or fewer counts as congested
ROTATION_MIN_GAMES = 3  # short-rest games needed before a rotation risk is given
BENCH_WEIGHT = 0.1  # the Free Hit bench's points count this much
FREE_HIT_MARGIN = 5  # tenths of £m held back, because selling prices are estimates
FREE_HIT_POOL = 30  # players per position considered, by one-week estimate
FREE_HIT_CHEAP = 8  # plus this many of the cheapest per position, to fit the budget
SHAPE = {"GK": 2, "DEF": 5, "MID": 5, "FWD": 3}
XI_LIMITS = {"GK": (1, 1), "DEF": (3, 5), "MID": (2, 5), "FWD": (1, 3)}
POS = {1: "GK", 2: "DEF", 3: "MID", 4: "FWD"}
BB, TC, FH = "Bench Boost", "Triple Captain", "Free Hit"


def _time(text):
    return datetime.fromisoformat(text.replace("Z", "+00:00")) if text else None


def rest_days(fixtures):
    """{fixture id: {club: days since that club's previous Premier League game}}. The
    club's first listed game has no entry. Fixtures without a kickoff time are skipped."""
    by_club = {}
    for f in fixtures:
        t = _time(f.get("kickoff_time"))
        if t is None or f.get("id") is None:
            continue
        for club in (f["team_h"], f["team_a"]):
            by_club.setdefault(club, []).append((t, f["id"]))
    out = {}
    for club, games in by_club.items():
        games.sort()
        for (prev, _), (t, fid) in zip(games, games[1:]):
            out.setdefault(fid, {})[club] = round((t - prev).total_seconds() / 86400, 1)
    return out


CS_MIN_GAMES = 3  # games at a venue before its own rates are used, else the club's overall
APPEARANCE, CLEAN_SHEET, ATTACK_PER_XGI = 2, 4, 4.5  # GK/DEF points per game


def goal_rates(fixtures):
    """{club: {"home"|"away"|"all": [scored, conceded, games]}} from finished fixtures."""
    out = {}
    for f in fixtures:
        if not f.get("finished") or f.get("team_h_score") is None or f.get("team_a_score") is None:
            continue
        for club, venue, scored, conceded in ((f["team_h"], "home", f["team_h_score"], f["team_a_score"]),
                                             (f["team_a"], "away", f["team_a_score"], f["team_h_score"])):
            for key in (venue, "all"):
                r = out.setdefault(club, {}).setdefault(key, [0, 0, 0])
                r[0] += scored
                r[1] += conceded
                r[2] += 1
    return out


def clean_sheet_chance(rates, club, opp, home):
    """Chance of a clean sheet: expected goals against is the average of the club's goals
    conceded per game (at home or away, as this game is) and the opponent's goals scored per
    game (at its venue), and a clean sheet is zero goals, exp(-expected). None without data."""
    def per_game(team, venue, i):
        r = (rates.get(team) or {})
        row = r.get(venue) if (r.get(venue) or [0, 0, 0])[2] >= CS_MIN_GAMES else r.get("all")
        return row[i] / row[2] if row and row[2] else None
    conceded = per_game(club, "home" if home else "away", 1)
    scored = per_game(opp, "away" if home else "home", 0)
    if conceded is None or scored is None:
        return None
    return round(math.exp(-(conceded + scored) / 2), 2)


def club_games(club, gw, fixtures):
    """(fixture, difficulty) for each of a club's games in a gameweek."""
    out = []
    for f in fixtures:
        if f.get("event") != gw:
            continue
        if f["team_h"] == club:
            out.append((f, f["team_h_difficulty"]))
        elif f["team_a"] == club:
            out.append((f, f["team_a_difficulty"]))
    return out


def short_rest(club, fixture, rest):
    days = (rest.get(fixture.get("id")) or {}).get(club)
    return days is not None and days <= SHORT_REST_DAYS


def congestion(fixtures, teams, now):
    """Per club: days since its last Premier League game, days to its next, and the rest
    before that next game. Premier League games only (FPL lists no cup or European games)."""
    rest = rest_days(fixtures)
    out = {}
    for club, name in teams.items():
        games = sorted((_time(f["kickoff_time"]), f) for f in fixtures
                       if f.get("kickoff_time") and club in (f["team_h"], f["team_a"]))
        past = [(t, f) for t, f in games if t <= now]
        future = [(t, f) for t, f in games if t > now]
        if not past and not future:
            continue
        out[name] = {
            "days_since_last": round((now - past[-1][0]).total_seconds() / 86400, 1) if past else None,
            "days_to_next": round((future[0][0] - now).total_seconds() / 86400, 1) if future else None,
            "rest_before_next": (rest.get(future[0][1]["id"]) or {}).get(club) if future else None,
        }
    return out


def rotation(live, read, fixtures, rest, by_id):
    """{player id: rotation risk} from the club's recent games on SHORT_REST_DAYS or less:
    how often he started them. Gameweeks where the club played twice are skipped (the live
    data adds both games). An injury in one of those games also counts as not starting."""
    games = {}  # pid: [started, ...]
    for gw in read:
        rows = {el["id"]: el.get("stats") or {} for el in (live.get(gw) or {}).get("elements") or []}
        clubs = {}
        for f in fixtures:
            if f.get("event") == gw:
                for club in (f["team_h"], f["team_a"]):
                    clubs.setdefault(club, []).append(f)
        crowded = {club for club, fs in clubs.items() if len(fs) == 1 and short_rest(club, fs[0], rest)}
        for pid, st in rows.items():
            e = by_id.get(pid)
            if e and e["team"] in crowded:
                games.setdefault(pid, []).append(bool(st.get("starts")))
    out = {}
    for pid, started in games.items():
        n, k = len(started), sum(started)
        share = k / n
        if n < ROTATION_MIN_GAMES:
            risk = "not enough data"
        elif share >= 0.8:
            risk = "low"
        elif share >= 0.5:
            risk = "medium"
        else:
            risk = "high"
        out[pid] = {"short_rest_games": n, "started": k, "start_share": round(share, 2), "risk": risk}
    return out


class Estimates:
    """One-week point estimates, the same heuristic the snapshot ranks candidates with:
    the average of form and points per game, times the minutes share, scaled by fixture
    difficulty (since-return figures where they apply). On a short-rest game the share
    is replaced by how often he started such games, when that's known. The next gameweek
    is scaled by FPL's chance of playing."""

    def __init__(self, by_id, fixtures, last_gw, next_gw, since, rot, fdr_weight, number):
        self.by_id, self.fixtures, self.last_gw, self.next_gw = by_id, fixtures, last_gw, next_gw
        self.since, self.rot, self.fdr_weight, self.number = since, rot, fdr_weight, number
        self.rest = rest_days(fixtures)
        self.rates = goal_rates(fixtures)
        self._cache = {}

    def clean_sheet(self, pid, gw):
        """Clean-sheet chance for each of his club's games in a gameweek (None where unknown)."""
        club = self.by_id[pid]["team"]
        return [clean_sheet_chance(self.rates, club, f["team_a"] if f["team_h"] == club else f["team_h"],
                                   f["team_h"] == club) for f, _ in club_games(club, gw, self.fixtures)]

    def crowded(self, pid, gw):
        club = self.by_id[pid]["team"]
        return any(short_rest(club, f, self.rest) for f, _ in club_games(club, gw, self.fixtures))

    def risk(self, pid, gw):
        """His rotation risk if he plays on short rest this gameweek, else None."""
        if not self.crowded(pid, gw):
            return None
        return (self.rot.get(pid) or {}).get("risk", "not enough data")

    def week(self, pid, gw):
        key = (pid, gw)
        if key in self._cache:
            return self._cache[key]
        e, s = self.by_id[pid], self.since.get(pid)
        used = bool(s and s.get("used"))
        form = s["form"] if used else (self.number(e, "form") or 0.0)
        base = (form + (self.number(e, "points_per_game") or 0.0)) / 2
        share = s["minutes_share"] if used else min(1.0, e["minutes"] / (90 * max(1, self.last_gw)))
        r = self.rot.get(pid)
        total = 0.0
        defender = e["element_type"] in (1, 2)
        attack = (self.number(e, "expected_goal_involvements_per_90") or 0.0) * ATTACK_PER_XGI
        for (f, fdr), cs in zip(club_games(e["team"], gw, self.fixtures), self.clean_sheet(pid, gw)):
            eff = share
            if r and r["risk"] != "not enough data" and short_rest(e["team"], f, self.rest):
                eff = r["start_share"]
            if defender and cs is not None:
                # Goalkeepers and defenders: mainly the clean-sheet chance, not points per game.
                total += eff * (APPEARANCE + CLEAN_SHEET * cs + attack)
            else:
                total += base * eff * self.fdr_weight.get(fdr, 1.0)
        if gw == self.next_gw and e.get("chance_of_playing_next_round") is not None:
            total *= e["chance_of_playing_next_round"] / 100
        self._cache[key] = round(total, 2)
        return self._cache[key]


def xi_value(ids, points, pos):
    """(XI points, bench points, XI ids) for the best valid XI by `points`."""
    by_pos = {}
    for p in sorted(ids, key=lambda p: -points[p]):
        by_pos.setdefault(pos[p], []).append(p)
    xi, rest = [], []
    for k, (low, high) in XI_LIMITS.items():
        xi += by_pos.get(k, [])[:low]
        rest += by_pos.get(k, [])[low:high]
    rest.sort(key=lambda p: -points[p])
    xi += rest[:11 - len(xi)]
    xi_pts = sum(points[p] for p in xi)
    return xi_pts, sum(points[p] for p in ids) - xi_pts, xi


def squad_value(ids, points, pos):
    xi_pts, bench_pts, _ = xi_value(ids, points, pos)
    return xi_pts + BENCH_WEIGHT * bench_pts


class FreeHit:
    """The best one-week 15 for a Free Hit: 2/5/5/3, at most club_limit per club, within
    the budget (owned players cost their selling price, the rest their price). Local search:
    start from the cheapest valid squad, then make the best 1-for-1 and 2-for-2 swaps until
    none adds value."""

    def __init__(self, pool, owned, cost, points, pos, club, budget, club_limit):
        self.pool, self.owned, self.cost, self.points = pool, set(owned), cost, points
        self.pos, self.club, self.budget, self.club_limit = pos, club, budget, club_limit

    def valid(self, ids):
        if sum(self.cost[p] for p in ids) > self.budget:
            return False
        counts = {}
        for p in ids:
            counts[self.club[p]] = counts.get(self.club[p], 0) + 1
            if counts[self.club[p]] > self.club_limit:
                return False
        return True

    def value(self, ids):
        return squad_value(ids, self.points, self.pos)

    def cheapest(self):
        ids, counts = [], {}
        for k, n in SHAPE.items():
            for p in sorted((p for p in self.pool if self.pos[p] == k), key=lambda p: (self.cost[p], -self.points[p])):
                if len([q for q in ids if self.pos[q] == k]) == n:
                    break
                if counts.get(self.club[p], 0) < self.club_limit:
                    ids.append(p)
                    counts[self.club[p]] = counts.get(self.club[p], 0) + 1
        return ids if len(ids) == 15 and self.valid(ids) else None

    def improve(self, ids, max_swaps=None, pairs=True):
        """Best swaps from `ids` until none adds value (or max_swaps one-for-one swaps)."""
        ids, made = list(ids), 0
        by_pos = {k: [p for p in self.pool if self.pos[p] == k] for k in SHAPE}
        top = {k: sorted(v, key=lambda p: -self.points[p])[:15] for k, v in by_pos.items()}
        while max_swaps is None or made < max_swaps:
            best, best_val = None, self.value(ids) + 1e-9
            for i, out in enumerate(ids):
                for inn in by_pos[self.pos[out]]:
                    if inn in ids:
                        continue
                    trial = ids[:i] + [inn] + ids[i + 1:]
                    if self.valid(trial):
                        v = self.value(trial)
                        if v > best_val:
                            best, best_val = trial, v
            if best is None and pairs and max_swaps is None:
                for i in range(15):
                    for j in range(i + 1, 15):
                        for a in top[self.pos[ids[i]]]:
                            if a in ids:
                                continue
                            for b in top[self.pos[ids[j]]]:
                                if b in ids or b == a:
                                    continue
                                trial = list(ids)
                                trial[i], trial[j] = a, b
                                if self.valid(trial):
                                    v = self.value(trial)
                                    if v > best_val:
                                        best, best_val = trial, v
            if best is None:
                break
            ids, made = best, made + 1
        return ids

    def build(self):
        start = self.cheapest()
        return self.improve(start) if start else None


def build_free_hit(elements, by_id, order, selling, bank, est, gw, club_limit, eligible, hot):
    """The Free Hit squad for gameweek `gw`, or None if the budget or pool doesn't allow one.
    `eligible(e)` says whether a player can be bought; `hot(pid)` whether his returns run
    ahead of his chances (not bought on returns alone; an owned one may be kept)."""
    owned = set(order)
    pos = {e["id"]: POS[e["element_type"]] for e in elements}
    points = {}
    pool = set(owned)
    for k in SHAPE:
        cands = [e for e in elements if POS[e["element_type"]] == k and e["id"] not in owned
                 and eligible(e) and not hot(e["id"])]
        for e in cands:
            points[e["id"]] = est.week(e["id"], gw)
        ranked = sorted(cands, key=lambda e: -points[e["id"]])[:FREE_HIT_POOL]
        cheap = sorted(cands, key=lambda e: (e["now_cost"], -points[e["id"]]))[:FREE_HIT_CHEAP]
        pool |= {e["id"] for e in ranked + cheap}
    for p in owned:
        points[p] = est.week(p, gw)
    cost = {p: (selling[p] if p in owned else by_id[p]["now_cost"]) for p in pool}
    budget = sum(selling[p] for p in order) + bank - FREE_HIT_MARGIN
    club = {p: by_id[p]["team"] for p in pool}
    fh = FreeHit(sorted(pool), owned, cost, points, pos, club, budget, club_limit)
    squad = fh.build()
    if not squad:
        return None
    # Three ordinary transfers from the current squad, for comparison (no margin: the
    # current squad must fit).
    swaps = FreeHit(sorted(pool), owned, cost, points, pos, club, budget + FREE_HIT_MARGIN, club_limit)
    three = swaps.improve(list(order), max_swaps=3) if swaps.valid(list(order)) else None
    xi_pts, bench_pts, xi = xi_value(squad, points, pos)
    bench = sorted((p for p in squad if p not in xi), key=lambda p: (pos[p] != "GK", -points[p]))
    name = {p: by_id[p]["web_name"] for p in pool}

    def row(p):
        cs = est.clean_sheet(p, gw) if pos[p] in ("GK", "DEF") else []
        out = {"name": name[p], "pos": pos[p], "cost": cost[p] / 10, "estimate": points[p],
               "kept": p in owned, "rotation_risk": est.risk(p, gw)}
        if cs and cs[0] is not None:
            out["clean_sheet"] = cs[0]
        return out

    return {
        "gameweek": gw, "budget": budget / 10, "cost": sum(cost[p] for p in squad) / 10,
        "xi": [row(p) for p in sorted(xi, key=lambda p: list(SHAPE).index(pos[p]))],
        "bench": [row(p) for p in bench],
        "kept": sorted(name[p] for p in squad if p in owned),
        "estimate": {"xi": round(xi_pts, 1), "bench": round(bench_pts, 1),
                     "current_squad_xi": round(xi_value(list(order), points, pos)[0], 1),
                     "three_swaps_xi": round(xi_value(three, points, pos)[0], 1) if three else None},
        "ids": squad,
        "note": (f"Budget: the squad's selling value plus the bank, less £{FREE_HIT_MARGIN / 10:.1f}m "
                 "because selling prices are estimates. Estimates are the snapshot's one-week heuristic, "
                 "not a forecast; players running hot aren't bought on returns alone."),
    }


def window(chip):
    try:
        start, stop = chip["window"].replace("GW", "").split("-")
        return int(start), int(stop)
    except (KeyError, ValueError, AttributeError):
        return None


def chip_timing(chips, plan_gws, order, xi_ids, est, captain_pid, next_gw, names):
    """A suggested gameweek for Bench Boost and Triple Captain, and for any chip that expires
    this gameweek. Bench Boost: the week the 15's one-week estimates add up highest, leaving
    out weeks where 2 or more of the 15 play on short rest with high rotation risk. Triple
    Captain: the default captain's best week, leaving out weeks he plays on short rest with
    high rotation risk. Neither takes the window's last week (a week of slack), and they
    don't share a week. A chip that expires this gameweek is played this gameweek anyway,
    with rotation-safe picks: an unused chip is worth nothing."""
    out, taken = [], set()
    left = {c["chip"]: window(c) for c in chips or [] if c.get("available") and window(c)}

    def high(p, gw):
        return est.risk(p, gw) == "high"

    def pick(chip, score, avoid):
        start, stop = left[chip]
        if stop == next_gw:
            # Only one chip a gameweek: a second chip expiring now can't be played too.
            return (None if next_gw in taken else next_gw), True, []
        gws = [g for g in plan_gws if max(start, next_gw) <= g <= stop]
        slack = [g for g in gws if g < stop] or gws
        avoided = [{"gw": g, "why": avoid(g)} for g in slack if avoid(g)]
        ok = [g for g in slack if not avoid(g) and g not in taken] or [g for g in slack if g not in taken] or slack
        return (max(ok, key=lambda g: (score(g), -g)) if ok else None), False, avoided

    if BB in left:
        def bb_avoid(g):
            risky = [names[p] for p in order if high(p, g)]
            return f"high rotation risk on short rest: {', '.join(risky)}" if len(risky) >= 2 else None
        gw, expires, avoided = pick(BB, lambda g: sum(est.week(p, g) for p in order), bb_avoid)
        if gw is not None:
            taken.add(gw)
            risky = sorted((p for p in order if est.risk(p, gw) in ("high", "medium")), key=lambda p: est.week(p, gw))
            item = {"chip": BB, "gw": gw, "expires": expires, "squad_estimate": round(sum(est.week(p, gw) for p in order), 1),
                    "avoided": avoided}
            item["why"] = ("Expires this gameweek: play it anyway. Bench and sell the rotation risks first."
                           if expires else "The 15's highest one-week total in the window"
                           + (", leaving out weeks with rotation risk." if avoided else "."))
            if risky:
                item["rotation_risks"] = [names[p] for p in risky]
            out.append(item)
    if TC in left and captain_pid is not None:
        def tc_avoid(g):
            return f"{names[captain_pid]} on short rest with high rotation risk" if high(captain_pid, g) else None
        gw, expires, avoided = pick(TC, lambda g: est.week(captain_pid, g), tc_avoid)
        if gw is not None:
            cap = captain_pid
            if expires and est.risk(cap, gw) in ("high", "medium"):
                safe = [p for p in order if est.risk(p, gw) not in ("high", "medium") and est.week(p, gw) > 0]
                cap = max(safe, key=lambda p: est.week(p, gw)) if safe else cap
            taken.add(gw)
            out.append({"chip": TC, "gw": gw, "expires": expires, "captain": names[cap],
                        "captain_estimate": est.week(cap, gw), "avoided": avoided,
                        "why": ("Expires this gameweek: play it anyway on a rotation-safe captain."
                                if expires else "The default captain's best one-week estimate in the window"
                                + (", leaving out weeks he may be rested." if avoided else "."))})
    if FH in left and left[FH][1] == next_gw:
        if next_gw in taken:
            out.append({"chip": FH, "gw": None, "expires": True,
                        "why": "Also expires this gameweek, but only one chip can be played a gameweek."})
        else:
            out.append({"chip": FH, "gw": next_gw, "expires": True,
                        "why": "Expires this gameweek: play it anyway; free_hit picks low-risk starters first."})
    for chip in (BB, TC):
        if chip in left and left[chip][1] == next_gw and not any(i["chip"] == chip for i in out):
            out.append({"chip": chip, "gw": None, "expires": True,
                        "why": "Also expires this gameweek, but only one chip can be played a gameweek."})
    return out
