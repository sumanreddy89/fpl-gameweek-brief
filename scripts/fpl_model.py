#!/usr/bin/env python3
"""Expected FPL points per player per fixture, built from the scoring rules.

For each fixture the model estimates, from the gameweeks played so far:

  minutes       how often the player plays 60+ minutes and how often he comes off
                the bench, over the club's recent matches (recent ones count more)
  attack        xG and xA per 90, scaled by how many chances the opponent concedes
  clean sheet   the chance his club concedes nothing, from his club's xG against
                and the opponent's xG for
  the rest      goals conceded, saves (goalkeepers), defensive contribution,
                bonus and yellow cards, each from his own rate

and turns each into points with FPL's rules for his position. Every per-90 rate is
shrunk towards his position's league average, as if he had played PRIOR_MINUTES
more at that average, so a few big games don't make a star. Club strength is xG
for and against per match, shrunk towards the league average by PRIOR_CLUB_MATCHES
average matches, so it means little in August and more by December. Home advantage
is one league-wide figure: FPL's live data doesn't say enough to split it by club.

The parameters are set from the rules and football priors, not fitted to results.

All of it comes from event/<gw>/live/ (one request per finished gameweek),
bootstrap-static and fixtures. Standard library only.
"""

import math
from collections import namedtuple
from datetime import datetime, timedelta

import fpl_snapshot as snap

# FPL scoring rules, checked against the points FPL awarded in the 2026/27 live data.
GOAL = {"GK": 10, "DEF": 6, "MID": 5, "FWD": 4}
ASSIST = 3
CLEAN_SHEET = {"GK": 4, "DEF": 4, "MID": 1, "FWD": 0}
CONCEDED_PER_2 = {"GK": -1, "DEF": -1}  # -1 for every 2 goals conceded
SAVES_PER_POINT = 3
DEFENSIVE_CONTRIBUTION = 2  # 10+ CBIT for a defender, 12+ CBIRT for a midfielder or forward
YELLOW = -1

# Priors, chosen before looking at any backtest result.
HALF_LIFE_MINUTES = 3  # gameweeks: who plays changes fast (injuries, new signings)
HALF_LIFE_RATES = 8  # gameweeks: how a player plays changes slowly
PRIOR_MINUTES = 450  # per-90 rates start as 5 full matches at his position's average
PRIOR_APPEARANCES = 5  # the defensive-contribution hit rate, likewise
PRIOR_CLUB_MATCHES = 6  # club strength starts as 6 average matches
PRIOR_VENUE_MATCHES = 40  # home advantage starts at none
DEFAULT_LEAGUE_XG = 1.35  # xG per club per match before any match is played
SUB_MINUTES = 25  # minutes assumed for a substitute appearance with no history

Match = namedtuple("Match", "fixture minutes points defensive_contribution")


def parse_time(text):
    return datetime.fromisoformat(text.replace("Z", "+00:00")) if text else None


def decay(age, half_life):
    return 0.5 ** (age / half_life)


