#!/usr/bin/env python3
"""Render the gameweek brief as one consistent, phone-first HTML page.

The agent decides; this script designs. The agent writes its decisions to a small JSON
file (see SKILL.md, "Write the brief"), and the numbers (fixtures, form, xGI, the last
gameweek) come from the fpl_snapshot.py output, so they are never retyped by hand.

    python3 scripts/render_brief.py --snapshot /tmp/snap.json --brief /tmp/brief.json --out /tmp/brief.html \
        [--solve /tmp/solve.json] [--elite /tmp/elite.json] [--outcomes /tmp/outcomes.json]

The page answers "what do I do" first, then shows the team, the transfer working, a line
each for chips and top managers, last week and the sources. A section with nothing to
say is left out.

Standard library only. Anything the brief names that isn't in the snapshot is shown
as "not in data" rather than invented.
"""

import argparse
import html
import json
import re
import sys

import fpl_snapshot

CONF = {"strong": ("Strong", 3), "lean": ("Lean", 2), "coin flip": ("Coin flip", 1)}
VERDICT_CHIP = [("unlucky", "Unlucky", "luck"), ("poor form", "Poor form", "poor"),
                ("running hot", "Running hot", "hot"), ("in line", "In line", "even"),
                ("too few", "Few minutes", "even"), ("not judged", "", "")]
POS_ORDER = ["GK", "DEF", "MID", "FWD"]


def esc(v):
    return html.escape("" if v is None else str(v))


def fixture_parts(text):
    """'GW12: ARS (A) 5' -> ('ARS (A)', 5). Blank gameweeks and odd strings pass through."""
    m = re.match(r"GW\d+:\s*(.*?)\s+(\d)$", text or "")
    return (m.group(1), int(m.group(2))) if m else ((text or "").split(": ", 1)[-1], None)


def verdict_chip(verdict):
    v = (verdict or "").lower()
    for key, label, cls in VERDICT_CHIP:
        if v.startswith(key):
            return f'<span class="chip {cls}">{esc(label)}</span>' if label else ""
    return ""


def conf_badge(level):
    label, n = CONF.get((level or "").lower(), ("", 0))
    if not label:
        return ""
    dots = "".join(f'<i class="{"on" if i < n else ""}"></i>' for i in range(3))
    return f'<span class="conf" title="Confidence: {esc(label)}"><span class="dots" aria-hidden="true">{dots}</span>{esc(label)}</span>'


class Players:
    """Look players up by name across the squad and the transfer candidates."""

    def __init__(self, snap):
        self.rows = list(snap.get("squad") or [])
        for group in (snap.get("candidates") or {}).values():
            self.rows += group or []

    def get(self, name):
        n = (name or "").strip().lower()
        for r in self.rows:
            if r.get("name", "").lower() == n:
                return r
        for r in self.rows:
            if n and n in r.get("name", "").lower():
                return r
        return None


def token(p, name, role, flagged):
    if not p:
        return (f'<div class="tok missing"><span class="shirt">?</span><b>{esc(name)}</b>'
                f'<small>not in data</small></div>')
    fx, fdr = fixture_parts((p.get("fixtures") or [""])[0])
    badge = '<span class="arm">C</span>' if role == "C" else '<span class="arm v">V</span>' if role == "V" else ""
    flag = '<span class="flagdot" title="Flagged in this brief"></span>' if flagged else ""
    return (f'<div class="tok">{badge}{flag}<span class="shirt">{esc(p.get("club"))}</span>'
            f'<b>{esc(p.get("name"))}</b><small><span class="fdr f{fdr or 0}">{esc(fdr or "–")}</span> {esc(fx)}</small>'
            + (f'<small class="fm">form {esc(p.get("form"))}</small>' if p.get("form") is not None else "") + '</div>')


REASONS = {"red flag", "poor form", "clearly better"}


def check_transfers(snap, brief):
    """The transfer rules in SKILL.md, as checks. Returns a list of problems (empty = fine).

    A move needs a named reason; it mustn't buy a player running hot or sell an unlucky one
    unless the reason is a red flag (an injury or suspension outranks form)."""
    players = Players(snap)
    problems = []
    moves = [(players.get(t.get("out")), players.get(t.get("in"))) for t in brief.get("transfers") or []]
    known = [(o, i) for o, i in moves if o and i]
    overlap = {row["name"]: mates for row, mates in fpl_snapshot.club_overlap(
        snap.get("squad") or [], [o for o, _ in known], [i for _, i in known])}
    for t in brief.get("transfers") or []:
        label = f'{t.get("out")} → {t.get("in")}'
        reason = (t.get("reason") or "").lower()
        if reason not in REASONS:
            problems.append(f"{label}: no reason from the rules (red flag, poor form, clearly better).")
            continue
        incoming = players.get(t.get("in")) or {}
        # Only a move that adds a player from a club, or a second one to a line, needs a reason;
        # swapping one teammate for another doesn't.
        mates = overlap.get(incoming.get("name"), [])
        if mates and not (t.get("same_club") or "").strip():
            problems.append(f"{label}: {t.get('in')} shares {incoming.get('club')}'s fixtures with "
                            f"{', '.join(mates)}, already in the squad. Say why both (same_club) "
                            "or pick another.")
        if reason == "red flag":
            continue
        if "recent" in incoming and incoming["recent"] is None:
            problems.append(f"{label}: no recent-match data for {t.get('in')}, so it can't be "
                            "checked for returns running ahead of chances.")
        verdict = lambda name: (((players.get(name) or {}).get("recent") or {}).get("underlying_last_4") or {}).get("verdict") or ""
        if verdict(t.get("in")).startswith("running hot"):
            problems.append(f"{label}: buys a player whose returns run ahead of his chances.")
        if verdict(t.get("out")).startswith("unlucky"):
            problems.append(f"{label}: sells a player who has the chances but not the returns.")
    return problems


