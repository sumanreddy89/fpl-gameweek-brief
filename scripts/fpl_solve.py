#!/usr/bin/env python3
"""Find the transfers this gameweek that add the most projected points over the next N.

Each plan is a set of transfers made now. It is scored by the best valid starting XI
each gameweek over the horizon (no captain: that stays a judgment call), minus 4 for
every transfer beyond the free ones. It must fit the bank (using the snapshot's
estimated selling prices), the 15-man shape and the club limit.

Projected gains run high, and a solver picks the largest, so every plan also shows an
adjusted gain: the projected points gain times ADJUSTMENT, less any hit. ADJUSTMENT is
what one projected point of gain has been worth in fpl_backtest.py's pair test. The
recommendation answers two questions. Is a move worth making at all? Only if the best
plan's adjusted gain is at least NOISE_FLOOR, and every further transfer must add
NOISE_FLOOR over the best plan with one fewer (HIT_MARGIN if it costs a hit); otherwise
the smaller plan is recommended and the rest banked. If so, now or next week? Moving now, then using next week's free
transfers, is compared with rolling, then using them next week; moving wins if it is
ahead by more than TIMING_TIE. ROLL_RULE switches back to the old rule, which applied
the noise floor to that timing gap and so almost never moved at 1 free transfer.

The solver proposes. SKILL.md's rules (rolling is the default, never buy a player
running hot, same-club overlap) still decide, so each plan lists what they'd flag.
Chips are out of scope. Standard library only; it never logs in or changes a team.

    python3 fpl_solve.py --team-id 1234567
    python3 fpl_solve.py --team-id 1234567 --lock Haaland --ignore Isak --availability "Saka=15-16:0"
    python3 fpl_solve.py --team-id 1234567 --snapshot /tmp/snap.json   # reuse a snapshot
"""

import argparse
import itertools
import json
import sys

import fpl_snapshot as snap

HORIZON = 5
HIT = 4
# From fpl_backtest.py pair_test on 2026/27: fitted after GW4-6 (0.709), checked after
# GW7-9 (0.807 there, so this is on the cautious side). Re-run the backtest to update.
ADJUSTMENT = 0.71
# From the same test; fpl_backtest.py prints what today's data would suggest next to these.
NOISE_FLOOR = 3.0  # adjusted points: below this the preferred player scored more only 53-62% of the time
# "two_questions": the noise floor decides whether a move is worth making; moving now
# must then beat rolling by more than TIMING_TIE. "floor_on_gap": the old rule, moving
# now must beat rolling by the noise floor. Chosen on reasoning and weak evidence: see
# the README's "Rolling or moving" section for the replay table.
ROLL_RULE = "two_questions"
ROLL_RULES = ("two_questions", "floor_on_gap")
TIMING_TIE = 0.5  # adjusted points: closer than this, roll
PRICE_NEAR = 95  # % of the way to a price change, as fpl_daily's alerts use
HIT_MARGIN = 5.0  # adjusted points beyond each hit: from there a hit paid for itself at least 65% of the time
POOL = 30  # incoming players considered per position, by projected points
BEAM = 60  # plans of k transfers extended to k+1
FORMATION = {"GK": (1, 1), "DEF": (3, 5), "MID": (2, 5), "FWD": (1, 3)}


def formation_limits(boot):
    """(min, max) starters per position, from FPL's settings where it gives them."""
    out = dict(FORMATION)
    for t in boot.get("element_types", []):
        pos = snap.POS.get(t.get("id"))
        if pos and t.get("squad_min_play") is not None and t.get("squad_max_play") is not None:
            out[pos] = (t["squad_min_play"], t["squad_max_play"])
    return out


def xi_points(points_by_pos, limits, starters=11):
    """Points of the best valid XI from one gameweek's points per position. Each position's
    minimum is filled with its best players, then the best of the rest up to each maximum:
    with these limits that greedy choice is the best possible XI."""
    total, rest, forced = 0.0, [], 0
    for pos, values in points_by_pos.items():
        low, high = limits[pos]
        values = sorted(values, reverse=True)
        total += sum(values[:low])
        forced += min(low, len(values))
        rest += values[low:high]
    rest.sort(reverse=True)
    return total + sum(rest[:starters - forced])