class Season:
    """Every player's matches in the finished gameweeks, and the schedule.

    Methods that look at results take `upto`, the last gameweek a prediction may see,
    so a model can't read the gameweek it is predicting."""

    def __init__(self, boot, fixtures, live):
        self.players = {e["id"]: e for e in boot["elements"]}
        self.teams = {t["id"]: t["short_name"] for t in boot["teams"]}
        self.deadlines = {ev["id"]: parse_time(ev["deadline_time"]) for ev in boot["events"]}
        self.fixtures = fixtures
        self.finished = sorted(live)
        self.club_games = {}  # (club, gw) -> [fixture]
        for f in fixtures:
            if f.get("event") is None:
                continue
            for club in (f["team_h"], f["team_a"]):
                self.club_games.setdefault((club, f["event"]), []).append(f)
        # matches[pid][gw] = [Match]; gw_stats[pid][gw] = FPL's stats for the gameweek
        self.matches, self.gw_stats = {}, {}
        self.club_xg = {}  # (fixture id, club) -> xG
        for gw, data in live.items():
            for row in data.get("elements", []):
                pid = row["id"]
                if pid not in self.players:
                    continue
                per_fixture = []
                for part in row.get("explain", []):
                    stats = {s["identifier"]: s for s in part.get("stats", [])}
                    per_fixture.append(Match(
                        part.get("fixture"), stats.get("minutes", {}).get("value", 0),
                        sum(s.get("points", 0) + s.get("points_modification", 0) for s in part.get("stats", [])),
                        stats.get("defensive_contribution", {}).get("points", 0) > 0))
                self.matches.setdefault(pid, {})[gw] = per_fixture
                stats = row.get("stats", {})
                self.gw_stats.setdefault(pid, {})[gw] = stats
                self._add_club_xg(pid, gw, per_fixture, float(stats.get("expected_goals") or 0))

    def _add_club_xg(self, pid, gw, per_fixture, xg):
        """Credit a player's xG to his club's matches, split by minutes in a double gameweek.
        A player who has since changed club is skipped: his old club isn't known."""
        club = self.players[pid]["team"]
        ids = {f["id"] for f in self.club_games.get((club, gw), [])}
        played = [m for m in per_fixture if m.fixture in ids and m.minutes > 0]
        total = sum(m.minutes for m in played)
        for m in played:
            key = (m.fixture, club)
            self.club_xg[key] = self.club_xg.get(key, 0.0) + xg * m.minutes / total

    def games_in(self, pid, gw):
        """The player's club's matches in a gameweek: [(opponent, is_home, difficulty)]."""
        club = self.players[pid]["team"]
        out = []
        for f in self.club_games.get((club, gw), []):
            home = f["team_h"] == club
            out.append((f["team_a"] if home else f["team_h"], home,
                        f["team_h_difficulty"] if home else f["team_a_difficulty"]))
        return out

    def club_gameweeks(self, pid, upto):
        """Finished gameweeks up to `upto` in which the player's club played."""
        return [gw for gw in self.finished if gw <= upto and self.games_in(pid, gw)]

    def appearances(self, pid, upto):
        """(gameweek, minutes, points) for each match he played in, oldest first."""
        out = []
        for gw in self.finished:
            if gw > upto:
                break
            for m in self.matches.get(pid, {}).get(gw, []):
                if m.minutes > 0:
                    out.append((gw, m.minutes, m.points))
        return out

    def points(self, pid, gw):
        return self.gw_stats.get(pid, {}).get(gw, {}).get("total_points", 0)

    def minutes_in(self, pid, gw):
        return self.gw_stats.get(pid, {}).get(gw, {}).get("minutes", 0)

    def minutes(self, pid, upto):
        return sum(m for _, m, _ in self.appearances(pid, upto))

    def is_regular(self, pid, upto, window=4, needed=2):
        recent = self.club_gameweeks(pid, upto)[-window:]
        played = {gw for gw, _, _ in self.appearances(pid, upto)}
        return len(recent) == window and len(played.intersection(recent)) >= needed

    def form(self, pid, upto, at, days=30):
        """FPL's form at time `at`: points per club match over the last 30 days."""
        since = at - timedelta(days=days)
        club = self.players[pid]["team"]
        games = [f for gw in self.finished if gw <= upto for f in self.club_games.get((club, gw), [])
                 if since < (parse_time(f.get("kickoff_time")) or since) <= at]
        if not games:
            return 0.0
        ids = {f["id"] for f in games}
        total = sum(m.points for gw in self.finished if gw <= upto
                    for m in self.matches.get(pid, {}).get(gw, []) if m.fixture in ids)
        return round(total / len(games), 1)

    def points_per_game(self, pid, upto):
        apps = self.appearances(pid, upto)
        return round(sum(p for _, _, p in apps) / len(apps), 1) if apps else 0.0


