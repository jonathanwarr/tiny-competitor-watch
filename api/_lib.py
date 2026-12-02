"""
Tiny Competitor Watch: live analysis for one Tiny company.

Inputs:
  - Live App Store reviews (last 30 days) for the Tiny company and its competitors (free)
  - Saved snapshot: competitor news, Reddit posts and key-page changes (collected by
    collect_competitors.py, so visitors never spend Firecrawl credits)
  - Reddit posts about the Tiny company (snapshot from Portfolio Pulse)

Claude judges: which news is real and material, what each competitor's customers
complain about and praise, where the openings and threats are, and one action.
Python checks: every item Claude cites must exist, counts are computed, sources and
dates come from the data, and the status comes from fixed rules.
"""

import json
import os
import time
from concurrent.futures import ThreadPoolExecutor

import _common as C

MAX_TINY_ITEMS = 40
MAX_COMP_ITEMS = 35
MAX_TEXT = 400
RANK = {"high": 0, "medium": 1, "low": 2}
MOVE_TYPES = {"launch", "pricing", "funding", "acquisition", "partnership", "leadership", "other"}


def config():
    return C.read_json("competitors.json")


def snapshot():
    try:
        return C.read_json("snapshot.json")
    except FileNotFoundError:
        return {"companies": {}}


def tiny_reddit(company):
    try:
        items = C.read_json("tiny_reddit.json")["items"]
    except FileNotFoundError:
        return []
    return [{**i, "owner": company} for i in items if i["company"] == company]


def compact(i):
    return {"id": i["id"], "source": i["source"], "date": (i.get("date") or "")[:10],
            "rating": i.get("rating"), "title": i.get("title", ""),
            "text": (i.get("text") or i.get("snippet") or "")[:MAX_TEXT]}


def recent(items, n):
    return sorted(items, key=lambda i: i.get("date") or "", reverse=True)[:n]


PROMPT = """You are an operator at Tiny, a long-term holding company that owns {company}.
Your job: brief {company}'s leadership on what its competitors did in the last {days} days,
and what their customers are saying. Be concrete and skeptical.

You are given:
- TINY: recent App Store reviews and Reddit posts about {company} itself
- For each competitor: NEWS (headlines), PAGE_CHANGES (verified changes to their key page
  vs. ~30 days ago), and VOICE (their App Store reviews and Reddit posts)

Tasks:
1. MOVES: material things competitors did in the window: product launches, pricing changes,
   funding, acquisitions/sales, partnerships, leadership changes. Use only NEWS and PAGE_CHANGES
   ids. Ignore news that is not really about the competitor (e.g. stock photo credits, unrelated
   uses of the name, generic listicles). Group several ids about the same event into one move.
   Rate materiality for {company}: high (directly competes with a core {company} offer or
   changes the market), medium (worth knowing), low (minor). Write the headline in your own words.
2. COMPETITORS: for each competitor with VOICE items, the single most common complaint and the
   single most common praise, each with the VOICE ids that support it. Skip if fewer than 2 ids.
3. OPENINGS: up to 3, each an "opening" (competitor customers unhappy about something {company}
   does well, or a gap to exploit) or a "threat" (a competitor strength or move {company}
   customers want). Cite evidence ids from both sides where possible.
4. ACTION: one concrete thing {company}'s team should do this week, based on the most important
   move or opening. If nothing justifies one, the action must be exactly: "{no_action}"

Length rules (the page is read by busy people):
- move headline: at most 12 words, plain fact ("djay Pro 6 launches with AI track analysis")
- so_what: one sentence, at most 25 words
- complaint and praise names: at most 6 words each, a plain label, no commentary
- opening/threat text: at most 25 words
- action: at most 40 words

Respond with JSON only:
{{
  "moves": [{{"ids": ["nw-..."], "competitor": "...", "type": "launch|pricing|funding|acquisition|partnership|leadership|other",
             "materiality": "high|medium|low", "headline": "...", "so_what": "one sentence on what it means for {company}"}}],
  "competitors": [{{"name": "...", "complaint": {{"name": "...", "ids": ["..."]}}, "praise": {{"name": "...", "ids": ["..."]}}}}],
  "openings": [{{"kind": "opening|threat", "competitor": "...", "text": "...", "ids": ["..."]}}],
  "action": "..."
}}

DATA:
{data}
"""


