"""Enhanced retrieval — multi-engine web search + source extraction.

Improvements over v1:
* Parallel page extraction (4 workers)
* Image search for visual queries
* Better snippet quality
* Multi-engine retrieval (DDG + LangSearch + Serper + Wikipedia)
"""

from __future__ import annotations

import concurrent.futures
import json
import os
import re
from typing import Any, cast
from urllib.parse import quote_plus, urlparse

import requests
import trafilatura
from ddgs import DDGS  # type: ignore[import-untyped]

_PAGE_TIMEOUT = 3

# The [USER_PROFILE] block the chat route prepends to the model query
# (name, role, subjects, ...) must NEVER reach a search engine: the
# shaped query keeps the name words ("Swapnil Shinde") while dropping
# most of the real question words, so the engine returns LinkedIn /
# Instagram / GitHub profiles of same-name strangers as the "sources"
# for a study plan. Strip it here as defence-in-depth — the chat route
# also passes a profile-free query — so no caller can leak the name
# into a search again, including the generation fallback.
_PROFILE_BLOCK_RE = re.compile(
    r"\[USER_PROFILE\].*?\[/USER_PROFILE\]", re.IGNORECASE | re.DOTALL
)


def strip_user_profile_block(query: str) -> str:
    """Remove a [USER_PROFILE]...[/USER_PROFILE] block from a query."""
    cleaned = _PROFILE_BLOCK_RE.sub(" ", query or "")
    return re.sub(r"\s+", " ", cleaned).strip()


# Site words DuckDuckGo glues onto the next title when it mashes
# several results into one title field (no space, no separator):
# "… - LinkedInSwapnil Shinde - Building …" or
# "… photos and videosBlogger: User Profile: …".
_TITLE_SITE_WORDS = (
    "LinkedIn", "Instagram", "GitHub", "YouTube", "Facebook",
    "Blogger", "Twitter", "Pinterest", "Reddit", "Medium",
)
_TITLE_GLUE_RE = re.compile(
    r"(?:([a-z0-9])(LinkedIn|Instagram|GitHub|YouTube|Facebook|Blogger|Twitter|Pinterest|Reddit|Medium)"
    r"|(LinkedIn|Instagram|GitHub|YouTube|Facebook|Blogger|Twitter|Pinterest|Reddit|Medium)([A-Z][a-z]))"
)


def _clean_source_title(title: str, url: str = "") -> str:
    """Clean a search-engine title back to ONE readable title.

    DuckDuckGo returns mashed titles for name / listing searches —
    several result titles concatenated with no separator, e.g.
    "Swapnil Shinde - Senior Business Analyst | Digital ... -
    LinkedInSwapnil Shinde - Building internet of agents @Zynd |
    LinkedInSwapnil Shinde - Data Analyst ...". That mash is what
    landed verbatim in the shipped chat-export PDF. Cleaning rules:
    cut at a glued site word ("LinkedInSwapnil", "videosBlogger"),
    then if "..." is followed by a long second description, keep the
    head plus a trailing " | Site" suffix when one exists. Clean
    single titles pass through unchanged.
    """
    text = re.sub(r"\s+", " ", (title or "").strip())
    if not text:
        host = urlparse(url or "").hostname or ""
        return host.removeprefix("www.") or "Web source"
    # Cut at the first glued site word — the join point of two titles.
    m = _TITLE_GLUE_RE.search(text)
    if m:
        cut = m.start(2) if m.group(2) else m.start(4)
        text = text[:cut].rstrip(" |:,-")
    # "..." followed by a long tail is a second title/description
    # mashed in (a Facebook video description, a second profile).
    # Keep the head; a trailing " | Site" suffix is the real source.
    if "..." in text:
        head, rest = text.split("...", 1)
        head = head.strip()
        rest = rest.strip()
        if rest:
            suffix = ""
            sm = re.search(r"\|\s*([^|]{1,60})\s*$", rest)
            if sm and len(rest) > 120:
                suffix = f" | {sm.group(1).strip()}"
            if len(rest) > 120 or "..." in rest:
                text = (head + "..." + suffix).strip()
    if len(text) > 150:
        cut = text.rfind(" ", 0, 147)
        text = (text[: cut if cut > 60 else 147]).rstrip(" |:,-") + "…"
    return text or "Web source"


