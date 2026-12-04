#!/usr/bin/env python3
"""Brawl Packs engine (Crowns edition).

Reads ranked games from the brawl-ranked2 site and writes, for the page:
  docs/pool.json      every card that can be pulled right now (rarity, set number, RC, stats)
  docs/earnings.json  Crowns earned from wins (1 per win x the equipped card's boost at the time)
docs/ledger.json is the shared wallet + collection. The page writes it through the
GitHub API; this script only reads it (for equip history) and creates it if missing.

Env:
  SOURCE_DIR         read battles.json / stats.json from this folder instead of the URLs (local testing)
  GITHUB_REPOSITORY  owner/repo (set by Actions)
"""
import hashlib
import json
import math
import os
import random
import re
import sys
import urllib.request
from datetime import datetime, timezone

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CONFIG = os.path.join(ROOT, "config.json")
STATE = os.path.join(ROOT, "data", "state.json")
OUT = os.path.join(ROOT, "docs", "collection.json")

RARITIES = ["common", "rare", "epic", "legendary", "mythic"]
RANK = {r: i for i, r in enumerate(RARITIES)}

# Badge names/quips mirror brawl-ranked2's Badges tab.
BADGES = {
    "flawless": ("Flawless Victory", "Not a scratch."),
    "graveyard": ("Graveyard", "Rest in peace, our K/D."),
    "speedrun": ("Speedrun", "GG, go next."),
    "weass": ("“We Ass”", "...yeah."),
    "deathrow": ("Death Row", "Someone call a lawyer."),
    "superteam": ("Super Team", "Everyone popped off."),
    "liability": ("Liability", "Dead weight, literally."),
    "onemanarmy": ("One Man Army", "Carried. Hard."),
    "dmgdealer": ("Damage Dealer", "Six digits of pain."),
    "grim": ("Grim Reaper", "Your time is up."),
    "charity": ("Charity", "Giving back to the community."),
    "alien": ("Alien", "Not from this planet."),
    "vulture": ("Vulture", "Swoops in for the last hit."),
    "bark": ("All Bark No Bite", "All noise, no kills."),
    "sga": ("“SGA”", "Did everything. Still lost."),
    "healer": ("Healer", "The doctor is in."),
    "afk": ("AFK?", "Hello? Anyone there?"),
    "heistking": ("Heist King", "Cracked it wide open."),
    "squatter": ("Squatter", "Paying rent in the zone."),
    "smooth": ("Smooth Criminal", "In and out, stars intact."),
    "tourist": ("Tourist", "Just here for the photos."),
}
GOOD_BADGES = {"flawless", "speedrun", "deathrow", "superteam", "onemanarmy", "dmgdealer", "grim",
               "alien", "vulture", "healer", "heistking", "squatter", "smooth"}

MODE_NAMES = {"bounty": "Bounty", "brawlBall": "Brawl Ball", "gemGrab": "Gem Grab", "heist": "Heist",
              "hotZone": "Hot Zone", "knockout": "Knockout", "siege": "Siege", "wipeout": "Wipeout",
              "basketBrawl": "Basket Brawl", "volleyBrawl": "Volley Brawl"}


# ---------------------------------------------------------------- loading

def load_json(path, default):
    try:
        with open(path) as f:
            return json.load(f)
    except (FileNotFoundError, json.JSONDecodeError):
        return default


def fetch(url, local_name):
    src = os.environ.get("SOURCE_DIR")
    if src:
        with open(os.path.join(src, local_name)) as f:
            return json.load(f)
    req = urllib.request.Request(url + ("&" if "?" in url else "?") + "t=" + str(int(datetime.now().timestamp())),
                                 headers={"User-Agent": "brawl-packs", "Cache-Control": "no-cache"})
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.loads(r.read().decode())


def write_json(path, data, compact=False):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w") as f:
        if compact:
            json.dump(data, f, separators=(",", ":"), ensure_ascii=False)
        else:
            json.dump(data, f, indent=1, ensure_ascii=False)
    os.replace(tmp, path)


# ---------------------------------------------------------------- helpers

def tier_from_tail(t, cuts):
    """t = fraction of the pool at least this extreme (small = rarer). Returns (rarity, closeness 0..1)."""
    bands = [("mythic", 0, cuts["mythic"]), ("legendary", cuts["mythic"], cuts["legendary"]),
             ("epic", cuts["legendary"], cuts["epic"]), ("rare", cuts["epic"], cuts["rare"]),
             ("common", cuts["rare"], 1.0)]
    for name, lo, hi in bands:
        if t <= hi:
            close = 1 - (t - lo) / (hi - lo) if hi > lo else 1
            return name, max(0.0, min(1.0, close))
    return "common", 0.0


