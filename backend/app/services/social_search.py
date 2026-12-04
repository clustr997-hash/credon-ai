"""Last 30 Days — keyless social search (Credon-trimmed version).

Inspired by github.com/mvanhorn/last30days-skill (MIT): search what real
people are saying right now, scored by real engagement, not by editors.
Credon's own web search is editorial; this is the people layer.

SCOPE — keyless public APIs ONLY. Five sources, no auth, no cookies, no
sessions, no logins:

* Reddit — public search JSON (``www.reddit.com/search.json``)
* Hacker News — Algolia API (``hn.algolia.com/api/v1/search``)
* GitHub — repository search API, unauthenticated (60 requests/hour,
  so at most ONE call per query)
* arXiv — public Atom API (``export.arxiv.org/api/query``)
* Polymarket — Gamma API (``gamma-api.polymarket.com/events``)

Deliberately NOT built: X, YouTube, TikTok — those need the user's own
keys or browser sessions, and Credon never captures sessions or logins.

Scoring (plain, in one place — see :func:`_score`):
every source's raw engagement is log-scaled, so a 100k-upvote thread
does not drown out everything else, and the two engagement numbers
each source has are combined as ``log10(1 + primary) + 0.5 * log10(1 +
secondary)``. Polymarket has only one number — dollars on the line —
so it scores on that alone. arXiv papers have no engagement signal,
so they get a fixed 0.5: they show up, but below anything people
actually engaged with.

Failure tolerance: one source failing (timeout, 4xx, bad JSON) never
fails the whole search — it is skipped, named in the result, and the
other sources carry on. Zero results is an empty list with the
skipped sources named, never invented results.
"""

from __future__ import annotations

import math
import re
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from typing import Any, Callable

import requests

_UA = "CredonAI/2.0 (research assistant; +https://credonai.app)"
_TIMEOUT = 6  # seconds per source (arXiv gets 10, matching browse.py)
_ARXIV_TIMEOUT = 10
_WINDOW_DAYS = 30  # "last 30 days" — sources that support a date window use it

# Per-source caps: small on purpose. GitHub's unauthenticated limit is
# 60 requests/hour, so it gets exactly one call per query, five repos.
_PER_SOURCE_LIMIT = {
    "reddit": 10,
    "hacker_news": 10,
    "github": 5,
    "arxiv": 5,
    "polymarket": 10,
}

#: The five keyless sources, in the order they are attempted.
SOURCES = ("reddit", "hacker_news", "github", "arxiv", "polymarket")


# ── shared helpers ───────────────────────────────────────────────

def _get_json(url: str, params: dict[str, Any] | None = None, timeout: int = _TIMEOUT) -> Any:
    """One GET with Credon's User-Agent and a short timeout.

    Raises on HTTP error / bad JSON — callers decide what a failure means.
    """
    resp = requests.get(url, params=params, headers={"User-Agent": _UA}, timeout=timeout)
    resp.raise_for_status()
    return resp.json()


def _iso_date(value: Any) -> str:
    """Normalise a timestamp (epoch seconds, ISO string, or anything
    else) to a ``YYYY-MM-DD`` date string, or ``""`` when unparseable."""
    if value is None:
        return ""
    try:
        if isinstance(value, (int, float)):
            return datetime.fromtimestamp(value, tz=timezone.utc).date().isoformat()
        text = str(value).strip()
        if not text:
            return ""
        if re.fullmatch(r"\d{4}-\d{2}-\d{2}", text[:10]):
            return text[:10]
        return datetime.fromisoformat(text.replace("Z", "+00:00")).date().isoformat()
    except (ValueError, OverflowError, OSError):
        return ""


def _score(primary: float, secondary: float = 0.0) -> float:
    """Engagement score: log-scaled so viral outliers don't drown the
    list, primary signal at full weight, secondary at half.

    log10(1 + x) keeps a 0-engagement item at 0 and a 1,500-upvote
    thread at ~3.2; a $66k Polymarket volume scores ~4.8, which is
    right — real money is the strongest signal in the set.
    """
    return round(math.log10(1 + max(0.0, primary)) + 0.5 * math.log10(1 + max(0.0, secondary)), 3)