class Team:
    """The squad, its money and the projections, in tenths of £m."""

    def __init__(self, squad, bank, selling, players, points, limits, club_limit):
        self.squad, self.bank, self.selling = list(squad), bank, selling
        self.players, self.points, self.limits, self.club_limit = players, points, limits, club_limit
        self.weeks = len(next(iter(points.values()))) if points else 0
        self.base = self.weekly(self.squad)

    def pos(self, pid):
        return snap.POS[self.players[pid]["element_type"]]

    def weekly(self, ids):
        """Best-XI points in each gameweek of the horizon."""
        out = []
        for w in range(self.weeks):
            by_pos = {}
            for pid in ids:
                by_pos.setdefault(self.pos(pid), []).append(self.points[pid][w])
            out.append(xi_points(by_pos, self.limits))
        return out

    def allowed(self, outs, ins):
        """Do these transfers keep the shape, the budget and the club limit?"""
        if sorted(self.pos(p) for p in outs) != sorted(self.pos(p) for p in ins):
            return False
        if len(set(ins)) != len(ins) or set(ins) & set(self.squad):
            return False
        cost = sum(self.players[p]["now_cost"] for p in ins) - sum(self.selling[p] for p in outs)
        if cost > self.bank:
            return False
        clubs = {}
        for pid in [p for p in self.squad if p not in outs] + list(ins):
            club = self.players[pid]["team"]
            clubs[club] = clubs.get(club, 0) + 1
            if clubs[club] > self.club_limit:
                return False
        return True


def search(team, pool, max_transfers, locked=(), must_buy=()):
    """{(outs, ins): weekly XI points} for every allowed plan of up to max_transfers
    transfers: all single moves and pairs from the pool, then longer plans grown from
    the best shorter ones."""
    sellable = [p for p in team.squad if p not in locked]
    plans = {}

    def consider(outs, ins):
        key = (tuple(sorted(outs)), tuple(sorted(ins)))
        if key not in plans and team.allowed(key[0], key[1]):
            plans[key] = team.weekly([p for p in team.squad if p not in key[0]] + list(key[1]))

    by_pos = {}
    for pid in pool:
        by_pos.setdefault(team.pos(pid), []).append(pid)
    if max_transfers >= 1:
        for out in sellable:
            for pid in by_pos.get(team.pos(out), []):
                consider((out,), (pid,))
    if max_transfers >= 2:
        for a, b in itertools.combinations(sellable, 2):
            pa, pb = team.pos(a), team.pos(b)
            ins = (itertools.combinations(by_pos.get(pa, []), 2) if pa == pb
                   else itertools.product(by_pos.get(pa, []), by_pos.get(pb, [])))
            for pair in ins:
                consider((a, b), pair)
    for k in range(3, max_transfers + 1):
        shorter = sorted((key for key in plans if len(key[0]) == k - 1), key=lambda key: -sum(plans[key]))
        for outs, ins in shorter[:BEAM]:
            for out in sellable:
                if out in outs:
                    continue
                for pid in by_pos.get(team.pos(out), []):
                    if pid not in ins:
                        consider(outs + (out,), ins + (pid,))
    return {key: value for key, value in plans.items() if set(must_buy) <= set(key[1])}


def score(team, outs, ins, weekly, free_transfers):
    gain = sum(weekly) - sum(team.base)
    hits = 0 if free_transfers is None else max(0, len(ins) - free_transfers)
    return {"points_gain": round(gain, 1), "hits": hits,
            "raw_gain": round(gain - HIT * hits, 1),
            "adjusted_gain": round(ADJUSTMENT * gain - HIT * hits, 1)}