TAIL_CUTS = {"mythic": 0.006, "legendary": 0.025, "epic": 0.08, "rare": 0.22}


def tail_rank(values):
    """For each value, how extreme it is within the list: (tail fraction, side 'good'/'bad')."""
    n = len(values)
    order = sorted(range(n), key=lambda i: values[i])
    ranks = [0.0] * n
    i = 0
    while i < n:                       # average ranks for ties
        j = i
        while j + 1 < n and values[order[j + 1]] == values[order[i]]:
            j += 1
        avg = (i + j) / 2
        for k in range(i, j + 1):
            ranks[order[k]] = avg
        i = j + 1
    out = []
    for r in ranks:
        lo, hi = (r + 1) / n, (n - r) / n
        out.append((min(lo, hi), "bad" if lo < hi else "good"))
    return out


def tier_from_z(z):
    a = abs(z)
    for name, cut, nxt in (("mythic", 3.0, 4.0), ("legendary", 2.3, 3.0), ("epic", 1.6, 2.3), ("rare", 0.9, 1.6)):
        if a >= cut:
            return name, min(1.0, (a - cut) / (nxt - cut))
    return "common", a / 0.9


def winz(w, l, p0):
    n = w + l
    if n == 0 or p0 <= 0 or p0 >= 1:
        return 0.0
    return (w - n * p0) / math.sqrt(n * p0 * (1 - p0))


def pct(w, l):
    return round(100 * w / (w + l), 1) if (w + l) else None


def short_time(t):
    return t[:10]


def mode_name(m):
    return MODE_NAMES.get(m, re.sub(r"(?<!^)([A-Z])", r" \1", m or "").title())


# ---------------------------------------------------------------- card pool

