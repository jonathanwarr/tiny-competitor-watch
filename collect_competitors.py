"""
Tiny Competitor Watch: collect step
-----------------------------------
Gathers the competitor data that costs Firecrawl credits and saves it as
api/data/snapshot.json. The website reads this snapshot, so visitors never
spend your Firecrawl credits. Run it whenever you want fresh competitor data.

For each competitor in api/data/competitors.json:
  1. News from the last 30 days     (Firecrawl search, news)          ~2 credits
  2. Reddit posts from the last 30 days (Firecrawl Reddit provider)    ~2 credits
  3. Key page vs. an archived copy from ~30 days ago, if one exists
     (Firecrawl scrape x2, archive from the Wayback Machine)          ~2 credits
     Claude describes what changed; Python keeps only changes whose quoted
     text really appears on the page.

Setup:  .env with ANTHROPIC_API_KEY and FIRECRAWL_API_KEY
Run:    python3 collect_competitors.py               (all ~15 competitors, ~70 credits)
        python3 collect_competitors.py Serato        (one company only)
        python3 collect_competitors.py --fill-gaps   (only re-fetch parts that failed last time)
"""

import hashlib
import json
import os
import re
import sys
import time
import urllib.parse
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "api"))
import _common as C  # noqa: E402

C.load_env()

MAX_REDDIT = 25
MAX_NEWS = 10
PAGE_CHARS = 9000
BASELINE_MIN_DAYS, BASELINE_MAX_DAYS = 14, 60   # archived copy must be this old
credits = {"used": 0}


def spent(n):
    try:
        credits["used"] += int(n or 0)
    except (TypeError, ValueError):
        pass


def short_id(prefix, s):
    return f"{prefix}-{hashlib.sha1(s.encode()).hexdigest()[:10]}"


# ---------------------------------------------------------------------------
# 1. News
# ---------------------------------------------------------------------------

REL = re.compile(r"(\d+)\s+(minute|hour|day|week|month)s?\s+ago", re.I)


def parse_news_date(text):
    """News dates come back as '3 days ago' or 'Nov 12, 2026'. Returns an ISO date or None."""
    if not text:
        return None
    m = REL.search(text)
    if m:
        n, unit = int(m.group(1)), m.group(2).lower()
        delta = {"minute": timedelta(minutes=n), "hour": timedelta(hours=n), "day": timedelta(days=n),
                 "week": timedelta(weeks=n), "month": timedelta(days=30 * n)}[unit]
        return (C.now() - delta).isoformat()
    for fmt in ("%b %d, %Y", "%B %d, %Y", "%Y-%m-%d", "%d %b %Y"):
        try:
            return datetime.strptime(text.strip(), fmt).replace(tzinfo=timezone.utc).isoformat()
        except ValueError:
            pass
    return None


def collect_news(comp):
    res = C.firecrawl("search", {"query": comp["news_query"], "sources": [{"type": "news"}],
                                 "tbs": "qdr:m", "limit": MAX_NEWS})
    spent(res.get("creditsUsed"))
    out = []
    for n in (res.get("data") or {}).get("news", []) or []:
        if not n.get("url") or not n.get("title"):
            continue
        out.append({"id": short_id("nw", n["url"]), "source": "news", "title": n["title"],
                    "url": n["url"], "date_text": n.get("date"), "date": parse_news_date(n.get("date")),
                    "snippet": (n.get("snippet") or "")[:600]})
    return out


# ---------------------------------------------------------------------------
# 2. Reddit
# ---------------------------------------------------------------------------