def recommend(plans, free_transfers, cap):
    """Index of the recommended plan in `plans` (best adjusted gain first), or None to roll,
    and why.

    Every transfer must earn its place. The first must reach NOISE_FLOOR. Each further free
    transfer must add NOISE_FLOOR over the best plan with one transfer fewer, and each
    transfer that costs a hit must add HIT_MARGIN; otherwise the smaller plan is
    recommended and the rest banked. Rolling counts as 0. A plan is also judged against the
    plan chosen so far, so a step that only catches up with a weak smaller plan isn't
    enough. With unlimited transfers only the floor applies."""
    def size(plan):
        return len(plan.get("ins") or ()) or plan["hits"] + 1

    def step(n):
        if free_transfers is None:
            return 0.0
        return HIT_MARGIN if n > free_transfers else NOISE_FLOOR

    best_at = {}
    for i, plan in enumerate(plans):
        best_at.setdefault(size(plan), i)
    best_gain = {0: 0.0, **{n: plans[i]["adjusted_gain"] for n, i in best_at.items()}}
    choice, gain, chosen_n = None, 0.0, 0
    turned_down = []
    for n in sorted(best_at):
        plan = plans[best_at[n]]
        if plan["adjusted_gain"] < NOISE_FLOOR:
            continue
        over_smaller = plan["adjusted_gain"] - best_gain.get(n - 1, 0.0)
        over_chosen = plan["adjusted_gain"] - gain
        if n > 1 and (over_smaller < step(n) or over_chosen < sum(step(k) for k in range(chosen_n + 1, n + 1))):
            if plan["adjusted_gain"] > gain:
                turned_down.append((n, plan))
            continue
        choice, gain, chosen_n = best_at[n], plan["adjusted_gain"], n
    if choice is not None:
        plan = plans[choice]
        why = f"Adjusted gain {plan['adjusted_gain']} is above the noise floor of {NOISE_FLOOR}."
        if chosen_n > 1:
            why += (f" Each of its {chosen_n} transfers adds at least {NOISE_FLOOR} (or {HIT_MARGIN} "
                    "for one that costs a hit) over the best plan with one fewer.")
        if plan["hits"]:
            why = (f"Adjusted gain {plan['adjusted_gain']} after {plan['hits']} hit(s): the extra transfers "
                   f"add at least {HIT_MARGIN} per hit over the best plan with fewer hits.")
        later = [(n, p) for n, p in turned_down if n > chosen_n]
        if later:
            n, top = max(later, key=lambda t: t[1]["adjusted_gain"])
            need = "a hit needs " + str(HIT_MARGIN) if n > (free_transfers or n) else "each extra transfer needs " + str(NOISE_FLOOR)
            why += (f" A plan with {n} transfers scores {top['adjusted_gain']}"
                    + (f" ({top['hits']} hit(s))" if top["hits"] else "")
                    + f", but {need} over the best plan with one fewer, so bank the rest.")
        return choice, why
    if free_transfers is not None and free_transfers >= cap:
        free = [i for i, p in enumerate(plans) if not p["hits"] and p["adjusted_gain"] > 0]
        if free:
            return free[0], (f"{cap} transfers are banked, the most allowed, so rolling would waste one; "
                             "this is the best plan without a hit.")
    best = plans[0]["adjusted_gain"] if plans else None
    return None, ("Roll: no plan's adjusted gain"
                  + (f" (best {best})" if best is not None else "")
                  + f" is clearly above noise (needs {NOISE_FLOOR}; each further transfer must add "
                    f"{NOISE_FLOOR}, or {HIT_MARGIN} if it costs a hit, over the best plan with one fewer).")