def build_pool(games, stats):
    """Every card that can be pulled right now: key -> template dict (type, rarity, close, data)."""
    pool = {}
    tracked = [p["player"] for p in stats.get("players", [])]
    names = {}
    for g in games:
        for p in g.get("ours", []):
            if p.get("tag") in tracked and p.get("name"):
                names[p["tag"]] = p["name"]

    def who_kind(tag):
        if tag == (tracked[0] if tracked else None):
            return "me"
        if tag in tracked:
            return "partner"
        return "random"

    # Map ids from the stats file
    map_ids = {}
    for p in stats.get("players", []):
        for m in p.get("maps", []):
            if m.get("id"):
                map_ids[(m["map"], m["mode"])] = m["id"]

    # --- performance cards (one per player per game, us + random teammates)
    perfs = []
    for g in games:
        if g.get("short"):
            continue
        for p in g.get("ours", []):
            gr = p.get("grade")
            if not gr:
                continue
            perfs.append((g, p))
    tails = tail_rank([p["grade"]["ovr"] for _, p in perfs])
    for (g, p), (t, side) in zip(perfs, tails):
        rar, close = tier_from_tail(t, TAIL_CUTS)
        key = "perf:%s:%s" % (g["time"], p["tag"])
        pool[key] = {
            "type": "perf", "rarity": rar, "close": close, "side": side,
            "d": {
                "name": p.get("name"), "tag": p["tag"], "kind": who_kind(p["tag"]),
                "brawler": p["brawler"], "map": g["map"], "mapId": map_ids.get((g["map"], g["mode"])),
                "mode": g["mode"], "modeId": g.get("modeId"), "result": g["result"], "time": g["time"],
                "kills": p.get("kills"), "deaths": p.get("deaths"), "damage": p.get("damage"),
                "healing": p.get("healing"), "modeStat": p.get("modeStat"), "star": bool(p.get("star")),
                "grade": p["grade"]["letter"], "ovr": p["grade"]["ovr"],
                "ratings": {k: v["rating"] for k, v in p["grade"].get("ratings", {}).items()},
            },
        }

    # --- team cards (horizontal): our whole team in one game
    teams = [g for g in games if not g.get("short") and all(p.get("grade") for p in g.get("ours", []))
             and len(g.get("ours", [])) == 3]
    tails = tail_rank([sum(p["grade"]["ovr"] for p in g["ours"]) for g in teams])
    for g, (t, side) in zip(teams, tails):
        rar, close = tier_from_tail(t, TAIL_CUTS)
        tk = sum(p.get("kills") or 0 for p in g["ours"])
        td = sum(p.get("deaths") or 0 for p in g["ours"])
        pool["team:" + g["time"]] = {
            "type": "team", "rarity": rar, "close": close, "side": side,
            "d": {
                "map": g["map"], "mapId": map_ids.get((g["map"], g["mode"])), "mode": g["mode"],
                "modeId": g.get("modeId"), "result": g["result"], "time": g["time"], "duration": g.get("duration"),
                "kills": tk, "deaths": td, "damage": sum(p.get("damage") or 0 for p in g["ours"]),
                "avg": round(sum(p["grade"]["ovr"] for p in g["ours"]) / 3),
                "badges": sorted({b["badge"] for b in g.get("badges", []) if b.get("who") == "team"}),
                "players": [{"name": p.get("name"), "kind": who_kind(p["tag"]), "brawler": p["brawler"],
                             "kills": p.get("kills"), "deaths": p.get("deaths"), "damage": p.get("damage"),
                             "grade": p["grade"]["letter"], "ovr": p["grade"]["ovr"], "star": bool(p.get("star"))}
                            for p in g["ours"]],
            },
        }

    # --- brawler cards: each tracked player's record on each brawler
    for sp in stats.get("players", []):
        tot = sp.get("totals", {})
        p0 = tot.get("wins", 0) / max(1, tot.get("wins", 0) + tot.get("losses", 0))
        for b in sp.get("brawlers", []):
            w, l = b.get("wins", 0), b.get("losses", 0)
            if b.get("games", 0) < 1:
                continue
            z = winz(w, l, p0)
            rar, close = tier_from_z(z) if (w + l) >= 3 else ("common", 0.0)
            kd = round(b["kills"] / b["deaths"], 2) if b.get("deaths") else None
            pool["brawler:%s:%s" % (sp["player"], b["id"])] = {
                "type": "brawler", "rarity": rar, "close": close, "side": "good" if z >= 0 else "bad",
                "d": {
                    "brawler": {"id": b["id"], "name": b["name"]}, "name": names.get(sp["player"], sp.get("name")),
                    "kind": who_kind(sp["player"]), "wins": w, "losses": l, "games": b.get("games"),
                    "winPct": pct(w, l), "kd": kd, "kills": b.get("kills"), "deaths": b.get("deaths"),
                    "avgDmg": round(b["damage"] / b["dmgGames"]) if b.get("dmgGames") else None,
                    "stars": b.get("starPlayers"),
                },
            }

    # --- map cards: our team's record on each map
    mp = {}
    for g in games:
        k = (g["map"], g["mode"])
        r = mp.setdefault(k, {"w": 0, "l": 0, "d": 0, "modeId": g.get("modeId"), "br": {}})
        if g["result"] == "victory":
            r["w"] += 1
        elif g["result"] == "defeat":
            r["l"] += 1
        else:
            r["d"] += 1
        for p in g.get("ours", []):
            if p.get("tag") in tracked:
                bk = p["brawler"]["id"]
                e = r["br"].setdefault(bk, {"id": bk, "name": p["brawler"]["name"], "games": 0, "wins": 0})
                e["games"] += 1
                e["wins"] += g["result"] == "victory"
    tw = sum(r["w"] for r in mp.values())
    tl = sum(r["l"] for r in mp.values())
    p0 = tw / max(1, tw + tl)
    for (m, mode), r in mp.items():
        z = winz(r["w"], r["l"], p0)
        rar, close = tier_from_z(z) if (r["w"] + r["l"]) >= 3 else ("common", 0.0)
        top = sorted(r["br"].values(), key=lambda e: (-e["games"], -e["wins"]))[:3]
        pool["map:%s:%s" % (mode, m)] = {
            "type": "map", "rarity": rar, "close": close, "side": "good" if z >= 0 else "bad",
            "d": {"map": m, "mapId": map_ids.get((m, mode)), "mode": mode, "modeId": r["modeId"],
                  "wins": r["w"], "losses": r["l"], "draws": r["d"], "games": r["w"] + r["l"] + r["d"],
                  "winPct": pct(r["w"], r["l"]), "top": top},
        }

    # --- badge cards: each time a badge was earned
    counts = {}
    for g in games:
        for b in g.get("badges", []):
            counts[b["badge"]] = counts.get(b["badge"], 0) + 1
    ngames = max(1, len(games))
    for g in games:
        for b in g.get("badges", []):
            bid = b["badge"]
            if bid not in BADGES:
                continue
            rate = counts[bid] / ngames
            if rate >= 0.05:
                rar, close = "common", 0.0
            elif rate >= 0.02:
                rar, close = "rare", (0.05 - rate) / 0.03
            elif rate >= 0.01:
                rar, close = "epic", (0.02 - rate) / 0.01
            elif rate >= 0.004:
                rar, close = "legendary", (0.01 - rate) / 0.006
            else:
                rar, close = "mythic", 1.0
            who = b.get("who")
            holder = None
            brs = []
            for p in g.get("ours", []):
                if who == "team" or p.get("tag") == who or (who == "randoms" and p.get("who") == "randoms"):
                    brs.append(p["brawler"])
                    if who != "team":
                        holder = p.get("name")
            nm, quip = BADGES[bid]
            pool["badge:%s:%s:%s" % (bid, g["time"], who)] = {
                "type": "badge", "rarity": rar, "close": close, "side": "good" if bid in GOOD_BADGES else "bad",
                "d": {"badge": bid, "name": nm, "quip": quip, "who": who,
                      "holder": "Team" if who == "team" else (holder or "Random"),
                      "kind": "team" if who == "team" else who_kind(who) if who != "randoms" else "random",
                      "brawlers": brs, "map": g["map"], "mode": g["mode"], "time": g["time"],
                      "result": g["result"], "earned": counts[bid], "rate": round(100 * rate, 1)},
            }

    # --- player cards: the two of us (FIFA-style ratings) + every random teammate
    for c in stats.get("cards", {}).get("cards", []):
        ovr = c.get("ovr") or 0
        rar = "mythic" if ovr >= 85 else "legendary" if ovr >= 75 else "epic" if ovr >= 65 else "rare"
        prof = c.get("profile") or {}
        pool["player:" + c["who"]] = {
            "type": "player", "rarity": rar, "close": min(1.0, max(0.0, ((ovr - 65) % 10) / 10)), "side": "good",
            "d": {"name": prof.get("name") or names.get(c["who"]), "tag": c["who"], "kind": who_kind(c["who"]),
                  "ovr": ovr, "title": c.get("title"), "icon": prof.get("icon"),
                  "rank": prof.get("rankedRankName"), "best": prof.get("highestAllTimeRankedRankName"),
                  "trophies": prof.get("trophies"), "games": c.get("games"),
                  "ratings": {k: v.get("rating") for k, v in (c.get("ratings") or {}).items()},
                  "showcase": c.get("showcase") or (c.get("top") or [None])[0]},
        }
    # --- rival cards: the duo's record against an enemy brawler (they always queue together)
    sp0 = (stats.get("players") or [None])[0]
    if sp0:
        tot = sp0.get("totals", {})
        p0 = tot.get("wins", 0) / max(1, tot.get("wins", 0) + tot.get("losses", 0))
        duo_name = " & ".join(n for n in (names.get(t) for t in tracked) if n) or "The Duo"
        for m in sp0.get("matchups", []):
            w, l = m.get("wins", 0), m.get("losses", 0)
            if w + l < 3:
                continue
            z = winz(w, l, p0)
            rar, close = tier_from_z(z)
            pool["rival:duo:%s" % m["id"]] = {
                "type": "rival", "rarity": rar, "close": close, "side": "good" if z >= 0 else "bad",
                "d": {"brawler": {"id": m["id"], "name": m["name"]}, "name": duo_name, "kind": "duo",
                      "wins": w, "losses": l, "games": m.get("games"), "winPct": pct(w, l)}}

    # --- nemesis cards: opponents who starred or went off against us in a loss
    nem = []
    for g in games:
        if g.get("result") != "defeat" or g.get("short"):
            continue
        for e in g.get("enemies", []):
            score = (e.get("damage") or 0) / 1000 + 4 * (e.get("kills") or 0) - 2 * (e.get("deaths") or 0) + (15 if e.get("star") else 0)
            nem.append((score, g, e))
    if nem:
        tails = tail_rank([x[0] for x in nem])
        for (score, g, e), (t, side) in zip(nem, tails):
            if side == "bad":
                continue        # only the scary ones
            rar, close = tier_from_tail(t * 2, TAIL_CUTS)
            pool["nemesis:%s:%s" % (g["time"], e.get("tag"))] = {
                "type": "nemesis", "rarity": rar, "close": close, "side": "good",
                "d": {"name": e.get("name"), "tag": e.get("tag"), "kind": "enemy", "brawler": e["brawler"], "map": g["map"],
                      "mapId": map_ids.get((g["map"], g["mode"])), "mode": g["mode"], "modeId": g.get("modeId"), "time": g["time"],
                      "kills": e.get("kills"), "deaths": e.get("deaths"), "damage": e.get("damage"), "star": bool(e.get("star"))}}

    # --- duo combo cards: the two of us on a brawler pair
    duo = stats.get("duo", {})
    dt = duo.get("totals", {})
    p0 = dt.get("wins", 0) / max(1, dt.get("wins", 0) + dt.get("losses", 0)) if dt else 0.45
    pn = [names.get(t) for t in tracked]
    for pr in duo.get("pairs", []):
        w, l = pr.get("wins", 0), pr.get("losses", 0)
        if pr.get("games", 0) < 2:
            continue
        z = winz(w, l, p0)
        rar, close = tier_from_z(z) if (w + l) >= 3 else ("common", 0.0)
        pool["duo:%s:%s" % (pr["id"], pr["id2"])] = {
            "type": "duo", "rarity": rar, "close": close, "side": "good" if z >= 0 else "bad",
            "d": {"b1": {"id": pr["id"], "name": pr["name"]}, "b2": {"id": pr["id2"], "name": pr["name2"]},
                  "n1": pn[0] if pn else None, "n2": pn[1] if len(pn) > 1 else None,
                  "wins": w, "losses": l, "games": pr.get("games"), "winPct": pct(w, l)}}

    # --- record book: top 3 of each single-game record
    LABELS = {"zone": "Most time in the zone", "stars": "Most bounty stars", "kills": "Most kills", "deaths": "Most deaths",
              "damage": "Most damage", "damageLow": "Least damage", "noDeathKills": "Most kills, zero deaths", "dpkHigh": "Most damage per kill",
              "dpkLow": "Least damage per kill", "healing": "Most healing", "perfBest": "Best game ever", "perfWorst": "Worst game ever",
              "safe": "Most safe damage", "killsLoss": "Most kills in a loss", "deathsWin": "Most deaths in a win",
              "fastWin": "Fastest win", "fastLoss": "Fastest loss", "teamKills": "Most team kills"}
    BAD = {"deaths", "damageLow", "dpkHigh", "perfWorst", "fastLoss", "deathsWin"}
    for rk, rv in (stats.get("records") or {}).items():
        if rk not in LABELS or not isinstance(rv, dict):
            continue
        for i, e in enumerate((rv.get("top") or [])[:3]):
            if not isinstance(e, dict) or not e.get("brawler"):
                continue
            who = e.get("who")
            pool["record:%s:%d" % (rk, i + 1)] = {
                "type": "record", "rarity": ["legendary", "epic", "rare"][i], "close": [0.9, 0.5, 0.2][i], "side": "bad" if rk in BAD else "good",
                "d": {"record": rk, "label": LABELS[rk], "rank": i + 1, "value": e.get("value"), "name": names.get(who) or ("Random" if who == "randoms" else who),
                      "kind": who_kind(who) if who and who.startswith("#") else "random", "brawler": e["brawler"], "map": e.get("map"),
                      "mode": e.get("mode"), "time": e.get("time"), "result": e.get("result"),
                      "kills": e.get("kills"), "deaths": e.get("deaths"), "damage": e.get("damage"), "duration": e.get("duration")}}

    # --- mode cards: the duo's record in each mode
    md = {}
    for g in games:
        r = md.setdefault(g["mode"], {"w": 0, "l": 0, "modeId": g.get("modeId"), "br": {}})
        r["w"] += g["result"] == "victory"
        r["l"] += g["result"] == "defeat"
        for pl in g.get("ours", []):
            if pl.get("tag") in tracked:
                r["br"].setdefault(pl["brawler"]["id"], [pl["brawler"], 0])[1] += 1
    tw = sum(r["w"] for r in md.values()); tl = sum(r["l"] for r in md.values())
    p0 = tw / max(1, tw + tl)
    for m, r in md.items():
        z = winz(r["w"], r["l"], p0)
        rar, close = tier_from_z(z * 1.6)
        top = max(r["br"].values(), key=lambda x: x[1])[0] if r["br"] else None
        pool["mode:" + m] = {"type": "mode", "rarity": rar, "close": close, "side": "good" if z >= 0 else "bad",
                             "d": {"mode": m, "modeId": r["modeId"], "wins": r["w"], "losses": r["l"], "games": r["w"] + r["l"],
                                   "winPct": pct(r["w"], r["l"]), "top": top}}

    rnd = {}
    for g in games:
        for p in g.get("ours", []):
            if p.get("tag") in tracked or not p.get("grade"):
                continue
            r = rnd.setdefault(p["tag"], {"name": p.get("name"), "games": 0, "wins": 0, "losses": 0, "ovr": 0,
                                          "kills": 0, "deaths": 0, "damage": 0, "stars": 0, "br": {}})
            r["games"] += 1
            r["wins"] += g["result"] == "victory"
            r["losses"] += g["result"] == "defeat"
            r["ovr"] += p["grade"]["ovr"]
            r["kills"] += p.get("kills") or 0
            r["deaths"] += p.get("deaths") or 0
            r["damage"] += p.get("damage") or 0
            r["stars"] += 1 if p.get("star") else 0
            bk = p["brawler"]["id"]
            r["br"].setdefault(bk, [p["brawler"], 0])[1] += 1
    tags = list(rnd)
    tails = tail_rank([rnd[t]["ovr"] / rnd[t]["games"] for t in tags])
    for tag, (t, side) in zip(tags, tails):
        r = rnd[tag]
        rar, close = tier_from_tail(t, {"mythic": 0.01, "legendary": 0.04, "epic": 0.1, "rare": 0.28})
        if r["games"] >= 3 and RANK[rar] < RANK["epic"]:
            rar, close = "epic", 0.3
        top = max(r["br"].values(), key=lambda x: x[1])[0]
        pool["player:" + tag] = {
            "type": "player", "rarity": rar, "close": close, "side": side,
            "d": {"name": r["name"], "tag": tag, "kind": "random", "ovr": round(r["ovr"] / r["games"]),
                  "games": r["games"], "wins": r["wins"], "losses": r["losses"],
                  "kd": round(r["kills"] / r["deaths"], 2) if r["deaths"] else None,
                  "avgDmg": round(r["damage"] / r["games"]), "stars": r["stars"], "showcase": top},
        }
    return pool