def _is_complex_query(query: str) -> bool:
    q = query.lower().strip()
    if len(q.split()) >= 9:
        return True
    patterns = [
        r"\b(explain|compare|analy[sz]e|difference|trade[- ]?off|why|how)\b",
        r"\b(latest|recent|202[4-9]|current)\b",
        r"\b(with sources|citations?|references?)\b",
    ]
    return any(re.search(p, q) for p in patterns)


def _page_extraction_mode() -> str:
    """Supported values:
    - false/off/0: disabled
    - true/on/1/auto: strategic extraction
    - full: always extract
    """
    raw = os.getenv("ENABLE_PAGE_EXTRACTION", "false").strip().lower()
    if raw in {"full"}:
        return "full"
    if raw in {"true", "1", "on", "auto"}:
        return "strategic"
    return "off"


def _extraction_budget(query: str, max_results: int) -> int:
    if _is_complex_query(query):
        return min(max(max_results, 4), 8)
    return min(max(max_results // 2, 2), 4)


def _extract_page_text(url: str, max_chars: int = 800) -> str:
    try:
        downloaded = trafilatura.fetch_url(url)
        if not downloaded:
            return ""
        extracted = trafilatura.extract(
            downloaded, include_links=False, include_tables=False
        )
        return (extracted or "")[:max_chars].strip()
    except Exception:
        return ""


def _extract_parallel(urls: list[str], max_chars: int = 800) -> dict[str, str]:
    result: dict[str, str] = {}
    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
        future_map = {
            pool.submit(_extract_page_text, url, max_chars): url for url in urls
        }
        done, pending = concurrent.futures.wait(
            future_map.keys(), timeout=6, return_when=concurrent.futures.ALL_COMPLETED
        )
        for future in done:
            url = future_map[future]
            try:
                result[url] = future.result(timeout=_PAGE_TIMEOUT)
            except Exception:
                result[url] = ""
        for future in pending:
            url = future_map[future]
            future.cancel()
            result[url] = ""
    return result


_LICENSE_SAFE_IMAGE_DOMAINS: dict[str, str] = {
    "commons.wikimedia.org": "Wikimedia Commons",
    "upload.wikimedia.org": "Wikimedia Commons",
    "unsplash.com": "Unsplash",
    "images.unsplash.com": "Unsplash",
    "pexels.com": "Pexels",
    "images.pexels.com": "Pexels",
    "pixabay.com": "Pixabay",
    "cdn.pixabay.com": "Pixabay",
}


def _image_source_label(source_url: str, image_url: str) -> str:
    host = (urlparse(source_url or image_url).hostname or "").lower().removeprefix("www.")
    for domain, label in _LICENSE_SAFE_IMAGE_DOMAINS.items():
        if host == domain or host.endswith(f".{domain}"):
            return label
    return ""


def _image_result_from_item(item: dict[str, Any]) -> dict[str, Any] | None:
    img_url = str(item.get("image") or "")
    if not img_url:
        return None
    source = str(item.get("url") or item.get("source") or "")
    label = _image_source_label(source, img_url)
    license_safe_source = bool(label)
    license_verified = False
    license_note = (
        f"Preferred source: {label}; license still not verified in-app, so open the source to confirm exact terms."
        if license_safe_source
        else "License not verified by search; treat as a reference image and open the source to check rights."
    )
    return {
        "image_url": img_url,
        "thumbnail": str(item.get("thumbnail") or img_url),
        "title": str(item.get("title") or ""),
        "source_url": source or img_url,
        "source_name": label or str(item.get("source") or ""),
        "license_safe_source": license_safe_source,
        "license_verified": license_verified,
        "license_note": license_note,
        "is_reference": not license_verified,
    }


_IMAGE_UA = "CredonAI/1.0 (https://credonai.web.app; image-search)"


def search_images(query: str, max_results: int = 4) -> list[dict[str, Any]]:
    """Search for source-linked images, preferring license-safe providers when possible.

    DuckDuckGo image search is frequently rate-limited/blocked from server IPs, so we
    fall back to keyless providers (Openverse, then Wikimedia Commons) to guarantee
    image cards render instead of an empty "could not fetch" message.
    """
    results = _ddg_image_search(query, max_results)
    if len(results) >= max_results:
        return results

    seen = {str(r.get("image_url") or "") for r in results}
    for provider in (_openverse_image_search, _wikimedia_image_search):
        if len(results) >= max_results:
            break
        for result in provider(query, max_results):
            key = str(result.get("image_url") or "")
            if not key or key in seen:
                continue
            seen.add(key)
            results.append(result)
            if len(results) >= max_results:
                break
    return results[:max_results]


def _openverse_image_search(query: str, max_results: int) -> list[dict[str, Any]]:
    """Keyless CC-licensed image search via the Openverse API."""
    try:
        resp = requests.get(
            "https://api.openverse.org/v1/images/",
            params={"q": query, "page_size": max(max_results, 4), "mature": "false"},
            headers={"User-Agent": _IMAGE_UA},
            timeout=6,
        )
        if not resp.ok:
            return []
        payload = cast(dict[str, Any], resp.json())
    except Exception as e:
        print(f"[Credon] Openverse image search failed: {e}")
        return []

    results: list[dict[str, Any]] = []
    for item in cast(list[Any], payload.get("results") or []):
        if not isinstance(item, dict):
            continue
        entry = cast(dict[str, Any], item)
        img_url = str(entry.get("url") or "")
        if not img_url:
            continue
        source_page = str(entry.get("foreign_landing_url") or entry.get("url") or "")
        provider = str(entry.get("source") or entry.get("provider") or "Openverse").title()
        license_name = str(entry.get("license") or "").upper()
        results.append({
            "image_url": img_url,
            "thumbnail": str(entry.get("thumbnail") or img_url),
            "title": str(entry.get("title") or query),
            "source_url": source_page,
            "source_name": f"Openverse / {provider}",
            "license_safe_source": True,
            "license_verified": bool(license_name),
            "license_note": (
                f"Openverse result, license {license_name}. Open the source to confirm exact terms."
                if license_name
                else "Openverse result; open the source to confirm exact terms."
            ),
            "is_reference": not bool(license_name),
        })
        if len(results) >= max_results:
            break
    return results


def _wikimedia_image_search(query: str, max_results: int) -> list[dict[str, Any]]:
    """Keyless image search over Wikimedia Commons files."""
    try:
        resp = requests.get(
            "https://commons.wikimedia.org/w/api.php",
            params={
                "action": "query",
                "generator": "search",
                "gsrsearch": query,
                "gsrnamespace": "6",
                "gsrlimit": str(max(max_results, 4)),
                "prop": "imageinfo",
                "iiprop": "url",
                "iiurlwidth": "640",
                "format": "json",
            },
            headers={"User-Agent": _IMAGE_UA},
            timeout=6,
        )
        if not resp.ok:
            return []
        payload = cast(dict[str, Any], resp.json())
    except Exception as e:
        print(f"[Credon] Wikimedia image search failed: {e}")
        return []

    pages = cast(dict[str, Any], cast(dict[str, Any], payload.get("query") or {}).get("pages") or {})
    results: list[dict[str, Any]] = []
    for page in pages.values():
        if not isinstance(page, dict):
            continue
        info_list = cast(list[Any], page.get("imageinfo") or [])
        if not info_list or not isinstance(info_list[0], dict):
            continue
        info = cast(dict[str, Any], info_list[0])
        img_url = str(info.get("url") or "")
        if not img_url or not re.search(r"\.(jpg|jpeg|png|gif|webp)$", img_url, re.IGNORECASE):
            continue
        title = str(page.get("title") or "").removeprefix("File:")
        results.append({
            "image_url": img_url,
            "thumbnail": str(info.get("thumburl") or img_url),
            "title": title or query,
            "source_url": str(info.get("descriptionurl") or img_url),
            "source_name": "Wikimedia Commons",
            "license_safe_source": True,
            "license_verified": False,
            "license_note": "Wikimedia Commons file; open the source to confirm the exact license.",
            "is_reference": True,
        })
        if len(results) >= max_results:
            break
    return results


def _ddg_images(ddgs: DDGS, query: str, max_results: int) -> list[dict[str, Any]]:
    """Call DDG images with license parameters when the installed library supports them."""
    try:
        return list(ddgs.images(query, max_results=max_results, license_image="ShareCommercially"))
    except TypeError:
        return list(ddgs.images(query, max_results=max_results))


def _ddg_image_search(query: str, max_results: int) -> list[dict[str, Any]]:
    """DuckDuckGo image search with source preference and rights metadata."""
    try:
        ddgs = DDGS()
        safe_sites = " OR ".join(f"site:{domain}" for domain in ["commons.wikimedia.org", "unsplash.com", "pexels.com", "pixabay.com"])
        searches = [f"{query} ({safe_sites})", query]
        results: list[dict[str, Any]] = []
        seen: set[str] = set()
        for search_query in searches:
            if len(results) >= max_results:
                break
            raw = _ddg_images(ddgs, search_query, max(max_results * 2, 8))
            for item in raw:
                result = _image_result_from_item(item)
                if not result:
                    continue
                key = str(result.get("image_url") or "")
                if not key or key in seen:
                    continue
                seen.add(key)
                results.append(result)
                if len(results) >= max_results:
                    break
        results.sort(key=lambda item: (not bool(item.get("license_safe_source")), str(item.get("title") or "")))
        return results[:max_results]
    except Exception:
        return []


def retrieve_sources(query: str, max_results: int = 6) -> list[dict[str, Any]]:
    """Search with multi-engine aggregation and quality-preserving dedupe.

    Runs DDG, LangSearch, and Serper in parallel for speed.
    """
    # Shape the question into its subject terms first: the raw question
    # latches onto the wrong word ("explain the ID3 algorithm" -> thesaurus
    # pages for "explain", nothing about ID3; "machine learning kya hota
    # hai" -> mechanical machines). The shaped query keeps the subject
    # words in order. If it returns too little, the raw query is retried
    # below and merged in.
    #
    # The query must NEVER carry the [USER_PROFILE] block here: it is
    # model context, not search terms, and it turns every question into
    # a search for the user's name (see strip_user_profile_block).
    query = strip_user_profile_block(query)
    effective_query = query
    try:
        from app.services.credon_brain import subject_search_query

        shaped = subject_search_query(query)
        if shaped and shaped.strip().lower() != (query or "").strip().lower():
            effective_query = shaped
    except Exception:
        effective_query = query

    raw_results: list[dict[str, Any]] = []
    raw_results.extend(_direct_fetch_sources(effective_query))

    # No alphabetic subject, no search: a shaped query that is only
    # digits ("2 2" for "What is 2 + 2?") has nothing a search engine
    # can answer — engines latch onto whatever words are left instead
    # (Bug 9: sentence-writing pages for an arithmetic question).
    # Direct-URL fetches above are unaffected: a URL in the query is a
    # real source to fetch, not a search.
    if not re.search(r"[A-Za-z]", effective_query):
        return raw_results

    # Parallel search across all engines (DDG + LangSearch + Serper)
    search_fns = [
        ("ddg", lambda: _ddg_search(effective_query, max_results)),
        ("langsearch", lambda: _langsearch_search(effective_query, max_results)),
        ("serper", lambda: _serper_search(effective_query, max_results)),
    ]
    try:
        with concurrent.futures.ThreadPoolExecutor(max_workers=3) as pool:
            futures = {
                pool.submit(fn): name for name, fn in search_fns
            }
            done, _ = concurrent.futures.wait(futures.keys(), timeout=12)
            for future in done:
                try:
                    engine_results = future.result(timeout=1)
                    if engine_results:
                        raw_results.extend(engine_results)
                except Exception:
                    continue
    except Exception as e:
        print(f"[Credon] Parallel search error: {e}")
        # Sequential fallback
        raw_results.extend(_ddg_search(effective_query, max_results))

    if len(raw_results) < 2 and effective_query != query:
        # Shaped query returned too little — retry the raw question and
        # merge (dedupe below keeps the best of both).
        try:
            raw_results.extend(_direct_fetch_sources(query))
            raw_results.extend(_ddg_search(query, max_results))
        except Exception:
            pass

    if not raw_results:
        raw_results = _google_scrape_search(effective_query, max_results)
    if not raw_results:
        return _wikipedia_fallback(effective_query)

    merged_raw = _dedupe_raw_results(raw_results, cap=max(max_results * 3, 12))

    urls_to_extract: list[str] = []
    for item in merged_raw[:8]:
        url = item.get("href") or item.get("url") or ""
        if url:
            urls_to_extract.append(url)

    extraction_mode = _page_extraction_mode()
    should_extract = (
        extraction_mode == "full"
        or (extraction_mode == "strategic" and _is_complex_query(query))
    )
    budget = _extraction_budget(query, max_results)
    extract_targets = urls_to_extract[:budget]
    page_texts = _extract_parallel(extract_targets) if (should_extract and extract_targets) else {}

    collected: list[dict[str, Any]] = []
    for item in merged_raw:
        title = _clean_source_title(str(item.get("title") or "Untitled"), str(item.get("href") or item.get("url") or ""))
        url = item.get("href") or item.get("url") or ""
        snippet = item.get("body") or ""
        if not url:
            continue
        final_snippet = page_texts.get(url, "") or snippet
        collected.append({"title": title, "url": url, "snippet": final_snippet})

    return collected[:max_results]


def _dedupe_raw_results(raw_results: list[dict[str, Any]], cap: int) -> list[dict[str, Any]]:
    deduped: list[dict[str, Any]] = []
    seen: set[str] = set()
    for item in raw_results:
        url = str(item.get("href") or item.get("url") or "").strip()
        title = str(item.get("title") or "").strip()
        if not url:
            continue
        key = url.lower()
        if key in seen:
            continue
        seen.add(key)
        deduped.append(
            {
                "title": title or url,
                "href": url,
                "body": str(item.get("body") or item.get("snippet") or "").strip(),
            }
        )
        if len(deduped) >= cap:
            break
    return deduped


def _direct_fetch_sources(query: str) -> list[dict[str, Any]]:
    urls = re.findall(r"https?://[^\s)]+", query)
    if not urls:
        return []
    pages = _extract_parallel(urls[:3], max_chars=700)
    results: list[dict[str, Any]] = []
    for url in urls[:3]:
        snippet = pages.get(url, "").strip()
        if snippet:
            results.append(
                {
                    "title": f"Direct source: {url.split('/')[2] if '://' in url else url}",
                    "href": url,
                    "body": snippet,
                }
            )
    return results


def _ddg_search(query: str, max_results: int) -> list[dict[str, Any]]:
    """DuckDuckGo search (primary)."""
    try:
        ddgs = DDGS()
        return list(ddgs.text(query, max_results=max_results))
    except Exception as e:
        print(f"[Credon] DDG search failed: {e}")
        return []


def _langsearch_search(query: str, max_results: int) -> list[dict[str, Any]]:
    """LangSearch web search (optional, OpenAI-compatible style endpoint)."""
    api_key = os.getenv("LANGSEARCH_API_KEY", "").strip()
    if not api_key:
        return []
    try:
        base_url = os.getenv("LANGSEARCH_BASE_URL", "https://api.langsearch.com/v1/web-search").strip()
        resp = requests.post(
            base_url,
            headers={
                "Authorization": f"Bearer {api_key}",
                "Content-Type": "application/json",
                "Accept": "application/json",
            },
            json={"query": query, "top_k": max_results},
            timeout=10,
        )
        if not resp.ok:
            return []
        payload = cast(dict[str, Any], resp.json())
        raw_items = cast(list[Any], payload.get("results") or payload.get("data") or [])
        results: list[dict[str, Any]] = []
        for item in raw_items:
            if not isinstance(item, dict):
                continue
            entry = cast(dict[str, Any], item)
            results.append({
                "title": str(entry.get("title", "")),
                "href": str(entry.get("url", "") or entry.get("link", "")),
                "body": str(entry.get("snippet", "") or entry.get("description", "")),
            })
        return results[:max_results]
    except Exception as e:
        print(f"[Credon] LangSearch failed: {e}")
        return []


def _serper_search(query: str, max_results: int) -> list[dict[str, Any]]:
    """Serper Google API search fallback."""
    api_key = os.getenv("SERPER_API_KEY", "").strip()
    if not api_key:
        return []
    try:
        resp = requests.post(
            "https://google.serper.dev/search",
            headers={"X-API-KEY": api_key, "Content-Type": "application/json"},
            data=json.dumps({"q": query, "num": max_results}),
            timeout=10,
        )
        if not resp.ok:
            return []
        data = cast(dict[str, Any], resp.json())
        results: list[dict[str, Any]] = []
        for item in cast(list[Any], data.get("organic", [])):
            if not isinstance(item, dict):
                continue
            entry = cast(dict[str, Any], item)
            results.append(
                {
                    "title": str(entry.get("title", "")),
                    "href": str(entry.get("link", "")),
                    "body": str(entry.get("snippet", "")),
                }
            )
        return results[:max_results]
    except Exception as e:
        print(f"[Credon] Serper search failed: {e}")
        return []


def _google_scrape_search(query: str, max_results: int) -> list[dict[str, Any]]:
    """Lightweight Google results scrape as a last-resort web fallback."""
    try:
        url = f"https://www.google.com/search?q={quote_plus(query)}&num={max_results}"
        headers = {
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
        }
        resp = requests.get(url, headers=headers, timeout=5)
        if not resp.ok:
            return []
        # Basic extraction of result titles/URLs from HTML
        results: list[dict[str, Any]] = []
        # Find <a href="/url?q=..." patterns
        import re as _re
        matches = _re.findall(r'<a href="/url\?q=([^&"]+)&[^"]*"[^>]*>(.*?)</a>', resp.text)
        for link, title_html in matches:
            # Clean title HTML
            clean_title = _re.sub(r'<[^>]+>', '', title_html).strip()
            if not link.startswith("http") or not clean_title:
                continue
            if any(skip in link for skip in ["google.com", "youtube.com", "accounts.google"]):
                continue
            results.append({
                "title": clean_title[:200],
                "href": link,
                "body": "",
            })
            if len(results) >= max_results:
                break
        return results
    except Exception as e:
        print(f"[Credon] Google scrape failed: {e}")
        return []


def _wikipedia_fallback(query: str) -> list[dict[str, Any]]:
    try:
        summary_url = (
            "https://en.wikipedia.org/api/rest_v1/page/summary/"
            + query.replace(" ", "_")
        )
        resp = requests.get(summary_url, timeout=4)
        if resp.ok:
            data = resp.json()
            extract = data.get("extract") or ""
            page_url = (
                data.get("content_urls", {})
                .get("desktop", {})
                .get("page", "https://en.wikipedia.org")
            )
            if extract:
                return [
                    {
                        "title": _clean_source_title(str(data.get("title", "Wikipedia")), page_url),
                        "url": page_url,
                        "snippet": extract[:800],
                    }
                ]
    except Exception:
        pass
    return []