def then_next(team, pool, outs, ins, free_then, hits=0, locked=(), must_buy=()):
    """A plan now (outs -> ins; none at all to roll), then the plan of up to two free
    transfers next gameweek that recommend's rule would pick, scored over the same gameweeks against doing nothing. Rolling
    and moving now are compared this way, so each gets the free transfers it leaves for
    next week. Prices and projections are taken as they are today. Returns None if the
    horizon has no next gameweek or the free transfers are unknown."""
    if team.weeks < 2 or free_then is None:
        return None
    squad = [p for p in team.squad if p not in outs] + list(ins)
    spent = sum(team.players[p]["now_cost"] for p in ins) - sum(team.selling[p] for p in outs)
    selling = {**team.selling, **{p: team.players[p]["now_cost"] for p in ins}}
    later = Team(squad, team.bank - spent, selling, team.players,
                 {pid: weeks[1:] for pid, weeks in team.points.items()}, team.limits, team.club_limit)
    found = search(later, [p for p in pool if p not in squad], min(2, free_then),
                   set(locked) & set(squad), set(must_buy) - set(squad))
    found[((), ())] = later.base
    # Next week's plan follows the same rule as this week's: each transfer must add the
    # noise floor over the best plan with one fewer, so a path isn't credited with a
    # transfer the solver would then bank.
    best = {}
    for key, weeks in found.items():
        n = len(key[1])
        if n not in best or round(sum(weeks), 6) > round(sum(found[best[n]]), 6):
            best[n] = key
    adjusted = {n: ADJUSTMENT * (sum(found[k]) - sum(later.base)) for n, k in best.items()}
    chosen = 0
    for n in sorted(k for k in best if k):
        if adjusted[n] >= NOISE_FLOOR and adjusted[n] - adjusted.get(n - 1, 0.0) >= NOISE_FLOOR \
                and adjusted[n] - adjusted[chosen] >= NOISE_FLOOR * (n - chosen):
            chosen = n
    next_outs, next_ins = best[chosen]
    weekly = [team.weekly(squad)[0]] + found[(next_outs, next_ins)]
    gain = sum(weekly) - sum(team.base)
    return {"outs": next_outs, "ins": next_ins, "weekly": weekly, "hits": hits,
            "points_gain": round(gain, 1), "raw_gain": round(gain - HIT * hits, 1),
            "adjusted_gain": round(ADJUSTMENT * gain - HIT * hits, 1), "free_next": free_then}


def pressure(e):
    """FPL's projected progress to a price change at the next update (+ rise, - fall), or None."""
    outlook = snap.price_outlook(e) or {}
    if outlook.get("locked_until"):
        return None
    return outlook.get("projected_next_update_pct")


def price_watch(waiting, by_id, selling, after_fall, bank, money):
    """One line, or None: rolling waits a week, and the roll path's player to buy may rise or
    the player to sell may fall before then. Not modelled, only reported, with the bank that
    making the roll path's moves now would leave."""
    if not waiting or not waiting["ins"]:
        return None
    notes = []
    for p in waiting["ins"]:
        pct = pressure(by_id[p])
        if pct is not None and pct >= PRICE_NEAR:
            notes.append(f"{by_id[p]['web_name']} (£{money(by_id[p]['now_cost'])}m) is {pct:.0f}% of the way to a rise")
    for p in waiting["outs"]:
        pct = pressure(by_id[p])
        if pct is not None and pct <= -PRICE_NEAR and after_fall.get(p, selling[p]) < selling[p]:
            notes.append(f"{by_id[p]['web_name']} is {-pct:.0f}% of the way to a fall, which would cut his "
                         f"selling price from £{money(selling[p])}m to £{money(after_fall[p])}m")
    if not notes:
        return None
    left = bank - sum(by_id[p]["now_cost"] for p in waiting["ins"]) + sum(selling[p] for p in waiting["outs"])
    return ("Price watch for the roll path: " + "; ".join(notes)
            + f". Making its moves now would leave £{money(left)}m in the bank.")


DRIVERS = ("minutes", "points_per_match", "fixtures")


def drivers(before, after):
    """Split after - before, where each is minutes x points per match x fixtures, into the
    part each factor contributes. Each factor is swapped in every possible order and its
    effect averaged, so the parts always add up to the whole difference."""
    def value(chosen):
        out = 1.0
        for name in DRIVERS:
            out *= after[name] if name in chosen else before[name]
        return out

    parts = {}
    for name in DRIVERS:
        total = 0.0
        for order in itertools.permutations(DRIVERS):
            done = set(order[:order.index(name)])
            total += value(done | {name}) - value(done)
        parts[name] = round(total / 6, 1)
    return parts


