# Tiny Competitor Watch

Tracks the last 30 days of competitor launches, price changes, funding and customer reviews for Tiny's companies, and tells you what it means and what to do.

Builds on [Tiny Portfolio Pulse](https://github.com/jonathanwarr/tiny-portfolio-pulse), which reads what Tiny's own customers are saying. Pulse looks inward; Competitor Watch looks outward.

## What it does

- **Run full portfolio:** checks Letterboxd, Serato, AeroPress, Dribbble and Creative Market against 15 competitors. The company facing the biggest competitor move goes on top, fully open. The rest sit below as collapsed rows, sorted by priority.
- **Check one:** runs a single company and shows its full report.

Every report leads with **what to do this week**, then:
- **Competitor moves:** launches, price changes, funding, acquisitions and partnerships, each tagged by type and materiality (high, medium, low), with source links
- **How they compare:** each competitor's App Store rating, Reddit activity, top complaint and top praise
- **Openings and threats:** where competitors' customers are unhappy about something the Tiny company does well, or the reverse

## Competitors tracked

| Tiny company | Competitors |
|---|---|
| Letterboxd | Trakt, SIMKL, Moviebase |
| Serato | djay, rekordbox, Traktor |
| AeroPress | Delter Coffee Press, Hario V60, Clever Dripper |
| Dribbble | Behance, Layers, Contra |
| Creative Market | Envato, Design Cuts, Adobe Stock |

Edit `api/data/competitors.json` to change them.

## How it works

1. **Collect** (`collect_competitors.py`, run by hand)
   - News from the last 30 days (Firecrawl search)
   - Reddit posts about each competitor (Firecrawl's Reddit provider)
   - Each competitor's key page compared with an archived copy from about 30 days ago (Wayback Machine). Claude describes what changed; a change only counts if its quoted text is really on the page.
   - Saved to `api/data/snapshot.json`. The website reads this file, so **visitors never spend Firecrawl credits.** One full collection is about 70 credits.
2. **Analyze** (live, when you press Run)
   - App Store reviews for the Tiny company and its competitors are pulled live (free)
   - One Claude call per company: drops irrelevant news, groups articles about the same event, rates materiality, finds complaints, praise, openings and threats, and suggests one action when justified
3. **Check** (Python)
   - Every move must cite a real article or a verified page change, or it's dropped
   - Every count is computed from the data, not written by the model
   - Status follows fixed rules:

| Status | Rule |
|---|---|
| **Needs attention** | A competitor move rated high |
| **Watch** | A competitor move rated medium |
| **Quiet** | No material competitor moves |

## Run it locally

Needs Python 3.10+, an Anthropic API key and a Firecrawl API key. No packages to install (standard library only).

```bash
cp .env.example .env              # then add your keys
python3 collect_competitors.py    # ~70 Firecrawl credits; or: python3 collect_competitors.py Serato
python3 serve.py                  # open http://localhost:8000
```

## Deploy to Vercel

1. Commit `api/data/snapshot.json` after collecting, and push.
2. Import the repo into Vercel (Framework preset: Other).
3. Add environment variables: `ANTHROPIC_API_KEY` and `DEMO_ACCESS_CODE` (optional). The Firecrawl key isn't needed on Vercel, since only the collect script uses it.
4. To refresh competitor data: run the collect script, commit the new snapshot, push.

## Project structure

```
public/index.html          The page
api/_lib.py                Live analysis: App Store + snapshot + Claude, with Python checks
api/_common.py             Shared helpers (Claude, App Store, Firecrawl, settings)
api/run.py                 POST /api/run
api/brief.py               GET  /api/brief
api/data/competitors.json  Who competes with whom, and what to watch
api/data/snapshot.json     Saved competitor news, Reddit posts and page checks
api/data/tiny_reddit.json  Reddit posts about the Tiny companies (from Portfolio Pulse)
collect_competitors.py     The collect step (uses Firecrawl)
serve.py                   Local server (reads .env)
```

## Limitations

- **Competitor data is a snapshot.** News, Reddit and page checks are as of the last collection, shown on every report. App Store reviews are live.
- **Page checks depend on the Wayback Machine** having an archived copy from 14 to 60 days ago. Pages without one are marked "no archived copy."
- **Not every company has an app.** AeroPress, Dribbble and Creative Market (and several competitors) have none, so their customer voice comes from Reddit, and the App Store column is hidden when nobody in a comparison has an app.
- **Small brands get little coverage.** Some competitors have no app and little news, so their reports are thin.
- **News search is noisy for common names.** Claude drops items that aren't really about the competitor, and every kept move links to its sources so you can check.

## What's next

- A weekly scheduled collection, with an email when a high-materiality move appears
- Saved history, so price and page changes are tracked week over week instead of against archives
- More sources: Google Play, job postings (a hiring spike often comes before a launch), changelogs

Built by Jonathan Warr with Claude.