def collect_reddit(comp):
    res = C.firecrawl("scrape", {"alexandria": {
        "provider": "scrapecreators", "capability": "reddit/search-posts",
        "options": {"query": comp["reddit_query"], "sort": "relevance", "timeframe": "month", "trim": True}}})
    spent((res.get("data") or {}).get("creditsCost") or res.get("creditsCost"))
    blocks = (res.get("data") or {}).get("alexandria") or []
    posts = []
    for b in blocks:
        posts += ((b.get("data") or {}).get("posts") or [])
    cut, out = C.cutoff(), []
    for p in posts:
        ts = p.get("created_utc") or p.get("created")
        if not ts:
            continue
        dt = datetime.fromtimestamp(ts, tz=timezone.utc)
        if dt < cut:
            continue
        link = p.get("permalink") or ""
        out.append({"id": f"rd-{p.get('id')}", "source": "reddit", "title": p.get("title") or "",
                    "text": (p.get("selftext") or "")[:1500], "subreddit": p.get("subreddit", ""),
                    "score": p.get("score", 0), "comments": p.get("num_comments", 0), "date": dt.isoformat(),
                    "url": ("https://www.reddit.com" + link) if link.startswith("/")
                    else f"https://www.reddit.com/r/{p.get('subreddit')}/comments/{p.get('id')}/"})
    return out[:MAX_REDDIT]


# ---------------------------------------------------------------------------
# 3. Key page vs archived copy
# ---------------------------------------------------------------------------

def clean_markdown(md):
    md = re.sub(r"!\[[^\]]*\]\([^)]*\)", " ", md or "")          # images
    md = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", md)              # links -> text
    keep = [ln for ln in md.splitlines() if "cookie" not in ln.lower() and not ln.strip().startswith("|")]
    return re.sub(r"[ \t]+", " ", "\n".join(keep)).strip()[:PAGE_CHARS]


def scrape_markdown(url):
    res = C.firecrawl("scrape", {"url": url, "formats": ["markdown"], "onlyMainContent": True, "maxAge": 0})
    data = res.get("data") or {}
    spent((data.get("metadata") or {}).get("creditsUsed"))
    return clean_markdown(data.get("markdown") or "")


def find_baseline(url):
    target = (C.now() - timedelta(days=C.DAYS_BACK)).strftime("%Y%m%d")
    res = C.http_json("https://archive.org/wayback/available?" +
                      urllib.parse.urlencode({"url": url, "timestamp": target}), timeout=30, retries=3)
    snap = (res.get("archived_snapshots") or {}).get("closest")
    if not snap or snap.get("status") != "200":
        return None
    ts = snap["timestamp"]
    taken = datetime.strptime(ts[:8], "%Y%m%d").replace(tzinfo=timezone.utc)
    age = (C.now() - taken).days
    if not (BASELINE_MIN_DAYS <= age <= BASELINE_MAX_DAYS):
        return None
    return {"timestamp": ts, "date": taken.isoformat(), "url": f"https://web.archive.org/web/{ts}/{url}"}


PAGE_PROMPT = """Compare two versions of {name}'s page {url}.
BEFORE is an archived copy from {before_date}. AFTER is the page today.

List only MATERIAL changes a competitor would care about:
- pricing: plans, prices, trials, free tiers
- product: a new version, launch, major feature or product line
- positioning: a clearly new headline claim or target customer
Ignore wording tweaks, layout, images, cookie and newsletter text.

For each change, quote the exact supporting text from AFTER (max 20 words),
and from BEFORE if the change replaces something (else "").
Respond with JSON only: {{"changes": [{{"type": "pricing|product|positioning",
"summary": "one plain sentence", "after_quote": "...", "before_quote": "..."}}]}}
Return {{"changes": []}} if nothing material changed.

BEFORE:
{before}

AFTER:
{after}
"""


def collect_page(comp):
    url = comp.get("watch_url")
    if not url:
        return {"status": "not_tracked"}
    base = find_baseline(url)
    if not base:
        return {"status": "no_baseline", "url": url}
    before, after = scrape_markdown(base["url"]), scrape_markdown(url)
    if not before or not after:
        return {"status": "error", "url": url, "error": "page came back empty"}
    if C.norm(before) == C.norm(after):
        return {"status": "unchanged", "url": url, "before_date": base["date"], "changes": []}
    result = C.parse_json(C.call_claude(PAGE_PROMPT.format(
        name=comp["name"], url=url, before_date=base["date"][:10], before=before, after=after), 2000))
    nb, na, changes = C.norm(before), C.norm(after), []
    for ch in result.get("changes", []):
        aq, bq = C.norm(ch.get("after_quote")), C.norm(ch.get("before_quote"))
        if aq and aq in na and (not bq or bq in nb):          # quotes must really be on the pages
            changes.append({"id": short_id("pg", url + ch.get("summary", "")), "type": ch.get("type", "other"),
                            "summary": ch.get("summary", ""), "after_quote": ch.get("after_quote"),
                            "before_quote": ch.get("before_quote") or ""})
    return {"status": "changed" if changes else "unchanged", "url": url, "archive_url": base["url"],
            "before_date": base["date"], "changes": changes}


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