def checks(src, team, outs, ins, squad_rows, last_gw):
    """What SKILL.md's rules would flag about this plan, for the agent to weigh."""
    notes = []

    def row(pid):
        return {"name": team.players[pid]["web_name"], "club": team.players[pid]["team"], "pos": team.pos(pid)}

    overlap = {r["name"]: mates for r, mates in snap.club_overlap(
        [row(p) for p in team.squad], [row(p) for p in outs], [row(p) for p in ins])}
    recent_of = {r["id"]: r.get("recent") for r in squad_rows}
    for pid in outs:
        verdict = ((recent_of.get(pid) or {}).get("underlying_last_4") or {}).get("verdict") or ""
        if verdict.startswith("unlucky"):
            notes.append(f"{team.players[pid]['web_name']} (out) is unlucky: chances are there. "
                         "Don't sell on a blank run alone.")
    for pid in ins:
        e = team.players[pid]
        try:
            recent = snap.recent_matches(src.get(f"element-summary/{pid}/"), team.pos(pid), last_gw)
            verdict = (recent.get("underlying_last_4") or {}).get("verdict") or ""
        except snap.FetchError:
            verdict = None
            notes.append(f"{e['web_name']} (in): no match data, so his form verdict is unknown.")
        if verdict and verdict.startswith("running hot"):
            notes.append(f"{e['web_name']} (in) is running hot: returns well above chances. "
                         "Don't buy on returns alone.")
        mates = overlap.get(e["web_name"])
        if mates:
            notes.append(f"{e['web_name']} (in) adds to his club alongside {', '.join(mates)}: "
                         "say why both are worth holding.")
        if e.get("status", "a") != "a":
            notes.append(f"{e['web_name']} (in) has an FPL flag: {e.get('news') or e['status']}.")
    return notes


def names(text_list, elements, by_id):
    out = []
    for text in text_list or []:
        for token in snap.squad_tokens(text):
            out.append(int(token) if token.isdigit() and int(token) in by_id else snap.find_player(elements, token)["id"])
    return out