# ---------------------------------------------------------------- crowns engine

LEDGER = os.path.join(ROOT, "docs", "ledger.json")
POOL_OUT = os.path.join(ROOT, "docs", "pool.json")
EARN_OUT = os.path.join(ROOT, "docs", "earnings.json")
EMPTY_LEDGER = {"v": 1, "spent": 0, "sold": 0, "cards": [], "serials": {}, "equip": [], "daily": {}, "log": []}


def add_rookies(pool, stats):
    """RC: a player's brawler with 5 or fewer tracked games (and performances on it)."""
    games_on = {}
    for sp in stats.get("players", []):
        for b in sp.get("brawlers", []):
            games_on[(sp["player"], b["id"])] = b.get("games", 0)
    for k, t in pool.items():
        d = t["d"]
        rc = False
        if t["type"] == "brawler":
            rc = (d.get("games") or 0) <= 5
        elif t["type"] == "perf" and d.get("kind") in ("me", "partner"):
            rc = games_on.get((d.get("tag"), d["brawler"]["id"]), 99) <= 5
        t["rc"] = rc


def number_cards(pool, state):
    nums = state.setdefault("nums", {})
    nxt = max(nums.values() or [0]) + 1
    order = {"player": 0, "brawler": 1, "map": 2, "mode": 3, "duo": 4, "rival": 5, "perf": 6, "team": 7, "badge": 8, "record": 9, "nemesis": 10}
    for k in sorted(pool, key=lambda k: (order.get(pool[k]["type"], 9), k)):
        if k not in nums:
            nums[k] = nxt
            nxt += 1
        pool[k]["n"] = nums[k]