class Strength:
    """Each club's xG for and against per match, relative to the league, from matches
    up to `upto`. 1.0 is average; attack 1.2 makes 20% more chances than average."""

    def __init__(self, season, upto):
        rows = []  # (home club, away club, home xG, away xG)
        for gw in season.finished:
            if gw > upto:
                break
            for f in {f["id"]: f for (club, g), fs in season.club_games.items() if g == gw for f in fs}.values():
                home, away = f["team_h"], f["team_a"]
                if (f["id"], home) in season.club_xg or (f["id"], away) in season.club_xg:
                    rows.append((home, away, season.club_xg.get((f["id"], home), 0.0),
                                 season.club_xg.get((f["id"], away), 0.0)))
        total = sum(h + a for _, _, h, a in rows)
        if total <= 0:
            rows = []  # no xG in the data: every club is average, rather than every club weak
        self.matches = len(rows)
        self.league = total / (2 * len(rows)) if rows else DEFAULT_LEAGUE_XG
        k, avg = PRIOR_CLUB_MATCHES, self.league
        xg_for, xg_against, played = {}, {}, {}
        for home, away, h, a in rows:
            for club, scored, conceded in ((home, h, a), (away, a, h)):
                xg_for[club] = xg_for.get(club, 0.0) + scored
                xg_against[club] = xg_against.get(club, 0.0) + conceded
                played[club] = played.get(club, 0) + 1
        self.attack = {c: (xg_for.get(c, 0.0) + avg * k) / (played.get(c, 0) + k) / avg for c in season.teams}
        self.defence = {c: (xg_against.get(c, 0.0) + avg * k) / (played.get(c, 0) + k) / avg
                        for c in season.teams}
        kv = PRIOR_VENUE_MATCHES
        self.home = (sum(h for _, _, h, _ in rows) + avg * kv) / (len(rows) + kv) / avg
        self.away = (sum(a for _, _, _, a in rows) + avg * kv) / (len(rows) + kv) / avg


Profile = namedtuple("Profile", "pos p60 p_sub minutes xg90 xa90 saves90 bonus90 yellow90 dc_rate")
RATE_STATS = {"xg90": "expected_goals", "xa90": "expected_assists", "saves90": "saves",
              "bonus90": "bonus", "yellow90": "yellow_cards"}


def position_priors(season, upto):
    """League-wide per-90 rates and defensive-contribution hit rate, per position."""
    totals = {}
    for pid, by_gw in season.gw_stats.items():
        pos = snap.POS[season.players[pid]["element_type"]]
        t = totals.setdefault(pos, {"minutes": 0.0, "dc": 0, "apps60": 0, **{k: 0.0 for k in RATE_STATS}})
        for gw, stats in by_gw.items():
            if gw > upto:
                continue
            t["minutes"] += stats.get("minutes", 0)
            for key, field in RATE_STATS.items():
                t[key] += float(stats.get(field) or 0)
            for m in season.matches[pid].get(gw, []):
                if m.minutes >= 60:
                    t["apps60"] += 1
                    t["dc"] += m.defensive_contribution
    out = {}
    for pos in snap.POS.values():
        t = totals.get(pos)
        if not t or not t["minutes"]:
            out[pos] = {**{k: 0.0 for k in RATE_STATS}, "dc_rate": 0.0}
            continue
        out[pos] = {k: t[k] * 90 / t["minutes"] for k in RATE_STATS}
        out[pos]["dc_rate"] = t["dc"] / t["apps60"] if t["apps60"] else 0.0
    return out


def profile(season, pid, upto, priors):
    """What the player's matches up to `upto` say about his minutes and rates."""
    pos = snap.POS[season.players[pid]["element_type"]]
    club = season.players[pid]["team"]
    w_all = w60 = w_sub = min60 = min_sub = 0.0
    rates = {k: 0.0 for k in RATE_STATS}
    minutes = dc = apps60 = 0.0
    for gw in season.finished:
        if gw > upto:
            break
        played = {m.fixture: m for m in season.matches.get(pid, {}).get(gw, [])}
        w = decay(upto - gw, HALF_LIFE_MINUTES)
        for f in season.club_games.get((club, gw), []):
            m = played.get(f["id"])
            mins = m.minutes if m else 0
            w_all += w
            if mins >= 60:
                w60 += w
                min60 += w * mins
            elif mins > 0:
                w_sub += w
                min_sub += w * mins
        r = decay(upto - gw, HALF_LIFE_RATES)
        stats = season.gw_stats.get(pid, {}).get(gw, {})
        minutes += r * stats.get("minutes", 0)
        for key, field in RATE_STATS.items():
            rates[key] += r * float(stats.get(field) or 0)
        for m in played.values():
            if m.minutes >= 60:
                apps60 += r
                dc += r * m.defensive_contribution
    p60 = w60 / w_all if w_all else 0.0
    p_sub = w_sub / w_all if w_all else 0.0
    expected = p60 * (min60 / w60 if w60 else 90) + p_sub * (min_sub / w_sub if w_sub else SUB_MINUTES)
    prior = priors[pos]
    shrunk = {k: (rates[k] + prior[k] * PRIOR_MINUTES / 90) / (minutes + PRIOR_MINUTES) * 90 for k in RATE_STATS}
    dc_rate = (dc + prior["dc_rate"] * PRIOR_APPEARANCES) / (apps60 + PRIOR_APPEARANCES)
    return Profile(pos, p60, p_sub, expected, dc_rate=dc_rate, **shrunk)