def gather(company):
    cfg = config()[company]
    snap = snapshot().get("companies", {}).get(company)
    if not snap:
        raise C.WatchError(f"No competitor data collected for {company} yet. Run collect_competitors.py.")

    jobs = [(company, a) for a in cfg["app_store_ids"]]
    jobs += [(c["name"], c["app_store_id"]) for c in cfg["competitors"] if c.get("app_store_id")]
    reviews, notes = {}, []

    def fetch(job):
        owner, app_id = job
        try:
            return owner, C.fetch_app_store(owner, app_id)
        except Exception:
            notes.append(f"App Store reviews for {owner} unavailable")
            return owner, []

    with ThreadPoolExecutor(max_workers=6) as pool:
        for owner, items in pool.map(fetch, jobs):
            reviews.setdefault(owner, []).extend(items)

    tiny = reviews.get(company, []) + tiny_reddit(company)
    comps = []
    for c in cfg["competitors"]:
        s = next((x for x in snap["competitors"] if x["name"] == c["name"]), {})
        page = s.get("page") or {"status": "not_tracked"}
        comps.append({
            "name": c["name"],
            "news": [n for n in s.get("news", []) if not n.get("date") or n["date"] >= C.cutoff().isoformat()],
            "page": page,
            "page_changes": page.get("changes", []) if page.get("status") == "changed" else [],
            "voice": reviews.get(c["name"], []) + [{**r, "owner": c["name"]} for r in s.get("reddit", [])],
            "has_app": bool(c.get("app_store_id")),
        })
    return tiny, comps, snap.get("collected_at"), notes


def stats_for(items):
    ratings = [i["rating"] for i in items if i["source"] == "app_store" and i.get("rating")]
    return {"app_store_reviews": len(ratings),
            "app_store_avg_rating": round(sum(ratings) / len(ratings), 2) if ratings else None,
            "reddit_posts": sum(1 for i in items if i["source"] == "reddit")}