TAGS = {"i": "Injured", "s": "Suspended", "u": "Unavailable", "n": "Unavailable"}
FORM_TAGS = [("unlucky", "Unlucky", "luck"), ("running hot", "Running hot", "hot"), ("poor form", "Poor form", "poor")]
CHIP_NEAR = 6  # show the chip plan when the chip deadline is this many gameweeks away or fewer
DRIVER_NAMES = {"minutes": "minutes", "points_per_match": "points a match", "fixtures": "fixtures"}


def form_exception(p):
    """('Unlucky', 'luck') for an attacker whose returns and chances disagree, else None."""
    if not p or p.get("pos") not in ("MID", "FWD"):
        return None
    verdict = (((p.get("recent") or {}).get("underlying_last_4") or {}).get("verdict") or "").lower()
    return next(((label, cls) for key, label, cls in FORM_TAGS if verdict.startswith(key)), None)


def status_tag(p):
    if not p:
        return None
    status = p.get("status")
    if status == "d":
        chance = p.get("chance_of_playing")
        return f"{chance}%" if chance is not None else "Doubtful"
    return TAGS.get(status)


def tagged(token_html, tag, cls=""):
    if not tag:
        return token_html
    return token_html[:-len("</div>")] + f'<span class="tag {esc(cls)}">{esc(tag)}</span></div>'


def solver_plan(solve, ins):
    """(index, plan) of the solver plan that buys exactly these players, or (None, None)."""
    for i, plan in enumerate((solve or {}).get("plans") or []):
        if sorted(m["in"] for m in plan["transfers"]) == sorted(ins):
            return i, plan
    return None, None


def check_captain(snap, brief):
    """The captain rule in SKILL.md: the armband stays on the snapshot's captain_default
    unless the case for someone else is rated strong and its reason is named (over_default).
    Returns a list of problems (empty = fine). Older snapshots have no default: no check."""
    default = (snap.get("captain_default") or {}).get("name")
    cap = brief.get("captain") or {}
    name = (cap.get("name") or "").strip()
    if not default or not name:
        return []
    players = Players(snap)
    if name.lower() == default.lower() or players.get(name) is players.get(default) is not None:
        return []
    problems = []
    if (cap.get("confidence") or "").lower() != "strong":
        problems.append(f"Captain {name} over the default, {default}, is rated "
                        f"{cap.get('confidence') or 'without a confidence'}. Keep {default} and show "
                        f"{name} as the alternative, unless the case is strong.")
    if not (cap.get("over_default") or "").strip():
        problems.append(f"Captain {name} isn't the default, {default}: name the reason in over_default.")
    return problems


def check_rules(snap, brief):
    """Every rule check: transfers, then the captain."""
    return check_transfers(snap, brief) + check_captain(snap, brief)