def _item(
    source: str,
    title: str,
    url: str,
    snippet: str = "",
    published: str = "",
    engagement: dict[str, Any] | None = None,
    score: float = 0.0,
) -> dict[str, Any]:
    return {
        "title": (title or "").strip() or "(no title)",
        "url": url or "",
        "source": source,
        "snippet": re.sub(r"\s+", " ", snippet or "").strip()[:400],
        "published": published,
        "engagement": engagement or {},
        "score": score,
    }


# ── one function per source (each raises on failure; the caller skips) ──

def _search_reddit(query: str) -> list[dict[str, Any]]:
    """Reddit public search JSON — no key. ``t=month`` keeps it in the
    last-30-days window."""
    data = _get_json(
        "https://www.reddit.com/search.json",
        params={
            "q": query,
            "sort": "relevance",
            "t": "month",
            "limit": _PER_SOURCE_LIMIT["reddit"],
        },
    )
    items: list[dict[str, Any]] = []
    for child in (data or {}).get("data", {}).get("children", []) or []:
        d = child.get("data") or {}
        upvotes = int(d.get("score") or 0)
        comments = int(d.get("num_comments") or 0)
        items.append(
            _item(
                source="reddit",
                title=d.get("title", ""),
                url="https://www.reddit.com" + (d.get("permalink") or ""),
                snippet=d.get("selftext", ""),
                published=_iso_date(d.get("created_utc")),
                engagement={
                    "upvotes": upvotes,
                    "comments": comments,
                    "subreddit": d.get("subreddit", ""),
                },
                score=_score(upvotes, comments),
            )
        )
    return items


def _search_hackernews(query: str) -> list[dict[str, Any]]:
    """Hacker News Algolia API — no key. ``numericFilters`` restricts
    to stories from the last 30 days."""
    cutoff = int((datetime.now(timezone.utc) - timedelta(days=_WINDOW_DAYS)).timestamp())
    data = _get_json(
        "https://hn.algolia.com/api/v1/search",
        params={
            "query": query,
            "tags": "story",
            "hitsPerPage": _PER_SOURCE_LIMIT["hacker_news"],
            "numericFilters": f"created_at_i>{cutoff}",
        },
    )
    items: list[dict[str, Any]] = []
    for hit in (data or {}).get("hits", []) or []:
        points = int(hit.get("points") or 0)
        comments = int(hit.get("num_comments") or 0)
        url = hit.get("url") or f"https://news.ycombinator.com/item?id={hit.get('objectID', '')}"
        items.append(
            _item(
                source="hacker_news",
                title=hit.get("title", ""),
                url=url,
                snippet="",
                published=_iso_date(hit.get("created_at")),
                engagement={"points": points, "comments": comments},
                score=_score(points, comments),
            )
        )
    return items


def _search_github(query: str) -> list[dict[str, Any]]:
    """GitHub repository search — unauthenticated (60/hr). Exactly ONE
    call per query; ``created:>`` keeps it to repos created in the
    window, sorted by stars."""
    since = (datetime.now(timezone.utc) - timedelta(days=_WINDOW_DAYS)).date().isoformat()
    data = _get_json(
        "https://api.github.com/search/repositories",
        params={
            "q": f"{query} created:>{since}",
            "sort": "stars",
            "order": "desc",
            "per_page": _PER_SOURCE_LIMIT["github"],
        },
    )
    items: list[dict[str, Any]] = []
    for repo in (data or {}).get("items", []) or []:
        stars = int(repo.get("stargazers_count") or 0)
        forks = int(repo.get("forks_count") or 0)
        items.append(
            _item(
                source="github",
                title=repo.get("full_name", ""),
                url=repo.get("html_url", ""),
                snippet=repo.get("description", ""),
                published=_iso_date(repo.get("updated_at")),
                engagement={"stars": stars, "forks": forks},
                score=_score(stars, forks),
            )
        )
    return items


