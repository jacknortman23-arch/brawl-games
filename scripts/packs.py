#!/usr/bin/env python3
"""Brawl Packs engine.

Reads ranked games from the brawl-ranked2 site, turns every new win into packs
(times the equipped card's multiplier), rolls the cards, and writes
docs/collection.json for the page. Also handles "equip <card id>" requests
that come in as GitHub issues.

Env:
  SOURCE_DIR     read battles.json / stats.json from this folder instead of the URLs (local testing)
  EQUIP_REQUEST  issue title, e.g. "equip p12-8"
  EQUIP_BY       GitHub login of whoever asked (shown in the log)
  GITHUB_REPOSITORY  owner/repo (set by Actions), used for the Equip links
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


# ---------------------------------------------------------------- rolling

def weighted(rng, table):
    items = [(k, v) for k, v in table.items() if v > 0]
    total = sum(v for _, v in items)
    x = rng.random() * total
    for k, v in items:
        x -= v
        if x <= 0:
            return k
    return items[-1][0]


def pick_card(rng, by_tier, rarity, type_weights):
    """Pick a template of this rarity; if none exist, step down a tier."""
    for r in RARITIES[RANK[rarity]::-1]:
        types = {t: w for t, w in type_weights.items() if by_tier.get(r, {}).get(t)}
        if types:
            t = weighted(rng, types)
            return rng.choice(by_tier[r][t])
    return None


def price_of(tpl, finish, muts, cfg):
    p = cfg["prices"]["base"][tpl["rarity"]] * (1 + 0.8 * tpl.get("close", 0))
    if finish:
        p *= cfg["prices"]["finish"].get(finish, 1)
    mm = {m["id"]: m["mult"] for m in cfg["mutations"]["list"]}
    for m in muts:
        p *= mm.get(m, 1)
    return round(p, 2) if p < 100 else round(p)


def boost_of(price, cfg):
    b = cfg["boost"]
    if price <= b["freeBelow"]:
        return 1.0
    return round(min(b["max"], max(1.0, 1 + b["perDoubling"] * math.log2(price / b["freeBelow"]))), 2)


def roll_pack(seed, pack_id, pool, cfg):
    rng = random.Random(seed)
    by_tier = {}
    for k in sorted(pool):
        t = pool[k]
        by_tier.setdefault(t["rarity"], {}).setdefault(t["type"], []).append(k)
    pc = cfg["pack"]
    mc = cfg["mutations"]
    mut_table = {m["id"]: m["weight"] for m in mc["list"]}
    cards = []
    n = pc["normalCards"] + 1
    for slot in range(1, n + 1):
        special = slot == n
        rarity = weighted(rng, pc["specialOdds"] if special else pc["normalOdds"])
        key = pick_card(rng, by_tier, rarity, pc["typeWeights"])
        if not key:
            continue
        tpl = pool[key]
        finish = weighted(rng, pc["specialFinish"]) if special else None
        muts = []
        if rng.random() < (mc["chanceSpecial"] if special else mc["chanceNormal"]):
            muts.append(weighted(rng, mut_table))
            if rng.random() < mc["doubleChance"]:
                second = weighted(rng, {k: v for k, v in mut_table.items() if k != muts[0]})
                muts.append(second)
        price = price_of(tpl, finish, muts, cfg)
        cards.append({"uid": "p%d-%d" % (pack_id, slot), "key": key, "rarity": tpl["rarity"],
                      "finish": finish, "muts": muts, "price": price, "boost": boost_of(price, cfg),
                      "special": special})
    return cards


def snapshot_id(key, tpl):
    h = hashlib.sha1(json.dumps([key, tpl["rarity"], tpl["d"]], sort_keys=True).encode()).hexdigest()[:8]
    return h


# ---------------------------------------------------------------- main

def main():
    cfg = load_json(CONFIG, {})
    state = load_json(STATE, {"processed": [], "tokens": 0.0, "nextPack": 1, "equipped": None, "log": []})
    col = load_json(OUT, {"packs": [], "tpl": {}})
    col.setdefault("packs", [])
    col.setdefault("tpl", {})
    now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    cards_by_uid = {c["uid"]: c for p in col["packs"] for c in p["cards"]}

    # 1) equip request from an issue
    req = (os.environ.get("EQUIP_REQUEST") or "").strip()
    reply = None
    if req:
        m = re.search(r"\b(p\d+-\d+)\b", req)
        if req.lower().startswith("unequip"):
            state["equipped"] = None
            state["log"].append({"time": now, "by": os.environ.get("EQUIP_BY"), "unequip": True})
            reply = "Unequipped. Wins are back to 1x."
        elif m and m.group(1) in cards_by_uid:
            c = cards_by_uid[m.group(1)]
            state["equipped"] = c["uid"]
            state["log"].append({"time": now, "by": os.environ.get("EQUIP_BY"), "uid": c["uid"]})
            reply = "Equipped %s (%s, $%s). Every win now earns %sx packs." % (
                c["uid"], c["rarity"], c["price"], c["boost"])
        else:
            reply = "Couldn't find that card. Use the Equip button on the site so the title has the card id (like `equip p12-8`)."
        print(reply)
        if os.environ.get("GITHUB_OUTPUT"):
            with open(os.environ["GITHUB_OUTPUT"], "a") as f:
                f.write("reply=" + reply.replace("\n", " ") + "\n")

    # 2) new wins -> packs
    try:
        battles = fetch(cfg["source"]["battles"], "battles.json")
        stats = fetch(cfg["source"]["stats"], "stats.json")
    except Exception as e:  # source down: keep everything as is
        print("::warning::Could not load ranked data: %s" % e)
        battles, stats = None, None

    new_packs = 0
    if battles:
        games = battles.get("games", [])
        processed = set(state["processed"])
        since = cfg.get("packsFrom")
        wins = sorted((g for g in games if g.get("result") == "victory" and g["time"] not in processed
                       and (not since or g["time"] >= since)), key=lambda g: g["time"])
        pool = build_pool(games, stats) if wins else {}
        for g in wins:
            eq = cards_by_uid.get(state.get("equipped"))
            mult = eq["boost"] if eq else 1.0
            state["tokens"] = round(state.get("tokens", 0) + mult, 4)
            first = True
            while state["tokens"] >= 1:
                state["tokens"] = round(state["tokens"] - 1, 4)
                pid = state["nextPack"]
                state["nextPack"] += 1
                seed = "%s|%d" % (g["time"], pid)
                cards = roll_pack(seed, pid, pool, cfg)
                for c in cards:
                    tpl = pool[c["key"]]
                    sid = snapshot_id(c["key"], tpl)
                    if sid not in col["tpl"]:
                        col["tpl"][sid] = {"type": tpl["type"], "side": tpl["side"], "close": round(tpl["close"], 3),
                                           "d": tpl["d"]}
                    c["t"] = sid
                    del c["key"]
                    cards_by_uid[c["uid"]] = c
                ours = [p for p in g.get("ours", []) if p.get("who") != "randoms"]
                col["packs"].append({
                    "id": pid, "time": now, "bonus": not first, "mult": mult,
                    "win": {"time": g["time"], "map": g["map"], "mode": g["mode"],
                            "brawlers": [p["brawler"] for p in ours]},
                    "cards": cards,
                })
                first = False
                new_packs += 1
            state["processed"].append(g["time"])

    # 3) write out
    eq = cards_by_uid.get(state.get("equipped"))
    total_wins = len(state["processed"])
    col.update({
        "updated": now,
        "repo": os.environ.get("GITHUB_REPOSITORY") or col.get("repo"),
        "equipped": state.get("equipped"),
        "multiplier": eq["boost"] if eq else 1.0,
        "tokens": state.get("tokens", 0),
        "wins": total_wins,
        "equipLog": state["log"][-20:],
        "mutations": {m["id"]: {"name": m["name"], "mult": m["mult"]} for m in cfg["mutations"]["list"]},
        "finishes": cfg["prices"]["finish"],
        "odds": {"normal": cfg["pack"]["normalOdds"], "special": cfg["pack"]["specialOdds"],
                 "finish": cfg["pack"]["specialFinish"], "normalCards": cfg["pack"]["normalCards"],
                 "mutNormal": cfg["mutations"]["chanceNormal"], "mutSpecial": cfg["mutations"]["chanceSpecial"]},
        "prices": cfg["prices"]["base"],
        "boostCfg": cfg["boost"],
    })
    state["log"] = state["log"][-200:]
    write_json(STATE, state)
    write_json(OUT, col, compact=True)
    print("wins processed: %d, new packs: %d, total packs: %d, multiplier: %sx" % (
        total_wins, new_packs, len(col["packs"]), col["multiplier"]))


if __name__ == "__main__":
    sys.exit(main())
