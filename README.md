# Brawl Packs

A pack-opening card game built on top of the [brawl-ranked2](https://github.com/yawoozee/brawl-ranked2) ranked stats. Every ranked win earns packs. Open them, build one shared collection, and equip your best card to earn more packs per win.

## How it works

- `.github/workflows/packs.yml` runs `scripts/packs.py` every 15 minutes, 5 minutes after the stats site updates. It skips overnight, like the stats site.
- The script reads `battles.json` and `stats.json` from the stats site (`config.json` → `source`). It needs no API key of its own.
- **Each new win** adds the current multiplier to a token count. Every whole token becomes a pack, and fractions carry over. Packs are rolled right there, seeded by the win and the pack number, and saved to `docs/collection.json`. Everyone sees the same packs and cards.
- **Opening** happens in the browser. Each device remembers which packs it has opened, so you and your partner each get to open every pack yourselves. The cards are the same either way.
- **Equipping** uses GitHub issues. The site's Equip button opens a new issue titled `equip p12-8`. The workflow picks it up, sets the shared equipped card, replies and closes the issue, and redeploys in about a minute. `unequip` sets it back to 1x. Anyone with a GitHub account can do this.

## Cards

Each pack has 7 normal cards plus 1 special card. The special card is at least Rare and always Holo or Full Art.

| Type | What's on it | What makes it rare |
|---|---|---|
| Performance | One player's game: brawler, map, K/D, damage, grade, Star Player. Includes random teammates. | How extreme the grade is, good or bad |
| Team (horizontal) | All three of us in one game | Combined grade, best or worst |
| Brawler | One player's record on a brawler: win %, K/D, avg damage | How far the win % is from normal, and over how many games |
| Map | Our win % on a map, plus our most-played brawlers there | Same as brawlers |
| Badge | One time a badge was earned (Alien, SGA, We Ass, …) | How rarely that badge happens |
| Player | YAWOOZEE and cozzlo FIFA-style cards, plus every random teammate | Rating; randoms you've played 3+ games with are at least Epic |

Rarity tiers are Common, Rare, Epic, Legendary and Mythic. Bad games are just as collectible as good ones. The very worst performances are Mythic too.

**Price** = base price for the rarity, up to 1.8x more near the extreme end of that rarity, then × finish (Holo ×2, Full Art ×3.5) × mutations (Gold ×2, Frozen ×2.5, Shadow ×3, Glitched ×4, Rainbow ×6, Diamond ×8, Void ×15).

**Win boost** of a card = `1 + 0.2 × log2(price / $2)`, between 1 and 5. A $75 card gives about ×2.0 and a $1,000 card about ×2.8.

All the odds and numbers live in `config.json`. Edit and push to change them. Changes only affect packs opened after that.

## Setup

1. Push this repo to GitHub, for example as `brawl-games`. It must be **public**, or the stats repo's files must be readable from it.
2. **Settings → Pages → Source: GitHub Actions.**
3. **Settings → Actions → General → Workflow permissions: Read and write.**
4. **Actions → Packs → Run workflow** once. The site goes up at `https://<you>.github.io/brawl-games/`.

`packsFrom` in `config.json` decides which wins count. It's `null` by default, so every win tracked so far is waiting as a pack.

## Local test

```bash
SOURCE_DIR=../brawl-ranked2/docs python3 scripts/packs.py
python3 -m http.server 8765 --directory docs
```

`EQUIP_REQUEST="equip p12-8"` simulates an equip.