def _search_arxiv(query: str) -> list[dict[str, Any]]:
    """arXiv Atom API — no key, newest first. Papers have no engagement
    signal, so they score a fixed 0.5 (see module docstring)."""
    resp = requests.get(
        "https://export.arxiv.org/api/query",
        params={
            "search_query": f"all:{query}",
            "start": 0,
            "max_results": _PER_SOURCE_LIMIT["arxiv"],
            "sortBy": "submittedDate",
            "sortOrder": "descending",
        },
        headers={"User-Agent": _UA},
        timeout=_ARXIV_TIMEOUT,
    )
    resp.raise_for_status()
    root = ET.fromstring(resp.content)
    ns = {"a": "http://www.w3.org/2005/Atom"}
    items: list[dict[str, Any]] = []
    for entry in root.findall("a:entry", ns):
        title = re.sub(r"\s+", " ", entry.findtext("a:title", "", ns)).strip()
        summary = re.sub(r"\s+", " ", entry.findtext("a:summary", "", ns)).strip()
        items.append(
            _item(
                source="arxiv",
                title=title,
                url=entry.findtext("a:id", "", ns),
                snippet=summary,
                published=_iso_date(entry.findtext("a:published", "", ns)),
                engagement={},
                score=0.5,
            )
        )
    return items


def _search_polymarket(query: str) -> list[dict[str, Any]]:
    """Polymarket Gamma API — no key, active events only. Engagement is
    the money on the line: event volume in USD."""
    data = _get_json(
        "https://gamma-api.polymarket.com/events",
        params={
            "search": query,
            "active": "true",
            "limit": _PER_SOURCE_LIMIT["polymarket"],
        },
    )
    items: list[dict[str, Any]] = []
    for event in data if isinstance(data, list) else []:
        volume = 0.0
        try:
            volume = float(event.get("volume") or 0)
        except (TypeError, ValueError):
            volume = 0.0
        if not volume:
            # Fall back to summing the markets' volumes.
            for market in event.get("markets") or []:
                try:
                    volume += float(market.get("volumeNum") or market.get("volume") or 0)
                except (TypeError, ValueError):
                    continue
        slug = event.get("slug") or ""
        items.append(
            _item(
                source="polymarket",
                title=event.get("title", ""),
                url=f"https://polymarket.com/event/{slug}" if slug else "",
                snippet=event.get("description", ""),
                published="",
                engagement={"volume_usd": round(volume, 2)},
                score=_score(volume),
            )
        )
    return items


_SEARCHERS: dict[str, Callable[[str], list[dict[str, Any]]]] = {
    "reddit": _search_reddit,
    "hacker_news": _search_hackernews,
    "github": _search_github,
    "arxiv": _search_arxiv,
    "polymarket": _search_polymarket,
}


# ── the search itself ────────────────────────────────────────────

def search_social(query: str, limit: int = 20) -> dict[str, Any]:
    """Search the five keyless sources in parallel and return one
    ranked list, scored by real engagement.

    Never raises for a source failure: a failed source is skipped and
    named in ``skipped``. Zero results is an empty ``items`` list with
    the skipped sources named — never invented results.

    Returns ``{"query", "items", "sources", "skipped"}`` where
    ``sources`` maps each source to ``{"ok": bool, "count": int}``.
    """
    query = (query or "").strip()
    if not query:
        raise ValueError("query must not be empty")
    limit = max(1, min(int(limit), 50))

    results: dict[str, list[dict[str, Any]]] = {}
    skipped: list[dict[str, str]] = []

    def _run(source: str) -> tuple[str, list[dict[str, Any]] | None, str]:
        try:
            return source, _SEARCHERS[source](query), ""
        except Exception as exc:  # one source failing must never fail the search
            return source, None, f"{type(exc).__name__}: {exc}"

    with ThreadPoolExecutor(max_workers=len(SOURCES)) as pool:
        for source, items, error in pool.map(_run, SOURCES):
            if items is None:
                skipped.append({"source": source, "reason": error or "unknown error"})
                results[source] = []
            else:
                results[source] = items

    ranked = [item for source in SOURCES for item in results[source]]
    # Highest engagement first; ties break towards the newer item.
    ranked.sort(key=lambda i: (i["score"], i["published"]), reverse=True)

    return {
        "query": query,
        "items": ranked[:limit],
        "sources": {
            source: {"ok": source not in {s["source"] for s in skipped}, "count": len(results[source])}
            for source in SOURCES
        },
        "skipped": skipped,
    }
