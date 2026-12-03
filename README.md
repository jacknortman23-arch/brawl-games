# Brawl Chrome · Ranked Packs

A card-ripping game built on the [brawl-ranked2](https://github.com/yawoozee/brawl-ranked2) ranked stats. Every ranked win pays **Crowns**. Spend Crowns on packs, rip them, and keep or sell what you pull. The wallet and binder are shared by everyone.

## How it plays

- **Crowns:** each ranked win pays 1 Crown × the equipped card's boost. Selling a card pays its value in Crowns.
- **Packs:** there are six tiers: Value 1, Retail 2, Blaster 5, Hobby 10, Jumbo 20 and Platinum 50. Each pack holds **one card**. The site tunes every tier so the average card is worth **0.95 Crowns per Crown spent**, so the house wins slowly and the big hits are where profit comes from.
- **Daily bundles:** a free Daily Drop every day, plus two discounted bundles that rotate. Each can be claimed once per day by anyone, and they reset at midnight Pacific.
- **Card types:** performances (you, your partner and random teammates), team cards (horizontal), brawler records, map records, badges and player cards.
- **Rarity:** Common, Rare, Epic, Legendary or Mythic, based on how extreme the card is. The best and the worst are both rare.
- **Parallels:** Refractor and Prism (not numbered), then Green /99, Gold /50, Orange /25, Black /10, Red /5 and SuperFractor 1/1. These are real print runs. When every Gold /50 of a card has been pulled, there are no more.
- **Inserts:** KAPOW!, Hall of Shame, Rising Stars, Home Turf, Gem Burst and Duo Dynasty.
- **Hits:** Match-Worn Relic, Certified Autograph and Patch Autograph.
- **Grading:** some cards come slabbed by Crown Grading, from 6 to a GEM MT 10.
- **RC:** a rookie logo for brawlers with 5 or fewer games.
- **Equip:** the equipped card's boost (based on its value, up to ×3) multiplies the Crowns from every win.

All the numbers live in `config.json` → `economy`. Edit and push to change them.

## How it works

- `.github/workflows/packs.yml` runs `scripts/engine.py` every 15 minutes, 5 minutes after the stats site updates, and skips overnight. It writes:
  - `docs/pool.json`: every card that can be pulled, with stats, set numbers and RC flags
  - `docs/earnings.json`: wins and Crowns earned, using the equip history
- `docs/ledger.json` is the shared wallet and binder. The page saves to it directly through the GitHub API, using a key pasted once per device (Connect button). Anyone without a key can still look around.
- Packs are rolled in the browser at purchase, and the card is saved as sealed before the rip. Serial numbers are reserved at that moment, so two people can never pull the same /5.

## Connecting a device

1. Signed in as the repo owner, create a fine-grained token: https://github.com/settings/personal-access-tokens/new
2. Repository access: **Only select repositories** → this repo.
3. Permissions: **Contents → Read and write**.
4. On the site, click **Connect** and paste it.

## Local test

```bash
SOURCE_DIR=../brawl-ranked2/docs python3 scripts/engine.py
python3 -m http.server 8765 --directory docs
# open http://localhost:8765/?local=1  (saves to this browser only)
```
