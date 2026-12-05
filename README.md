# Seoul Redevelopment Map (seoul-redev-progress)

[한국어](README_KO.md)

A map of every redevelopment, reconstruction, Speedy Integrated Planning (신속통합기획) and Moa Town zone in Seoul — what stage each one is at, what land in it has been trading for, and what is around it (subway, new rail lines, schools, public auction listings).

An optional layer adds about 820 small-scale projects (street-block housing, voluntary housing, small reconstruction and redevelopment) from the city boundary data. Speedy Integrated Planning candidates not yet in the boundary data are shown as a point at their representative lot: 24 confirmed by Seoul press releases, and 13 that only appear in the city's project list, marked "needs confirmation".

**Live:** https://seoul-redev-progress.50vibelog.workers.dev

![Map view](docs/images/screen-map.png)

## Features

- **Map view** — About 730 zones drawn from official boundaries, colored by stage group (candidate · designated · association/permits · management disposal · construction). Label boxes show type, stage, and land price per pyeong.
- **Subway diagram view** — operating subway lines redrawn straight and at 45°, with the zones within 500 m / 900 m of each station.
- **Zone detail**
  - *Trades* tab: median land price per pyeong by building age (last 24 months), yearly trend since 2006, and the trade list with lot numbers (cancelled trades struck through; no building names or unit numbers).
  - *Progress* tab: stage timeline from the official data plus changes confirmed later in Seoul gazette notices, marked with their source.
- **News** — gazette and news items, each marked *confirmed*, *checking*, or *differs from official data* after a manual fact-check against primary sources.
- **Compare** — up to four zones side by side; the selection lives in the URL.
- **Layers** — operating subway, planned rail lines (from [seoul-rail-progress](https://seoul-rail-progress.vercel.app)), schools, and public auction listings (from [sudogwon-onbid](https://github.com/daehyub71/sudogwon-onbid)).

| Subway diagram | News |
|---|---|
| ![Subway diagram](docs/images/screen-metro.png) | ![News](docs/images/screen-news.png) |

## How the data is kept honest

- Stage values come only from official data (Seoul Open Data Plaza) or from changes confirmed in a Seoul or district gazette notice. News and videos never change a stage by themselves.
- The official as-of date is always shown, and later confirmed changes are shown separately with a link to the notice.

## Data sources

| Data | Source | License |
|---|---|---|
| Zone status (Excel) | Seoul Open Data Plaza OA-22856 | No restriction |
| Zone boundaries (SHP) | Seoul Open Data Plaza OA-22712 (Seoul Plan+) | No restriction; reference only |
| Real-estate trades 2024– | Seoul Open Data Plaza OA-21275 | No restriction |
| Real-estate trades 2006–2023 | Ministry of Land (MOLIT) open API via data.go.kr | No restriction |
| Subway lines and stations | OpenStreetMap contributors | ODbL |
| Schools | data.go.kr 15021148 | No restriction |
| Gazette notices | Seoul gazette (news.seoul.go.kr/citybuild) | Official notices |

Raw downloads stay outside the repository (`~/.cache/seoul-redev-progress/`). Trade files for the site are published to the `data` branch as a single overwritten commit.

## Tech stack

- Pipeline: Python 3.11+ standard library only · pytest · ruff · mypy
- Web: Next.js 16 (static export) · TypeScript strict · Tailwind CSS 4 · react-leaflet 5 · supercluster · Vitest
- Weekly run: macOS launchd (Friday 10:00)
- No server or database

## Run locally

```bash
# pipeline (needs API keys in .env.local: SEOUL_OPENAPI_KEY, DATA_GO_KR_KEY)
python3 -m venv venv && venv/bin/pip install -r requirements-dev.txt
venv/bin/python -m pipeline.fetch
venv/bin/python -m pipeline.zones
venv/bin/python -m pipeline.build

# web
cd web
npm install
npm run build      # prepare-data (downloads rail + auction data) then next build
npm run dev
```

Checks: `scripts/verify.sh all` (lint · types · tests · data checks · web build).

## Structure

```
pipeline/   data collection, matching, fact-check records, trades, subway diagram
tests/      pytest
data/       generated zone data committed to main (trades go to the data branch)
research/   collected leads and fact-check records
web/        Next.js site (scripts/prepare.ts builds public/data/site.json)
scripts/    verify.sh, weekly_update.sh, publish_data.sh
docs/       SPEC · PLAN · DESIGN · TASKS
```