def render(snap, brief, solve=None, elite=None, outcomes=None):
    players = Players(snap)
    team = snap.get("team") or {}
    gw = snap.get("next_gameweek")
    cap = (brief.get("captain") or {}).get("name", "").lower()
    vice = (brief.get("vice") or {}).get("name", "").lower()
    moves = brief.get("transfers") or []
    rolling = bool(brief.get("roll"))
    rec = (solve or {}).get("recommendation") or {}
    out = []
    a = out.append

    # ---- Header: deadline, then points and rank, then bank and free transfers ----
    a('<header class="top"><div class="wrap">')
    a(f'<p class="eyebrow">{esc(team.get("name"))} · Gameweek {esc(gw)}</p>')
    a(f'<h1>{esc(brief.get("deadline_local") or snap.get("deadline_utc"))}</h1>')
    lines = [[(team.get("overall_points"), "pts"),
              (f'{team["overall_rank"]:,}' if team.get("overall_rank") else None, "rank")],
             [(f'£{snap["bank"]:.1f}m' if snap.get("bank") is not None else None, "bank"),
              (snap.get("free_transfers_estimate"),
               "free transfer (est.)" if snap.get("free_transfers_estimate") == 1 else "free transfers (est.)")]]
    for stats in lines:
        if any(v is not None for v, _ in stats):
            a('<p class="statline">' + "".join(f'<span><b>{esc(v)}</b> {esc(lab)}</span>' for v, lab in stats if v is not None) + "</p>")
    if brief.get("written_note"):
        a(f'<p class="meta">{esc(brief["written_note"])}</p>')
    a("</div></header>")
    a('<main class="wrap">')

    # ---- What to do: one row per decision, each with a confidence and one line ----
    a('<section class="moves" aria-labelledby="h-moves"><h2 id="h-moves">What to do</h2>')
    a('<ol class="decisions">')
    if rolling:
        a(f'<li><span class="k">Transfer</span><span class="v"><b>Roll</b><span class="why">{esc(brief["roll"])}</span></span>'
          f'{conf_badge(brief.get("roll_confidence"))}</li>')
    elif moves:
        what = " · ".join(f'<b>{esc(t.get("out"))}</b> <span class="arrow">→</span> <b>{esc(t.get("in"))}</b>' for t in moves)
        why = brief.get("transfer_line") or moves[0].get("why")
        a(f'<li><span class="k">Transfer</span><span class="v">{what}'
          + (f'<span class="why">{esc(why)}</span>' if why else "") + f'</span>{conf_badge(moves[0].get("confidence"))}</li>')
    for key, label in (("captain", "Captain"), ("vice", "Vice"), ("chip", "Chip")):
        c = brief.get(key) or {}
        name = c.get("name") or c.get("call")
        if name:
            a(f'<li><span class="k">{label}</span><span class="v"><b>{esc(name)}</b>'
              + (f'<span class="why">{esc(c.get("why"))}</span>' if c.get("why") else "")
              + (f'<span class="why">Over the default, {esc((snap.get("captain_default") or {}).get("name"))}: '
                 f'{esc(c["over_default"])}</span>' if key == "captain" and c.get("over_default") else "")
              + f'</span>{conf_badge(c.get("confidence"))}</li>')
    a("</ol></section>")

    # ---- Your team: the pitch, with flags and form exceptions on the players ----
    flags = {(f.get("name") or "").lower(): f for f in brief.get("flags") or []}
    incoming = {(t.get("in") or "").lower() for t in moves}

    def tag_for(name, p):
        f = flags.get(name.lower())
        if f:
            return f.get("short") or status_tag(p) or "Flag", ""
        if name.lower() in incoming:
            return "In", "in"
        if status_tag(p):
            return status_tag(p), ""
        return form_exception(p) or (None, "")

    xi = brief.get("xi") or []
    if xi:
        rows = {k: [] for k in POS_ORDER}
        missing = []
        for name in xi:
            p = players.get(name)
            (rows[p["pos"]] if p and p.get("pos") in rows else missing).append((name, p))
        a('<section aria-labelledby="h-xi"><h2 id="h-xi">Your team'
          + (f' <span class="sub">{esc(brief.get("formation"))}</span>' if brief.get("formation") else "") + "</h2>")
        a('<div class="pitch" role="list" aria-label="Starting eleven by position">')
        for pos in reversed(POS_ORDER):
            if rows[pos]:
                a(f'<div class="line" role="listitem" aria-label="{pos}">')
                for name, p in rows[pos]:
                    role = "C" if name.lower() == cap else "V" if name.lower() == vice else ""
                    a(tagged(token(p, name, role, name.lower() in flags), *tag_for(name, p)))
                a("</div>")
        if missing:
            a('<div class="line">' + "".join(token(None, n, "", False) for n, _ in missing) + "</div>")
        a("</div>")
        bench = brief.get("bench") or []
        if bench:
            def bench_chip(i, n):
                p = players.get(n)
                fx, fdr = fixture_parts(((p or {}).get("fixtures") or [""])[0])
                extra = (f' <span class="fdr f{fdr or 0}">{esc(fdr or "–")}</span> <span class="small">{esc(fx)}</span>' if p else "")
                tag, cls = tag_for(n, p)
                extra += f' <span class="tag {esc(cls)}">{esc(tag)}</span>' if tag else ""
                return f'<span class="bt"><i>{i}</i>{esc(n)}{extra}</span>'
            a('<div class="bench"><span class="k">Bench</span>' + "".join(
                bench_chip(i, n) for i, n in enumerate(bench, 1)) + "</div>")
        notes = [f'<b>{esc(f.get("name"))}</b> {esc(f.get("text"))}' for f in brief.get("flags") or [] if f.get("text")]
        if brief.get("xi_note"):
            notes.append(esc(brief["xi_note"]))
        if notes:
            a('<p class="small">' + " ".join(notes) + "</p>")
        a("</section>")
    elif brief.get("flags"):
        a('<section aria-labelledby="h-flags"><h2 id="h-flags">Squad flags</h2><ul class="rows flags">'
          + "".join(f'<li><b>{esc(f.get("name"))}</b> {esc(f.get("text"))}</li>' for f in brief["flags"]) + "</ul></section>")

    # ---- Transfers: the call with its numbers, the paths, then form and price ----
    steps = (solve or {}).get("two_step") or {}
    form_notes = []
    seen = set()
    for name in list(xi) + list(brief.get("bench") or []):
        p = players.get(name)
        exc = form_exception(p)
        if exc and p["name"] not in seen:
            seen.add(p["name"])
            u = p["recent"]["underlying_last_4"]
            form_notes.append(f'{p["name"]} {exc[0].lower()} ({u.get("xgi") or 0:.1f} xGI, '
                              f'{u.get("goals_assists") or 0} goals and assists)')
    price_lines = [f'{pw.get("name")}: {pw.get("text")}' if isinstance(pw, dict) else str(pw)
                   for pw in brief.get("price_watch") or []]
    if not price_lines and steps.get("price_watch"):
        price_lines = [steps["price_watch"]]
    side = []
    if form_notes:
        side.append(("Form", "Last 4, returns against chances: " + "; ".join(form_notes) + ". Everyone else is in line."))
    side += [("Price", t) for t in price_lines]
    if moves or steps or side or brief.get("transfer_note"):
        a(f'<section aria-labelledby="h-tr"><h2 id="h-tr">{"Optional move" if rolling else "Transfers"}</h2>')
        idx, plan = solver_plan(solve, [t.get("in") for t in moves]) if moves else (None, None)
        for t in moves:
            p = players.get(t.get("in"))
            fx = " · ".join("{} {}".format(*fixture_parts(f)) for f in (p or {}).get("fixtures", [])[:3])
            a(f'<article class="card"><p class="ct"><b>{esc(t.get("out"))}</b> → <b>{esc(t.get("in"))}</b>'
              + (f' <span class="chip even">{esc(t["reason"])}</span>' if t.get("reason") else "")
              + (f' <span class="small">£{p["price"]:.1f}m · {esc(p["club"])}</span>' if p else "") + f'{conf_badge(t.get("confidence"))}</p>'
              + (f'<p>{esc(t.get("why"))}</p>' if t.get("why") else ""))
            move = next((m for m in (plan or {}).get("transfers", []) if m["in"] == t.get("in")), None)
            if move:
                parts = sorted(move["gain_drivers"].items(), key=lambda kv: -abs(kv[1]))
                a('<p class="nums"><span>Gain from ' + ", ".join(
                    f'{DRIVER_NAMES.get(k, k)} <b>{v:+.1f}</b>' for k, v in parts) + "</span></p>")
            a((f'<p class="small">Next: {esc(fx)}</p>' if fx else "")
              + (f'<p class="small">{esc(t["bank_math"])}</p>' if t.get("bank_math") else
                 f'<p class="small">Bank £{float(t["bank_after"]):.1f}m after</p>' if t.get("bank_after") is not None else "")
              + "</article>")
        if plan:
            nums = [f'Adjusted gain <b>{plan["adjusted_gain"]:+.1f}</b> over {len((solve or {}).get("gameweeks") or []) or 5} GWs']
            if idx is not None and rec.get("plan") == idx + 1 and rec.get("waiting_a_week_costs") is not None:
                nums.append(f'Waiting a week costs <b>{rec["waiting_a_week_costs"]:.1f}</b>')
            sizes = rec.get("best_by_size") or {}
            fewer = sizes.get(str(len(moves) - 1))
            if len(moves) > 1 and fewer is not None:
                nums.append(f'Transfer {len(moves)} adds <b>{plan["adjusted_gain"] - fewer:+.1f}</b> over the best '
                            f'{len(moves) - 1}-transfer plan')
            a('<p class="nums">' + "".join(f"<span>{n}</span>" for n in nums) + "</p>")

        def names(ms):
            return ", ".join(f'{m["out"]} → {m["in"]}' for m in ms) or "nothing"
        paths = []
        if steps.get("plan_then_next_gw"):
            now = steps["plan_then_next_gw"]
            paths.append((f'Move now, then {names(now["next_gw_transfers"])} next week', now["adjusted_gain"], rec.get("plan") not in (None, "roll")))
        if steps.get("roll_then_next_gw"):
            roll = steps["roll_then_next_gw"]
            paths.append((f'Roll, then {names(roll["next_gw_transfers"])} next week', roll["adjusted_gain"], rec.get("plan") == "roll"))
        if paths:
            a(f'<p class="small">Adjusted points over the same {len((solve or {}).get("gameweeks") or []) or 5} gameweeks:</p><ul class="alts">')
            for label, pts, chosen in paths:
                a(f'<li class="{"chosen" if chosen else ""}"><span>{esc(label)}</span><span class="pts">{pts:+.1f}</span></li>')
            a("</ul>")
        if brief.get("transfer_note"):
            a(f'<p class="small">{esc(brief["transfer_note"])}</p>')
        if side:
            a('<ul class="lines">' + "".join(f'<li><span class="k">{esc(k)}</span>{esc(v)}</li>' for k, v in side) + "</ul>")
        a("</section>")

    # ---- Also this week: chips and top managers, a line each (the chip plan when it's due) ----
    cp = snap.get("chip_plan") or {}
    left = cp.get("chips_left") or []
    weeks = cp.get("weeks") or []
    planned = brief.get("chip_plan") or []
    chip_call = ((brief.get("chip") or {}).get("call") or "").strip().lower()
    soon = any(isinstance(c.get("gw"), int) and gw is not None and c["gw"] <= gw + 1 for c in planned) \
        or chip_call not in ("", "hold", "none", "no chip")
    near = bool(left and weeks and gw is not None and weeks[-1]["gw"] - gw + 1 <= CHIP_NEAR)
    extra = []
    if brief.get("chip_line") and not (left and weeks and (soon or near)):
        extra.append(("Chips", brief["chip_line"]))
    elif left and not weeks and not brief.get("chip_line"):
        extra.append(("Chips", f'{", ".join(left)} left.'))
    if elite and elite.get("highlights"):
        extra.append((f'Top {elite.get("managers") or ""}'.strip(),
                      " ".join(elite["highlights"]) + " Information, not a reason to move."))
    if brief.get("leagues"):
        extra += [("Leagues", line) for line in brief["leagues"]]
    show_plan = bool(left and weeks and (soon or near))
    if show_plan or extra:
        a('<section aria-labelledby="h-also"><h2 id="h-also">Also this week</h2>')
        if show_plan:
            by_gw = {}
            for c in planned:
                by_gw.setdefault(c.get("gw"), []).append(c.get("chip"))
            a(f'<p class="small"><b>Chip plan</b> · {esc(cp.get("window"))} · {esc(", ".join(left))} left</p>')
            a('<div class="strip-wrap"><ol class="strip" aria-label="Gameweeks to the chip deadline">')
            for w in weeks:
                f = w.get("xi_avg_fdr")
                band = 0 if f is None else 2 if f < 2.75 else 3 if f < 3.25 else 4
                marks = f'<span class="mk d" title="Doubles: {esc(", ".join(w["double"]))}">D</span>' if w.get("double") else ""
                marks += f'<span class="mk b" title="Blanks: {esc(", ".join(w["blank"]))}">B</span>' if w.get("blank") else ""
                chips_here = "".join(f'<span class="cp">{esc(c)}</span>' for c in by_gw.get(w["gw"], []))
                a(f'<li class="wk{" has" if chips_here else ""}"><span class="gwn">GW{esc(w["gw"])}</span>'
                  f'<span class="ease f{band}" title="Starting XI average difficulty">{esc(f if f is not None else "–")}</span>'
                  f'<span class="games">{esc(w.get("xi_games"))}+{esc(w.get("bench_games"))} games</span>{marks}{chips_here}</li>')
            a("</ol></div>")
            warn = []
            if len(left) > len(weeks):
                warn.append(f"{len(left)} chips left and {len(weeks)} gameweeks to the deadline: only one chip "
                            f"can be played a gameweek, so {len(left) - len(weeks)} will expire unused.")
            unplanned = [c for c in left if c.lower() not in {(p.get("chip") or "").lower() for p in planned}]
            if near and unplanned:
                warn.append(f"No week chosen yet for {', '.join(unplanned)}.")
            for w in warn:
                a(f'<p class="warn">{esc(w)}</p>')
            if planned:
                a('<ul class="lines">' + "".join(
                    f'<li><span class="k">GW{esc(c.get("gw"))}</span><b>{esc(c.get("chip"))}</b>'
                    + (f' · {esc(c.get("on"))}' if c.get("on") else "") + (f'. {esc(c.get("why"))}' if c.get("why") else "")
                    + f' {conf_badge(c.get("confidence"))}</li>' for c in planned) + "</ul>")
            if cp.get("unscheduled_fixtures"):
                a('<p class="small">Unscheduled fixtures (likely future doubles): ' + esc(", ".join(f"{k} {v}" for k, v in cp["unscheduled_fixtures"].items())) + "</p>")
        if extra:
            a('<ul class="lines">' + "".join(f'<li><span class="k">{esc(k)}</span>{esc(v)}</li>' for k, v in extra) + "</ul>")
        a("</section>")

    # ---- Last week: one line, then the outcomes strip ----
    review = snap.get("last_gw_review") or {}
    last_line = brief.get("last_gw_line")
    if not last_line and review.get("captain"):
        c = review["captain"]
        blanks = [b["name"] for b in review.get("blanks") or [] if b.get("name") != c.get("name")]
        last_line = (f'GW{review.get("gw")}: captain {c.get("name")} {c.get("points")} pts'
                     + (f', {c["xgi"]:.2f} xGI' if c.get("xgi") is not None else "") + "."
                     + (f' Blanks: {", ".join(blanks)}.' if blanks else ""))
    strip = (outcomes or {}).get("strip")
    if last_line or strip:
        a('<section aria-labelledby="h-last"><h2 id="h-last">Last week</h2>')
        if last_line:
            a(f"<p>{esc(last_line)}</p>")
        if strip:
            a(f'<p class="strip1">{esc(strip)}</p>')
        a("</section>")

    # ---- Confidence and sources, compact ----
    a('<section class="foot" aria-labelledby="h-src"><h2 id="h-src">Confidence and sources</h2>')
    if brief.get("confidence_note"):
        a(f"<p>{esc(brief['confidence_note'])}</p>")
    for problem in check_rules(snap, brief):
        a(f'<p class="small"><b>Rule check:</b> {esc(problem)}</p>')
    gaps = list(snap.get("data_gaps") or [])
    if gaps:
        a('<p class="small">Data gaps: ' + esc(" ".join(gaps)) + "</p>")
    srcs = brief.get("sources") or []
    if srcs:
        items = []
        for s in srcs:
            label = esc(s.get("label"))
            url = s.get("url") or ""
            if url.startswith("https://"):
                label = f'<a href="{esc(url)}" target="_blank" rel="noopener">{label}</a>'
            items.append(label + (f' ({esc(s.get("date"))})' if s.get("date") else ""))
        a('<p class="small src">Sources: ' + " · ".join(items) + "</p>")
    a("</section>")
    a('<p class="end">Reply in a chat with what you want to go with, and I\'ll help make the changes.</p>')
    a("</main>")

    title = f'{team.get("name") or "FPL"} GW{gw} Brief'
    return PAGE.replace("{{TITLE}}", esc(title)).replace("{{BODY}}", "\n".join(out))