def failed_parts(prev):
    """Which parts of a previous result errored or are missing."""
    if not prev:
        return {"news", "reddit", "page"}
    bad = {e.split(":", 1)[0] for e in prev.get("errors", [])}
    return bad | {k for k in ("news", "reddit", "page") if k not in prev}


def collect_competitor(company, comp, prev=None, fill_gaps=False):
    started, errors = time.time(), []
    todo = failed_parts(prev) if fill_gaps else {"news", "reddit", "page"}
    out = {"name": comp["name"], **({k: prev[k] for k in ("news", "reddit", "page") if prev and k in prev and k not in todo})}
    for key, fn in (("news", collect_news), ("reddit", collect_reddit), ("page", collect_page)):
        if key not in todo:
            continue
        try:
            out[key] = fn(comp)
        except Exception as e:
            out[key] = [] if key != "page" else {"status": "error", "error": str(e)}
            errors.append(f"{key}: {type(e).__name__}: {e}")
    out["errors"] = errors
    if fill_gaps and not todo:
        print(f"  {company:<16} {comp['name']:<20} already complete, skipped")
        return company, out
    page = out["page"].get("status")
    print(f"  {company:<16} {comp['name']:<20} news {len(out['news']):>2} · reddit {len(out['reddit']):>2} · "
          f"page {page}{' (' + str(len(out['page'].get('changes', []))) + ' changes)' if page == 'changed' else ''}"
          f"{'  ERR ' + '; '.join(errors) if errors else ''}  ({time.time() - started:.0f}s)")
    return company, out


def main():
    if not os.environ.get("FIRECRAWL_API_KEY") or not os.environ.get("ANTHROPIC_API_KEY"):
        sys.exit("Add FIRECRAWL_API_KEY and ANTHROPIC_API_KEY to .env first.")
    config = C.read_json("competitors.json")
    args = sys.argv[1:]
    fill_gaps = "--fill-gaps" in args
    only = [a for a in args if a != "--fill-gaps"] or list(config)
    unknown = [c for c in only if c not in config]
    if unknown:
        sys.exit(f"Unknown company: {', '.join(unknown)}. Choose from: {', '.join(config)}")

    path = os.path.join(C.DATA_DIR, "snapshot.json")
    snap = C.read_json("snapshot.json") if os.path.exists(path) else {"companies": {}}

    def previous(co, name):
        for c in (snap["companies"].get(co) or {}).get("competitors", []):
            if c["name"] == name:
                return c
        return None

    jobs = [(co, comp, previous(co, comp["name"])) for co in only for comp in config[co]["competitors"]]
    mode = "Filling gaps for" if fill_gaps else "Collecting"
    print(f"{mode} {len(jobs)} competitors for {', '.join(only)}…\n")
    with ThreadPoolExecutor(max_workers=2) as pool:   # gentle on Firecrawl's rate limit
        results = list(pool.map(lambda j: collect_competitor(j[0], j[1], j[2], fill_gaps), jobs))

    for co in only:
        snap["companies"][co] = {"collected_at": C.now().isoformat(),
                                 "competitors": [r for c, r in results if c == co]}
    snap["collected_at"] = C.now().isoformat()
    snap["window_days"] = C.DAYS_BACK
    with open(path, "w", encoding="utf-8") as f:
        json.dump(snap, f, ensure_ascii=False, indent=2)
    print(f"\nSaved api/data/snapshot.json · about {credits['used']} Firecrawl credits used")


if __name__ == "__main__":
    main()