def analyze(company):
    started = time.time()
    tiny, comps, collected_at, notes = gather(company)

    tiny_sent = recent(tiny, MAX_TINY_ITEMS)
    data = {"TINY": [compact(i) for i in tiny_sent], "COMPETITORS": []}
    by_id = {i["id"]: i for i in tiny_sent}
    for c in comps:
        voice = recent(c["voice"], MAX_COMP_ITEMS)
        for i in voice + c["news"]:
            by_id[i["id"]] = {**i, "owner": c["name"]}
        for p in c["page_changes"]:
            by_id[p["id"]] = {**p, "owner": c["name"], "source": "page", "url": c["page"].get("url"),
                              "date": c["page"].get("before_date")}
        data["COMPETITORS"].append({
            "name": c["name"],
            "NEWS": [{"id": n["id"], "date": (n.get("date") or "")[:10], "title": n["title"], "snippet": n.get("snippet", "")[:300]}
                     for n in c["news"]],
            "PAGE_CHANGES": [{"id": p["id"], "type": p["type"], "summary": p["summary"], "quote": p["after_quote"]}
                             for p in c["page_changes"]],
            "VOICE": [compact(i) for i in voice],
        })

    prompt = PROMPT.format(company=company, days=C.DAYS_BACK, no_action=C.NO_ACTION,
                           data=json.dumps(data, ensure_ascii=False))
    reply = C.call_claude(prompt, max_tokens=8000)
    try:
        result = C.parse_json(reply)
    except (json.JSONDecodeError, KeyError):
        try:  # keep the raw reply for debugging (works locally; Vercel's disk is read-only)
            with open("/tmp/last_claude_reply.txt", "w", encoding="utf-8") as f:
                f.write(reply)
        except OSError:
            pass
        raise C.WatchError("Claude's reply couldn't be read. Try running it again.")

    names = {c["name"] for c in comps}
    valid = lambda ids, allowed=None: [x for x in ids or [] if x in by_id and (allowed is None or by_id[x]["source"] in allowed)]

    # --- moves: every id must be real news or a verified page change ---
    moves = []
    for m in result.get("moves", []):
        ids = valid(m.get("ids"), {"news", "page"})
        if not ids or m.get("competitor") not in names:
            continue
        sources = []
        for x in ids:
            it = by_id[x]
            if it["source"] == "news":
                sources.append({"kind": "news", "title": it["title"], "url": it["url"], "date": it.get("date")})
            else:
                sources.append({"kind": "page", "title": f"{it['owner']} page vs. archived copy from {(it.get('date') or '')[:10]}",
                                "url": it.get("url"), "quote": it.get("after_quote"), "date": None})
        dates = sorted([s["date"] for s in sources if s.get("date")], reverse=True)
        moves.append({"competitor": m["competitor"],
                      "type": m.get("type") if m.get("type") in MOVE_TYPES else "other",
                      "materiality": m.get("materiality") if m.get("materiality") in RANK else "low",
                      "headline": m.get("headline", ""), "so_what": m.get("so_what", ""),
                      "date": dates[0] if dates else None, "sources": sources})
    # most material first, then newest first
    moves.sort(key=lambda m: m["date"] or "", reverse=True)
    moves.sort(key=lambda m: RANK[m["materiality"]])

    # --- competitor complaints / praise: counted by Python from cited ids ---
    voice_ids = lambda owner: {i["id"] for i in by_id.values() if i.get("owner") == owner and i["source"] in ("app_store", "reddit")}
    table = []
    for c in comps:
        r = next((x for x in result.get("competitors", []) if x.get("name") == c["name"]), {})
        row = {"name": c["name"], "has_app": c["has_app"], **stats_for(c["voice"]), "news": len(c["news"]),
               "page_status": c["page"].get("status"), "complaint": None, "praise": None}
        for k in ("complaint", "praise"):
            ids = [x for x in (r.get(k) or {}).get("ids", []) if x in voice_ids(c["name"])]
            if len(ids) >= 2:
                row[k] = {"name": r[k].get("name", ""), "count": len(ids)}
        table.append(row)

    # --- openings / threats: must cite at least one real item ---
    openings = []
    for o in result.get("openings", [])[:3]:
        ids = valid(o.get("ids"))
        if ids and o.get("kind") in ("opening", "threat"):
            openings.append({"kind": o["kind"], "competitor": o.get("competitor", ""),
                             "text": o.get("text", ""), "evidence": len(ids)})

    # --- status: fixed rules ---
    top = moves[0] if moves else None
    if top and top["materiality"] == "high":
        status, reason = "Act", f'{top["competitor"]}: {top["headline"]}'
    elif top and top["materiality"] == "medium":
        status, reason = "Watch", f'{top["competitor"]}: {top["headline"]}'
    else:
        status, reason = "Quiet", "No material competitor moves in the last 30 days"

    return {
        "company": company, "status": status, "status_reason": reason,
        "action": result.get("action") or C.NO_ACTION,
        "moves": moves, "table": [{"name": company, "is_tiny": True, "has_app": bool(config()[company]["app_store_ids"]), **stats_for(tiny)}] + table,
        "openings": openings,
        "pages_tracked": [{"competitor": c["name"], "status": c["page"].get("status"),
                           "before_date": c["page"].get("before_date")} for c in comps if c["page"].get("status") != "not_tracked"],
        "collected_at": collected_at, "notes": notes,
        "ran_at": C.now().isoformat(), "seconds": round(time.time() - started, 1),
    }


# ---------------------------------------------------------------------------
# Request handlers (shared by Vercel functions and the local server)
# ---------------------------------------------------------------------------

def handle_brief():
    snap = snapshot()
    cfg = config()
    return 200, {"companies": list(cfg), "requires_code": bool(os.environ.get("DEMO_ACCESS_CODE")),
                 "collected_at": snap.get("collected_at"), "model": C.MODEL, "window_days": C.DAYS_BACK,
                 "competitors": {k: [c["name"] for c in v["competitors"]] for k, v in cfg.items()}}


def handle_run(payload):
    code = os.environ.get("DEMO_ACCESS_CODE")
    if code and (payload.get("code") or "").strip() != code:
        return 403, {"error": "Wrong access code."}
    company = payload.get("company")
    if company not in config():
        return 400, {"error": "Pick one of Tiny's companies."}
    try:
        return 200, analyze(company)
    except C.WatchError as e:
        return 400, {"error": str(e)}
    except Exception as e:
        return 500, {"error": f"Something went wrong: {type(e).__name__}"}