PAGE = """<title>{{TITLE}}</title>
<meta name="claude:viewport-fit-sides" content="cover">
<link rel="preconnect" href="https://fonts.googleapis.com">
<link rel="stylesheet" href="https://fonts.googleapis.com/css2?family=Saira+Condensed:wght@600;700;800&family=Public+Sans:wght@400;500;600;700&family=IBM+Plex+Mono:wght@500&display=swap">
<style>
/* Layout: matchday programme. A floodlit header with the deadline, the decisions as one
   card, then the team on a chalk tactics board, the transfer working, one-line extras,
   last week and the sources. */
:root {
  --bg: #f3f4ef; --surface: #ffffff; --ink: #14201b; --muted: #5d6b64; --line: #dde2db;
  --night: #0f2a22; --night-ink: #eaf3ee; --night-muted: #a9c2b6;
  --accent: #157a55; --accent-soft: #dcefe6;
  --luck: #1d5fb8; --luck-soft: #e1ebf8; --poor: #b23a24; --poor-soft: #f8e3de; --hot: #9a6a00; --hot-soft: #f7edd2;
  --grass-1: #2f7d4f; --grass-2: #2a7247; --chalk: rgba(255,255,255,.55);
  --f1: #1f8a5b; --f2: #5cb87f; --f3: #c9ced0; --f4: #e0835e; --f5: #b23a24;
  --display: "Saira Condensed", "Arial Narrow", system-ui, sans-serif;
  --body: "Public Sans", system-ui, -apple-system, "Segoe UI", sans-serif;
  --mono: "IBM Plex Mono", ui-monospace, Menlo, monospace;
}
@media (prefers-color-scheme: dark) { :root:not([data-theme="light"]) {
  --bg: #0d1412; --surface: #16201c; --ink: #e5eee9; --muted: #98aaa1; --line: #26332d;
  --night: #0a1d17; --night-ink: #eaf3ee; --night-muted: #93b0a2;
  --accent: #4fc792; --accent-soft: #163428;
  --luck: #7fb0f2; --luck-soft: #17263c; --poor: #f09482; --poor-soft: #3a1c16; --hot: #e6c068; --hot-soft: #352a10;
  --grass-1: #23603d; --grass-2: #1f5737; --f3: #6e7a76; color-scheme: dark; } }
:root[data-theme="dark"] {
  --bg: #0d1412; --surface: #16201c; --ink: #e5eee9; --muted: #98aaa1; --line: #26332d;
  --night: #0a1d17; --night-ink: #eaf3ee; --night-muted: #93b0a2;
  --accent: #4fc792; --accent-soft: #163428;
  --luck: #7fb0f2; --luck-soft: #17263c; --poor: #f09482; --poor-soft: #3a1c16; --hot: #e6c068; --hot-soft: #352a10;
  --grass-1: #23603d; --grass-2: #1f5737; --f3: #6e7a76; color-scheme: dark; }
* { box-sizing: border-box; }
body { background: var(--bg); color: var(--ink); font: 15px/1.55 var(--body); }
.wrap { max-width: 680px; margin: 0 auto; padding-left: max(16px, env(safe-area-inset-left, 0px)); padding-right: max(16px, env(safe-area-inset-right, 0px)); }
main.wrap { display: grid; grid-template-columns: minmax(0, 1fr); gap: 30px; padding-block: 22px 48px; }
h1, h2 { font-family: var(--display); margin: 0; text-wrap: balance; }
h2 { font-size: 15px; font-weight: 700; letter-spacing: .12em; text-transform: uppercase; color: var(--muted); margin-bottom: 10px; display: flex; align-items: baseline; gap: 8px; }
h2 .sub { font: 500 12px var(--body); letter-spacing: 0; text-transform: none; }
p { margin: 0 0 8px; }
.small { font-size: 13px; color: var(--muted); }
a { color: var(--accent); }
section { min-width: 0; }

.top { background: var(--night); color: var(--night-ink); padding-block: 22px 52px;
  background-image: radial-gradient(120% 90% at 85% -20%, rgba(255,255,255,.10), transparent 60%); }
.eyebrow { font: 600 12px var(--body); letter-spacing: .1em; text-transform: uppercase; color: var(--night-muted); margin: 0 0 6px; }
.top h1 { font-size: clamp(30px, 8vw, 40px); font-weight: 800; line-height: 1.02; letter-spacing: -.01em; }
.statline { display: flex; flex-wrap: wrap; gap: 4px 16px; margin: 12px 0 0; font-size: 13.5px; color: var(--night-muted); }
.statline b { color: var(--night-ink); font-family: var(--mono); font-weight: 500; font-variant-numeric: tabular-nums; }
.meta { font-size: 12.5px; color: var(--night-muted); margin: 8px 0 0; }

.moves { background: var(--surface); border: 1px solid var(--line); border-radius: 14px; padding: 16px; margin-top: -34px; box-shadow: 0 10px 30px -18px rgba(0,0,0,.35); }
.headline { font-size: 17px; font-weight: 600; line-height: 1.4; margin-bottom: 12px; }
.decisions { list-style: none; margin: 0; padding: 0; display: grid; }
.decisions li { display: grid; grid-template-columns: 74px minmax(0,1fr) auto; gap: 4px 10px; align-items: baseline; padding: 10px 0; border-top: 1px solid var(--line); }
.decisions .k { font: 700 12px var(--display); letter-spacing: .12em; text-transform: uppercase; color: var(--accent); }
.decisions .v { min-width: 0; overflow-wrap: anywhere; }
.decisions .why { display: block; font-size: 13.5px; color: var(--muted); }
.arrow { color: var(--accent); font-weight: 700; }
.bank { font: 500 12px var(--mono); color: var(--muted); white-space: nowrap; }
.conf { display: inline-flex; align-items: center; gap: 6px; font-size: 12px; color: var(--muted); white-space: nowrap; }
.dots { display: inline-flex; gap: 2px; }
.dots i { width: 6px; height: 6px; border-radius: 50%; background: var(--line); }
.dots i.on { background: var(--accent); }
@media (max-width: 420px) { .decisions li { grid-template-columns: 66px minmax(0,1fr); } .decisions .conf { grid-column: 2; } }


.chip { display: inline-block; font: 600 11.5px var(--body); padding: 1px 8px; border-radius: 99px; white-space: nowrap; }
.chip.luck { background: var(--luck-soft); color: var(--luck); }
.chip.poor { background: var(--poor-soft); color: var(--poor); }
.chip.hot { background: var(--hot-soft); color: var(--hot); }
.chip.even { background: var(--line); color: var(--muted); }

.rows { list-style: none; margin: 0; padding: 0; background: var(--surface); border: 1px solid var(--line); border-radius: 12px; }
.rows li { padding: 11px 14px; border-top: 1px solid var(--line); }
.rows li:first-child { border-top: 0; }
.rows .r1 { display: flex; flex-wrap: wrap; gap: 4px 8px; align-items: baseline; }
.rows p { margin: 4px 0 0; font-size: 14px; }
.rows.flags li { border-left: 3px solid var(--hot); }

.pitch { border-radius: 14px; padding: 18px 8px; display: grid; gap: 16px;
  background:
    linear-gradient(var(--chalk), var(--chalk)) center 50% / 100% 1.5px no-repeat,
    radial-gradient(circle at 50% 50%, transparent 0 46px, var(--chalk) 46px 47.5px, transparent 48px),
    repeating-linear-gradient(180deg, var(--grass-1) 0 44px, var(--grass-2) 44px 88px); }
.line { display: flex; justify-content: center; gap: 6px; flex-wrap: wrap; }
.tok { position: relative; width: 84px; display: grid; justify-items: center; gap: 2px; text-align: center; color: #fff; }
.tok .shirt { width: 38px; height: 38px; border-radius: 50%; background: rgba(255,255,255,.95); color: #12261d; display: grid; place-items: center; font: 700 12px var(--display); letter-spacing: .04em; box-shadow: 0 2px 6px rgba(0,0,0,.25); }
.tok b { font-size: 12px; font-weight: 600; line-height: 1.2; background: rgba(8,25,18,.72); padding: 1px 6px; border-radius: 4px; max-width: 100%; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.tok small { font-size: 10.5px; color: rgba(255,255,255,.9); display: inline-flex; gap: 3px; align-items: center; white-space: nowrap; }
.tok .fm { font: 500 10px var(--mono); color: rgba(255,255,255,.8); }
.tok.missing .shirt { background: rgba(255,255,255,.4); }
.arm { position: absolute; top: -4px; left: calc(50% + 10px); width: 18px; height: 18px; border-radius: 50%; background: #111; color: #fff; font: 700 10px/18px var(--body); text-align: center; z-index: 1; border: 1.5px solid #fff; }
.arm.v { background: #fff; color: #111; border-color: #111; }
.flagdot { position: absolute; top: -2px; left: calc(50% - 22px); width: 10px; height: 10px; border-radius: 50%; background: #f2b12f; border: 1.5px solid #fff; }
.fdr { display: inline-block; min-width: 15px; padding: 0 3px; border-radius: 3px; font: 600 10px/14px var(--mono); color: #10201a; background: var(--f3); }
.fdr.f1 { background: var(--f1); color: #fff; } .fdr.f2 { background: var(--f2); } .fdr.f4 { background: var(--f4); } .fdr.f5 { background: var(--f5); color: #fff; }
.bench { display: flex; flex-wrap: wrap; gap: 6px; align-items: center; margin: 10px 0 6px; font-size: 13.5px; }
.bench .k { font: 700 12px var(--display); letter-spacing: .12em; text-transform: uppercase; color: var(--muted); margin-right: 4px; }
.bt { background: var(--surface); border: 1px solid var(--line); border-radius: 99px; padding: 2px 10px 2px 4px; display: inline-flex; gap: 6px; align-items: center; }
.bt i { font: 500 11px var(--mono); font-style: normal; width: 18px; height: 18px; border-radius: 50%; background: var(--line); display: grid; place-items: center; }


.strip-wrap { overflow-x: auto; margin: 0 -4px; padding: 0 4px 4px; }
.strip { list-style: none; margin: 0; padding: 0; display: grid; grid-auto-flow: column; grid-auto-columns: minmax(72px, 1fr); gap: 6px; }
.wk { background: var(--surface); border: 1px solid var(--line); border-radius: 10px; padding: 8px 6px; display: grid; justify-items: center; gap: 3px; text-align: center; }
.wk.has { border-color: var(--accent); box-shadow: 0 0 0 1px var(--accent) inset; }
.gwn { font: 700 13px var(--display); letter-spacing: .06em; color: var(--muted); }
.ease { font: 800 22px/1 var(--display); font-variant-numeric: tabular-nums; padding: 2px 6px; border-radius: 6px; }
.ease.f2 { background: var(--accent-soft); color: var(--accent); }
.ease.f3 { background: var(--line); color: var(--ink); }
.ease.f4 { background: var(--poor-soft); color: var(--poor); }
.games { font-size: 11px; color: var(--muted); }
.mk { font: 700 10px var(--mono); padding: 0 5px; border-radius: 4px; }
.mk.d { background: var(--accent); color: var(--surface); } .mk.b { background: var(--poor); color: var(--surface); }
.cp { font: 600 10.5px var(--body); background: var(--night); color: var(--night-ink); border-radius: 99px; padding: 1px 7px; white-space: nowrap; }
.card { background: var(--surface); border: 1px solid var(--line); border-radius: 12px; padding: 12px 14px; margin-bottom: 8px; }
.card .ct { display: flex; flex-wrap: wrap; gap: 4px 10px; align-items: baseline; }
.card .conf { margin-left: auto; }
.foot p { font-size: 14px; }
.end { font-weight: 600; border-top: 1px solid var(--line); padding-top: 16px; }
.tok .tag { font: 600 9.5px var(--body); background: #f2b12f; color: #1d1600; border-radius: 3px; padding: 0 4px; white-space: nowrap; max-width: 100%; overflow: hidden; text-overflow: ellipsis; }
.tag.luck { background: var(--luck-soft); color: var(--luck); } .tag.hot { background: var(--hot-soft); color: var(--hot); } .tag.poor { background: var(--poor-soft); color: var(--poor); }
.tok .tag.in { background: #fff; color: var(--accent); }
.bt .tag { font: 600 10px var(--body); background: #f2b12f; color: #1d1600; border-radius: 3px; padding: 0 4px; }
.bt .tag.in { background: var(--accent-soft); color: var(--accent); }
.nums { display: flex; flex-wrap: wrap; gap: 4px 14px; font-size: 13px; color: var(--muted); margin: 6px 0; }
.nums b { font: 500 13px var(--mono); color: var(--ink); }
.alts { list-style: none; margin: 4px 0 0; padding: 0; font-size: 13.5px; }
.alts li { display: grid; grid-template-columns: minmax(0,1fr) auto; gap: 8px; padding: 6px 0; border-top: 1px solid var(--line); }
.alts .pts { font: 500 13px var(--mono); }
.alts li.chosen { font-weight: 600; }
.lines { list-style: none; margin: 10px 0 0; padding: 0; font-size: 14px; }
.lines li { padding: 7px 0; border-top: 1px solid var(--line); }
.lines .k { font: 700 11.5px var(--display); letter-spacing: .1em; text-transform: uppercase; color: var(--muted); margin-right: 6px; }
.warn { font-size: 13.5px; font-weight: 600; color: var(--poor); background: var(--poor-soft); border-radius: 8px; padding: 6px 10px; margin: 8px 0 0; }
.strip1 { font: 500 13px var(--mono); background: var(--surface); border: 1px solid var(--line); border-radius: 10px; padding: 8px 12px; margin: 8px 0 0; }
.src a { color: var(--accent); }
</style>
<header></header>
{{BODY}}
"""
PAGE = PAGE.replace("<header></header>\n", "")


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--snapshot", required=True)
    ap.add_argument("--brief", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--solve", help="output of fpl_solve.py: the plan's numbers and the roll-or-move paths")
    ap.add_argument("--elite", help="output of fpl_elite.py: one line on the top managers")
    ap.add_argument("--outcomes", help="output of fpl_outcomes.py --summary: the three-item strip")
    args = ap.parse_args(argv)
    with open(args.snapshot, encoding="utf-8") as f:
        snap = json.load(f)
    with open(args.brief, encoding="utf-8") as f:
        brief = json.load(f)
    for problem in check_rules(snap, brief):
        print("rule check: " + problem, file=sys.stderr)
    extra = []
    for path in (args.solve, args.elite, args.outcomes):
        if path:
            with open(path, encoding="utf-8") as f:
                extra.append(json.load(f))
        else:
            extra.append(None)
    page = render(snap, brief, *extra)
    with open(args.out, "w", encoding="utf-8") as f:
        f.write(page)
    print(f"wrote {args.out} ({len(page) // 1024} KB)")


if __name__ == "__main__":
    sys.exit(main())