def floor_mean(mean, every):
    """Expected value of floor(X / every) for X ~ Poisson(mean): points per 2 conceded or 3 saves."""
    if mean <= 0:
        return 0.0
    total, p = 0.0, math.exp(-mean)
    for n in range(1, 40):
        p *= mean / n
        total += (n // every) * p
    return total


def fixture_points(prof, strength, club, opponent, home):
    """Expected points in one fixture, with the parts that make it up."""
    own_venue, their_venue = (strength.home, strength.away) if home else (strength.away, strength.home)
    chances_for = strength.defence[opponent] * own_venue  # how much the opponent lets in
    conceded = strength.league * strength.defence[club] * strength.attack[opponent] * their_venue
    p_app = prof.p60 + prof.p_sub
    share = prof.minutes / 90
    on_pitch = prof.minutes / p_app / 90 if p_app else 0.0
    parts = {
        "appearance": 2 * prof.p60 + prof.p_sub,
        "goals": prof.xg90 * share * chances_for * GOAL[prof.pos],
        "assists": prof.xa90 * share * chances_for * ASSIST,
        "clean_sheet": CLEAN_SHEET[prof.pos] * prof.p60 * math.exp(-conceded),
        "conceded": CONCEDED_PER_2.get(prof.pos, 0) * p_app * floor_mean(conceded * on_pitch, 2),
        "saves": (p_app * floor_mean(prof.saves90 * on_pitch * strength.attack[opponent] * their_venue,
                                     SAVES_PER_POINT) if prof.pos == "GK" else 0.0),
        "defensive_contribution": (DEFENSIVE_CONTRIBUTION * prof.p60 * prof.dc_rate
                                   if prof.pos != "GK" else 0.0),
        "bonus": prof.bonus90 * share,
        "cards": YELLOW * prof.yellow90 * share,
    }
    return sum(parts.values()), parts, math.exp(-conceded)


class Neutral:
    """An average opponent at a neutral ground, for points per match without the fixture."""

    def __init__(self, league):
        self.league, self.home, self.away = league, 1.0, 1.0

    attack = defence = type("Average", (dict,), {"__missing__": lambda self, key: 1.0})()


class Projector:
    """Expected points for any player in any later gameweek, from matches up to `upto`."""

    def __init__(self, season, upto):
        self.season, self.upto = season, upto
        self.strength = Strength(season, upto)
        self.priors = position_priors(season, upto)
        self.profiles = {}

    def profile(self, pid):
        if pid not in self.profiles:
            self.profiles[pid] = profile(self.season, pid, self.upto, self.priors)
        return self.profiles[pid]

    def neutral(self, pid):
        """Expected points in one match against an average opponent at a neutral ground."""
        return fixture_points(self.profile(pid), Neutral(self.strength.league),
                              self.season.players[pid]["team"], 0, True)[0]

    def gameweek(self, pid, gw):
        """(expected points, clean-sheet chance of the first match or None) in a gameweek."""
        prof = self.profile(pid)
        club = self.season.players[pid]["team"]
        total, cs = 0.0, None
        for opponent, home, _ in self.season.games_in(pid, gw):
            points, _, chance = fixture_points(prof, self.strength, club, opponent, home)
            total += points
            cs = chance if cs is None else cs
        return total, cs


def availability(element, weeks_ahead):
    """Share of the projection to keep for injury news. FPL's chance of playing applies to
    the next gameweek; after that a flagged player is assumed to recover evenly, to full
    fitness 4 gameweeks later. A player who has left the club ('u') stays at 0."""
    status = element.get("status", "a")
    if status == "u":
        return 0.0
    chance = element.get("chance_of_playing_next_round")
    if chance is None:
        chance = 100 if status == "a" else 0
    c = chance / 100
    return min(1.0, c + (1 - c) * (weeks_ahead - 1) / 4)