def crowns_from_wins(games, ledger, since):
    wins = sorted((g for g in games if g.get("result") == "victory" and (not since or g["time"] >= since)),
                  key=lambda g: g["time"])
    eq = sorted(ledger.get("equip", []), key=lambda e: e.get("time", ""))
    total, recent = 0.0, []
    for g in wins:
        boost = 1.0
        for e in eq:
            if e.get("time", "") <= g["time"]:
                boost = e.get("boost") or 1.0
            else:
                break
        total += boost
        recent.append({"time": g["time"], "map": g["map"], "mode": g["mode"], "crowns": round(boost, 2)})
    cur = (eq[-1].get("boost") or 1.0) if eq else 1.0
    return len(wins), round(total, 2), cur, recent[-25:]


def apply_name_overrides(doc, games, overrides):
    """Show a tracked player under a chosen name everywhere (config nameOverrides: {tag: name}).
    Replaces every in-game name that tag has used, including inside sentences like "X's 15-game record"."""
    if not overrides:
        return doc
    olds = {}
    for g in games:
        for side in ("ours", "theirs", "enemies"):
            for p in g.get(side, []) or []:
                t, n = p.get("tag"), p.get("name")
                if t in overrides and n and n != overrides[t]:
                    olds[n] = overrides[t]
    if not olds:
        return doc
    pat = re.compile("|".join(re.escape(o) for o in sorted(olds, key=len, reverse=True)), re.I)
    lower = {o.lower(): v for o, v in olds.items()}

    def fix(v):
        if isinstance(v, str):
            return pat.sub(lambda m: lower[m.group(0).lower()], v)
        if isinstance(v, list):
            return [fix(x) for x in v]
        if isinstance(v, dict):
            return {k: fix(x) for k, x in v.items()}
        return v
    return fix(doc)