def parse_args(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--team-id", type=int, required=True)
    ap.add_argument("--snapshot", help="A saved fpl_snapshot.py output to start from, instead of building one.")
    ap.add_argument("--squad", help="As in fpl_snapshot.py: the current 15 after mid-week transfers.")
    ap.add_argument("--bank", type=float, help="Current bank in £m. Overrides the estimate.")
    ap.add_argument("--free-transfers", type=int, help="Free transfers now. Overrides the estimate.")
    ap.add_argument("--horizon", type=int, default=HORIZON, help="Gameweeks to plan over (default 5).")
    ap.add_argument("--lock", action="append", help="Players who must be in the squad afterwards (keep or buy).")
    ap.add_argument("--ignore", action="append", help="Players never to bring in.")
    ap.add_argument("--availability", action="append", help=snap.AVAILABILITY_HELP)
    ap.add_argument("--max-transfers", type=int, help="Most transfers in one plan (default: free transfers + 1, "
                    "at least 2, at most 5).")
    ap.add_argument("--plans", type=int, default=3, help="Plans to show besides roll (default 3).")
    ap.add_argument("--roll-rule", choices=ROLL_RULES, help=f"How to choose between moving now and rolling "
                    f"(default {ROLL_RULE}; see ROLL_RULE).")
    ap.add_argument("--data-dir", help="Read saved JSON instead of the live API.")
    ap.add_argument("--now", help="Override the current time (ISO 8601), for testing.")
    return ap.parse_args(argv)


def solve(args, src):
    if args.snapshot:
        with open(args.snapshot, encoding="utf-8") as f:
            snapshot = json.load(f)
    else:
        snap_args = ["--team-id", str(args.team_id)]
        for flag in ("squad", "bank", "data_dir", "now"):
            if getattr(args, flag) is not None:
                snap_args += [f"--{flag.replace('_', '-')}", str(getattr(args, flag))]
        for text in args.availability or []:
            snap_args += ["--availability", text]
        snapshot = snap.build_snapshot(snap.parse_args(snap_args), src)
    if snapshot.get("season_over"):
        raise SystemExit("The season is over.")
    boot = src.get("bootstrap-static/")
    fixtures = src.get("fixtures/")
    elements = boot["elements"]
    by_id = {e["id"]: e for e in elements}
    next_gw = snapshot["next_gameweek"]
    final_gw = max(ev["id"] for ev in boot["events"])
    settings = boot.get("game_settings", {})
    extra = settings.get("max_extra_free_transfers")
    cap = extra + 1 if extra is not None else snap.DEFAULT_MAX_FREE_TRANSFERS
    warnings = []
    if args.horizon < 1:
        raise SystemExit("--horizon must be at least 1.")
    if args.horizon == 1:
        warnings.append("Horizon is 1 gameweek. One gameweek's points are mostly luck once a player is on the "
                        "pitch (the backtest ranks them barely better than chance), so a 1-week plan mainly "
                        "reflects minutes. Prefer the default of 5.")

    overrides = {o["id"]: {int(gw): pct for gw, pct in o["pct_by_gw"].items()}
                 for o in snapshot.get("availability_overrides") or []}
    overrides.update(snap.parse_availability(args.availability, elements, by_id))
    project = snap.Projections(src, boot, fixtures, [], next_gw, final_gw, args.data_dir,
                               weeks=args.horizon, overrides=overrides)
    if project.projector is None:
        raise SystemExit("The solver needs the model's projections, and past gameweeks couldn't be read.")
    weeks = project.weeks
    if len(weeks) < args.horizon:
        warnings.append(f"Only {len(weeks)} gameweeks are left, so the horizon is GW{weeks[0]}-{weeks[-1]}.")

    squad = [r["id"] for r in snapshot["squad"]]
    selling = {}
    for r in snapshot["squad"]:
        if r.get("selling_price") is None:
            warnings.append(f"No selling price for {r['name']}: using today's price.")
            selling[r["id"]] = by_id[r["id"]]["now_cost"]
        else:
            selling[r["id"]] = round(r["selling_price"] * 10)
    if snapshot.get("bank") is None and args.bank is None:
        raise SystemExit("The bank is unknown. Pass --bank.")
    bank = round((args.bank if args.bank is not None else snapshot["bank"]) * 10)
    free = args.free_transfers if args.free_transfers is not None else snapshot.get("free_transfers_estimate")

    locked = set(names(args.lock, elements, by_id))
    ignored = set(names(args.ignore, elements, by_id))
    must_buy = locked - set(squad)
    pool = []
    for pos in snap.POS.values():
        options = [e["id"] for e in elements if snap.POS[e["element_type"]] == pos and e["id"] not in squad
                   and e["id"] not in ignored and e.get("status") != "u" and e.get("can_select", True)]
        options.sort(key=lambda p: -project(p)["total"])
        pool += [p for p in options[:POOL] if project(p)["total"] > 0]
    pool += [p for p in must_buy if p not in pool]
    points = {pid: project(pid)["by_gw"] for pid in set(squad) | set(pool)}

    team = Team(squad, bank, selling, by_id, points, formation_limits(boot),
                settings.get("squad_team_limit", snap.DEFAULT_CLUB_LIMIT))
    default_max = min(5, max(2, (free or 1) + 1))
    max_transfers = args.max_transfers or max(default_max, len(must_buy))
    found = search(team, pool, max_transfers, locked & set(squad), must_buy)

    scored = []
    for (outs, ins), weekly in found.items():
        row = score(team, outs, ins, weekly, free)
        row.update(outs=outs, ins=ins, weekly=weekly)
        scored.append(row)
    scored.sort(key=lambda r: (-r["adjusted_gain"], -r["raw_gain"], len(r["ins"])))
    # The best plan for each set of players sold, so the plans shown are real alternatives.
    distinct, seen = [], set()
    for row in scored:
        if row["outs"] not in seen:
            seen.add(row["outs"])
            distinct.append(row)
    choice, why = recommend(distinct, free, cap)
    keep = locked & set(squad)
    waiting = then_next(team, pool, (), (), None if free is None else min(cap, free + 1), 0, keep, must_buy)
    moving = None
    if choice is not None:
        best = distinct[choice]
        moving = then_next(team, pool, best["outs"], best["ins"],
                           None if free is None else min(cap, max(free - len(best["ins"]), 0) + 1),
                           best["hits"], keep, must_buy)
    # The move is worth making (recommend said so). Now or next week? Both paths use next
    # week's free transfers. With the most transfers already banked, rolling wastes one, so
    # the comparison doesn't apply.
    rule = args.roll_rule or ROLL_RULE
    # The plan the first question picked (worth making), or the best one when none is.
    considered = distinct[choice] if choice is not None else (distinct[0] if distinct else None)
    waiting_costs = None
    if moving and waiting:
        waiting_costs = round(moving["adjusted_gain"] - waiting["adjusted_gain"], 1)
    if waiting_costs is not None and (free is None or free < cap):
        needed = NOISE_FLOOR if rule == "floor_on_gap" else TIMING_TIE
        if (waiting_costs < needed) if rule == "floor_on_gap" else (waiting_costs <= needed):
            why = (f"Roll: the best plan is worth making ({distinct[choice]['adjusted_gain']} adjusted), but "
                   f"moving now and then using next week's free transfers scores {moving['adjusted_gain']}, "
                   f"against {waiting['adjusted_gain']} for rolling and moving next week. Waiting costs "
                   f"{waiting_costs}, within the {needed} this rule ({rule}) asks for, so roll.")
            choice = None
        else:
            why += (f" Moving now beats rolling and moving next week by {waiting_costs} adjusted "
                    f"({moving['adjusted_gain']} against {waiting['adjusted_gain']}).")
    after_fall = {r["id"]: round(r["selling_price_after_fall"] * 10) for r in snapshot["squad"]
                  if r.get("selling_price_after_fall") is not None}
    shown = distinct[:args.plans]
    if choice is not None and choice >= args.plans:
        shown.append(distinct[choice])

    def money(tenths):
        return round(tenths / 10, 1)

    def describe(row):
        outs, ins = row["outs"], row["ins"]
        pairs = []
        for pos in snap.POS.values():
            o = [p for p in outs if team.pos(p) == pos]
            i = [p for p in ins if team.pos(p) == pos]
            for a, b in zip(o, i):
                parts = drivers(project.factors(a), project.factors(b))
                move = {"out": by_id[a]["web_name"], "in": by_id[b]["web_name"], "pos": pos,
                        "selling_price": money(selling[a]), "price": money(by_id[b]["now_cost"]),
                        "projected_out": project(a)["total"], "projected_in": project(b)["total"],
                        "gain_drivers": parts, "main_driver": max(parts, key=lambda k: abs(parts[k]))}
                flagged = [f"{by_id[p]['web_name']} ({project(p)['availability']})"
                           for p in (a, b) if project(p).get("availability")]
                if flagged:
                    move["minutes_include"] = flagged
                pairs.append(move)
        spent = sum(by_id[p]["now_cost"] for p in ins) - sum(selling[p] for p in outs)
        next_free = None if free is None else min(cap, max(free - len(ins), 0) + 1)
        return {"transfers": pairs, "hits": row["hits"], "bank_after": money(bank - spent),
                "free_transfers_next_gw": next_free,
                "xi_points_by_gw": [round(x, 1) for x in row["weekly"]],
                "points_gain": row["points_gain"], "raw_gain": row["raw_gain"],
                "adjusted_gain": row["adjusted_gain"],
                "rule_checks": checks(src, team, outs, ins, snapshot["squad"], next_gw - 1) or None}

    roll = {"transfers": [], "hits": 0, "bank_after": money(bank),
            "free_transfers_next_gw": None if free is None else min(cap, free + 1),
            "xi_points_by_gw": [round(x, 1) for x in team.base], "points_gain": 0.0, "raw_gain": 0.0,
            "adjusted_gain": 0.0}
    if free is not None and free >= cap:
        roll["note"] = f"{cap} transfers are banked, the most allowed: rolling wastes one."
    plans = [describe(r) for r in shown]

    def describe_next(row, plan=None):
        """A two-step row: the plan now (or roll), then next week's free transfers."""
        if row is None:
            return None
        return {"now": "roll" if plan is None else plan,
                "next_gw": weeks[1], "free_transfers_then": row["free_next"],
                "next_gw_transfers": [{"out": by_id[a]["web_name"], "in": by_id[b]["web_name"],
                                       "projected_out": project(a)["total"], "projected_in": project(b)["total"]}
                                      for pos in snap.POS.values()
                                      for a, b in zip([p for p in row["outs"] if team.pos(p) == pos],
                                                      [p for p in row["ins"] if team.pos(p) == pos])],
                "xi_points_by_gw": [round(x, 1) for x in row["weekly"]], "hits": row["hits"],
                "points_gain": row["points_gain"], "raw_gain": row["raw_gain"],
                "adjusted_gain": row["adjusted_gain"]}

    best_index = None
    if moving is not None:
        if best not in shown:
            shown.append(best)
            plans.append(describe(best))
        best_index = shown.index(best) + 1
    two_step = {"roll_then_next_gw": describe_next(waiting),
                "plan_then_next_gw": describe_next(moving, best_index),
                "note": "Each row is a choice now followed by the best free transfers next gameweek, over "
                        "the same gameweeks, so rolling gets credit for the extra free transfer and moving "
                        "for the one it leaves. Both assume today's prices and projections."}
    if free is not None and free >= cap:
        two_step["at_cap"] = (f"{cap} free transfers are banked, the most allowed. Rolling adds none, so both "
                              f"paths have {cap} next gameweek: rolling has no extra value and isn't compared.")
    two_step["price_watch"] = price_watch(waiting, by_id, selling, after_fall, bank, money)
    recommended = "roll" if choice is None else shown.index(distinct[choice]) + 1
    return {
        "team_id": args.team_id,
        "gameweeks": weeks,
        "free_transfers": free,
        "bank": money(bank),
        "squad_source": snapshot.get("squad_source"),
        "recommendation": {
            "plan": recommended, "why": why, "roll_rule": rule,
            # What the brief's own gate needs: what the best plan is worth, what waiting a
            # week costs, and what drives the gain (each plan's transfers carry main_driver).
            "plan_adjusted_gain": considered["adjusted_gain"] if considered else None,
            "waiting_a_week_costs": waiting_costs,
        },
        "roll": roll,
        "two_step": two_step,
        "plans": plans,
        "plans_considered": len(found),
        "locked": [by_id[p]["web_name"] for p in sorted(locked)] or None,
        "ignored": [by_id[p]["web_name"] for p in sorted(ignored)] or None,
        "availability_overrides": [{"player": by_id[p]["web_name"], "pct_by_gw": {str(g): v for g, v in sorted(w.items())}}
                                   for p, w in overrides.items()] or None,
        "adjustment": {"factor": ADJUSTMENT, "noise_floor": NOISE_FLOOR, "hit_margin_per_hit": HIT_MARGIN,
                       "source": "fpl_backtest.py pair_test: what a projected gain was worth in past gameweeks."},
        "warnings": warnings or None,
        "key": ("Plans are transfers made now, scored by the best valid XI each gameweek over the horizon, "
                "without a captain. two_step compares rolling with the best plan fairly: each followed by "
                "the best free transfers next gameweek, over the same gameweeks. points_gain is projected "
                "XI points over doing nothing; raw_gain takes off "
                "4 per hit; adjusted_gain scales points_gain by the adjustment factor first, because "
                "projected gains have run high. recommendation.plan is 'roll' or a plan number. These "
                "are proposals: SKILL.md's rules decide, and rule_checks lists what they'd flag. "
                "Estimates, not forecasts."),
    }


def main(argv=None):
    args = parse_args(argv)
    try:
        out = solve(args, snap.Source(args.data_dir))
    except snap.FetchError as e:
        raise SystemExit(str(e)) from None
    for warning in out["warnings"] or []:
        print(f"Warning: {warning}", file=sys.stderr)
    json.dump(out, sys.stdout, ensure_ascii=False, indent=1)
    print()


if __name__ == "__main__":
    main()
