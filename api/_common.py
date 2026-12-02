"""
Shared helpers for Tiny Competitor Watch: settings, HTTP, Claude, App Store, Firecrawl.
Used by both the collect script and the web API. (Files starting with "_" in /api
are not turned into URLs by Vercel.)
"""

import json
import os
import re
import time
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
DATA_DIR = os.path.join(HERE, "data")

MODEL = "claude-sonnet-5-5"
DAYS_BACK = 30
COUNTRY = "us"
USER_AGENT = "tiny-competitor-watch/0.1"
NO_ACTION = "No action needed this week; keep monitoring."


class WatchError(Exception):
    """An error that is safe to show the user."""


def load_env(path=os.path.join(ROOT, ".env")):
    """Read KEY=VALUE lines from .env into the environment (never overrides an existing value)."""
    if not os.path.exists(path):
        return
    with open(path, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))


def now():
    return datetime.now(timezone.utc)


def cutoff():
    return now() - timedelta(days=DAYS_BACK)


def read_json(name):
    with open(os.path.join(DATA_DIR, name), encoding="utf-8") as f:
        return json.load(f)


# ---------------------------------------------------------------------------
# HTTP
# ---------------------------------------------------------------------------

def http_json(url, body=None, headers=None, timeout=60, retries=0):
    """GET or POST JSON. With retries > 0, waits and retries on 429/502/503/504."""
    h = {"User-Agent": USER_AGENT}
    if body is not None:
        h["content-type"] = "application/json"
    h.update(headers or {})
    data = json.dumps(body).encode("utf-8") if body is not None else None
    for attempt in range(retries + 1):
        req = urllib.request.Request(url, data=data, headers=h)
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                return json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            if e.code not in (429, 502, 503, 504) or attempt == retries:
                raise
            wait = e.headers.get("Retry-After")
            wait = float(wait) if wait and wait.replace(".", "", 1).isdigit() else 5 * (2 ** attempt)
            time.sleep(min(wait, 60))


# ---------------------------------------------------------------------------
# Claude
# ---------------------------------------------------------------------------

def call_claude(prompt, max_tokens=4000):
    key = os.environ.get("ANTHROPIC_API_KEY")
    if not key:
        raise WatchError("The server has no ANTHROPIC_API_KEY set.")
    try:
        data = http_json("https://api.anthropic.com/v1/messages",
                         {"model": MODEL, "max_tokens": max_tokens,
                          "messages": [{"role": "user", "content": prompt}]},
                         {"x-api-key": key, "anthropic-version": "2023-06-01"}, timeout=240)
    except urllib.error.HTTPError as e:
        raise WatchError(f"Claude API error {e.code}. Check the API key and credit balance.")
    text = "".join(b.get("text", "") for b in data["content"])
    if data.get("stop_reason") == "max_tokens":
        raise WatchError("Claude's reply was cut off before it finished. Try again.")
    return text


def parse_json(text):
    """Read Claude's JSON reply, tolerating code fences or a sentence before/after it."""
    text = re.sub(r"^```(?:json)?\s*|\s*```$", "", text.strip())
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        start, end = text.find("{"), text.rfind("}")
        if start == -1 or end <= start:
            raise
        return json.loads(text[start:end + 1])


def norm(s):
    return re.sub(r"\s+", " ", s or "").strip().lower()


# ---------------------------------------------------------------------------
# App Store (live, free)
# ---------------------------------------------------------------------------

def fetch_app_store(owner, app_id, pages=2):
    """Recent App Store reviews (last DAYS_BACK days) for one app."""
    items, cut = [], cutoff()
    for page in range(1, pages + 1):
        url = (f"https://itunes.apple.com/{COUNTRY}/rss/customerreviews/"
               f"page={page}/id={app_id}/sortby=mostrecent/json")
        entries = http_json(url, timeout=20).get("feed", {}).get("entry", [])
        if isinstance(entries, dict):
            entries = [entries]
        page_items = []
        for e in entries:
            if "im:rating" not in e:
                continue
            dt = datetime.fromisoformat(e["updated"]["label"]).astimezone(timezone.utc)
            page_items.append({
                "owner": owner, "source": "app_store", "id": f"as-{e['id']['label']}",
                "date": dt.isoformat(), "rating": int(e["im:rating"]["label"]),
                "title": e.get("title", {}).get("label", ""),
                "text": e.get("content", {}).get("label", ""),
                "url": f"https://apps.apple.com/{COUNTRY}/app/id{app_id}",
            })
        if not page_items:
            break
        items.extend(page_items)
        if datetime.fromisoformat(page_items[-1]["date"]) < cut:
            break
    return [i for i in items if datetime.fromisoformat(i["date"]) >= cut]


# ---------------------------------------------------------------------------
# Firecrawl (collect script only, so visitors never spend credits)
# ---------------------------------------------------------------------------

FIRECRAWL = "https://api.firecrawl.dev/v2"


def firecrawl(path, body):
    key = os.environ.get("FIRECRAWL_API_KEY")
    if not key:
        raise WatchError("FIRECRAWL_API_KEY is not set.")
    return http_json(f"{FIRECRAWL}/{path}", body, {"Authorization": f"Bearer {key}"}, timeout=120, retries=4)