def main():
    cfg = load_json(CONFIG, {})
    state = load_json(STATE, {})
    now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    if not os.path.exists(LEDGER):
        write_json(LEDGER, EMPTY_LEDGER)
    ledger = load_json(LEDGER, EMPTY_LEDGER)

    try:
        battles = fetch(cfg["source"]["battles"], "battles.json")
        stats = fetch(cfg["source"]["stats"], "stats.json")
    except Exception as e:
        print("::warning::Could not load ranked data: %s" % e)
        return 0

    games = battles.get("games", [])
    pool = build_pool(games, stats)
    for k in [k for k, t in pool.items() if t["type"] in (cfg.get("disabledCardTypes") or [])]:
        del pool[k]   # card types switched off in config.json (e.g. map cards)
    add_rookies(pool, stats)
    number_cards(pool, state)

    tracked = [p["player"] for p in stats.get("players", [])]
    names = {}
    for g in games:
        for p in g.get("ours", []):
            if p.get("tag") in tracked:
                names[p["tag"]] = p.get("name")

    n_wins, crowns, mult, recent = crowns_from_wins(games, ledger, cfg.get("packsFrom"))
    crowns = round(crowns + float(cfg.get("bonusCrowns") or 0), 2)   # one-off top-ups (config.json bonusCrowns)
    pool_doc = {
        "updated": now,
        "repo": os.environ.get("GITHUB_REPOSITORY") or cfg.get("repo"),
        "players": [{"tag": t, "name": names.get(t)} for t in tracked],
        "economy": cfg["economy"],
        "cards": {k: {"n": t["n"], "type": t["type"], "rarity": t["rarity"], "close": round(t["close"], 3),
                      "side": t["side"], "rc": t["rc"], "d": t["d"]} for k, t in pool.items()},
    }
    pool_doc = apply_name_overrides(pool_doc, games, cfg.get("nameOverrides"))
    for p in pool_doc["players"]:
        if p["tag"] in (cfg.get("nameOverrides") or {}):
            p["name"] = cfg["nameOverrides"][p["tag"]]
    old_pool = load_json(POOL_OUT, {})
    old_earn = load_json(EARN_OUT, {})
    earn_doc = {"updated": now, "wins": n_wins, "crowns": crowns, "multiplier": mult, "recent": recent,
                "games": len(games)}
    # only rewrite when something real changed, so we don't commit every 15 minutes
    if {k: v for k, v in old_pool.items() if k != "updated"} != {k: v for k, v in pool_doc.items() if k != "updated"}:
        write_json(POOL_OUT, pool_doc, compact=True)
    if {k: v for k, v in old_earn.items() if k != "updated"} != {k: v for k, v in earn_doc.items() if k != "updated"}:
        write_json(EARN_OUT, earn_doc)
    write_json(STATE, state)
    print("wins: %d, crowns earned: %s, multiplier: %sx, cards in pool: %d" % (n_wins, crowns, mult, len(pool)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
