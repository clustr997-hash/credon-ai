"""Last 30 Days skill — keyless social search.

All offline: HTTP is mocked (patch requests.get — never hits the live
network). Covers: each source returns normalised items, scoring order
(higher engagement ranks first), per-source failure tolerance, empty
results, the skill package loading via the registry, and the route
being registered and callable.
"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.services import social_search as ss

REDDIT_JSON = {
    "data": {
        "children": [
            {
                "data": {
                    "title": "Big Reddit thread",
                    "permalink": "/r/test/comments/1/big/",
                    "score": 1500,
                    "num_comments": 200,
                    "created_utc": 1764000000,
                    "subreddit": "test",
                    "selftext": "People love this.",
                }
            },
            {
                "data": {
                    "title": "Small Reddit thread",
                    "permalink": "/r/test/comments/2/small/",
                    "score": 12,
                    "num_comments": 3,
                    "created_utc": 1764100000,
                    "subreddit": "test",
                    "selftext": "Quiet thread.",
                }
            },
        ]
    }
}

HN_JSON = {
    "hits": [
        {
            "title": "HN story",
            "url": "https://example.com/hn-story",
            "points": 825,
            "num_comments": 899,
            "created_at": "2026-11-25T10:00:00.000Z",
            "objectID": "123",
        }
    ]
}

GITHUB_JSON = {
    "items": [
        {
            "full_name": "acme/widget",
            "html_url": "https://github.com/acme/widget",
            "description": "A widget.",
            "stargazers_count": 5000,
            "forks_count": 400,
            "updated_at": "2026-11-28T00:00:00Z",
        }
    ]
}

ARXIV_XML = b"""<?xml version="1.0" encoding="UTF-8"?>
<feed xmlns="http://www.w3.org/2005/Atom">
  <entry>
    <title>Attention Is All You Need, Again</title>
    <id>http://arxiv.org/abs/2611.00001v1</id>
    <summary>A new paper about transformers.</summary>
    <published>2026-11-20T00:00:00Z</published>
    <author><name>Jane Doe</name></author>
  </entry>
</feed>"""

POLYMARKET_JSON = [
    {
        "title": "Will X ship by Dec 31?",
        "slug": "will-x-ship-by-dec-31",
        "description": "Market on X shipping.",
        "volume": 66000.0,
        "markets": [],
    }
]


class _FakeResponse:
    """Minimal stand-in for requests.Response."""

    def __init__(self, json_data=None, content=b"", status=200):
        self._json = json_data
        self.content = content
        self.status_code = status
        self.ok = status == 200

    def json(self):
        if self._json is None:
            raise ValueError("No JSON here")
        return self._json

    def raise_for_status(self):
        if self.status_code >= 400:
            import requests

            raise requests.HTTPError(f"{self.status_code} error")


def _fake_get(url, params=None, headers=None, timeout=None):
    """Dispatch to a canned payload by URL. Raises for unknown URLs so
    a test never silently passes on an unmocked call."""
    if "reddit.com" in url:
        return _FakeResponse(json_data=REDDIT_JSON)
    if "hn.algolia.com" in url:
        return _FakeResponse(json_data=HN_JSON)
    if "api.github.com" in url:
        return _FakeResponse(json_data=GITHUB_JSON)
    if "export.arxiv.org" in url:
        return _FakeResponse(content=ARXIV_XML)
    if "gamma-api.polymarket.com" in url:
        return _FakeResponse(json_data=POLYMARKET_JSON)
    raise AssertionError(f"unexpected URL in test: {url}")


class TestEachSource(unittest.TestCase):
    @patch("app.services.social_search.requests.get", side_effect=_fake_get)
    def test_reddit_normalised(self, _mock):
        items = ss._search_reddit("test")
        self.assertEqual(len(items), 2)
        big = items[0]
        self.assertEqual(big["source"], "reddit")
        self.assertEqual(big["title"], "Big Reddit thread")
        self.assertEqual(big["url"], "https://www.reddit.com/r/test/comments/1/big/")
        self.assertEqual(big["engagement"]["upvotes"], 1500)
        self.assertEqual(big["engagement"]["comments"], 200)
        self.assertEqual(big["published"], "2025-11-24")
        self.assertGreater(big["score"], 0)

    @patch("app.services.social_search.requests.get", side_effect=_fake_get)
    def test_hackernews_normalised(self, _mock):
        items = ss._search_hackernews("test")
        self.assertEqual(len(items), 1)
        item = items[0]
        self.assertEqual(item["source"], "hacker_news")
        self.assertEqual(item["engagement"]["points"], 825)
        self.assertEqual(item["engagement"]["comments"], 899)
        self.assertEqual(item["published"], "2026-11-25")

    @patch("app.services.social_search.requests.get", side_effect=_fake_get)
    def test_github_normalised_and_one_call(self, mock_get):
        items = ss._search_github("test")
        self.assertEqual(len(items), 1)
        item = items[0]
        self.assertEqual(item["source"], "github")
        self.assertEqual(item["title"], "acme/widget")
        self.assertEqual(item["engagement"]["stars"], 5000)
        # Unauthenticated GitHub limit is 60/hr: exactly one call per query.
        github_calls = [c for c in mock_get.call_args_list if "api.github.com" in str(c)]
        self.assertEqual(len(github_calls), 1)

    @patch("app.services.social_search.requests.get", side_effect=_fake_get)
    def test_arxiv_normalised(self, _mock):
        items = ss._search_arxiv("test")
        self.assertEqual(len(items), 1)
        item = items[0]
        self.assertEqual(item["source"], "arxiv")
        self.assertIn("Attention", item["title"])
        self.assertEqual(item["published"], "2026-11-20")
        self.assertEqual(item["score"], 0.5)  # papers have no engagement signal

    @patch("app.services.social_search.requests.get", side_effect=_fake_get)
    def test_polymarket_normalised(self, _mock):
        items = ss._search_polymarket("test")
        self.assertEqual(len(items), 1)
        item = items[0]
        self.assertEqual(item["source"], "polymarket")
        self.assertEqual(item["engagement"]["volume_usd"], 66000.0)
        self.assertEqual(item["url"], "https://polymarket.com/event/will-x-ship-by-dec-31")
        self.assertGreater(item["score"], 0)


class TestSearchSocial(unittest.TestCase):
    @patch("app.services.social_search.requests.get", side_effect=_fake_get)
    def test_scoring_order_higher_engagement_first(self, _mock):
        result = ss.search_social("test")
        titles = [i["title"] for i in result["items"]]
        # Scores (log-scaled engagement): GitHub 5,000 stars ~5.0 tops
        # Polymarket $66k ~4.8, HN 825 pts ~4.4, big Reddit thread ~4.3,
        # small Reddit thread ~1.4, arXiv paper fixed 0.5.
        self.assertEqual(
            titles,
            [
                "acme/widget",
                "Will X ship by Dec 31?",
                "HN story",
                "Big Reddit thread",
                "Small Reddit thread",
                "Attention Is All You Need, Again",
            ],
        )
        self.assertEqual(len(result["items"]), 6)
        self.assertEqual(result["skipped"], [])
        self.assertTrue(all(s["ok"] for s in result["sources"].values()))

    @patch("app.services.social_search.requests.get", side_effect=_fake_get)
    def test_limit_is_respected(self, _mock):
        result = ss.search_social("test", limit=2)
        self.assertEqual(len(result["items"]), 2)

    def test_one_source_down_still_returns_the_others(self):
        import requests

        def _flaky(url, params=None, headers=None, timeout=None):
            if "reddit.com" in url:
                raise requests.Timeout("reddit timed out")
            return _fake_get(url, params=params, headers=headers, timeout=timeout)

        with patch("app.services.social_search.requests.get", side_effect=_flaky):
            result = ss.search_social("test")
        self.assertEqual(len(result["items"]), 4)  # HN + GitHub + arXiv + Polymarket
        self.assertEqual(result["sources"]["reddit"]["ok"], False)
        self.assertEqual(result["sources"]["reddit"]["count"], 0)
        self.assertEqual([s["source"] for s in result["skipped"]], ["reddit"])
        self.assertIn("Timeout", result["skipped"][0]["reason"])
        self.assertTrue(all(r["source"] != "reddit" for r in result["items"]))

    def test_empty_results_are_empty_not_invented(self):
        def _empty(url, params=None, headers=None, timeout=None):
            if "export.arxiv.org" in url:
                return _FakeResponse(
                    content=b'<feed xmlns="http://www.w3.org/2005/Atom"></feed>'
                )
            if "gamma-api.polymarket.com" in url:
                return _FakeResponse(json_data=[])
            if "reddit.com" in url:
                return _FakeResponse(json_data={"data": {"children": []}})
            if "hn.algolia.com" in url:
                return _FakeResponse(json_data={"hits": []})
            if "api.github.com" in url:
                return _FakeResponse(json_data={"items": []})
            raise AssertionError(f"unexpected URL: {url}")

        with patch("app.services.social_search.requests.get", side_effect=_empty):
            result = ss.search_social("zzz-no-such-topic")
        self.assertEqual(result["items"], [])
        self.assertEqual(result["skipped"], [])
        self.assertTrue(all(s["count"] == 0 for s in result["sources"].values()))

    def test_all_sources_down_returns_empty_and_names_them(self):
        import requests

        with patch(
            "app.services.social_search.requests.get",
            side_effect=requests.ConnectionError("network down"),
        ):
            result = ss.search_social("test")
        self.assertEqual(result["items"], [])
        self.assertEqual(
            sorted(s["source"] for s in result["skipped"]),
            sorted(ss.SOURCES),
        )

    def test_empty_query_rejected(self):
        with self.assertRaises(ValueError):
            ss.search_social("   ")


class TestSkillPackageAndRoute(unittest.TestCase):
    def test_skill_loads_via_registry(self):
        from app.skills.registry import get_skill

        skill = get_skill("last-30-days")
        self.assertIsNotNone(skill)
        assert skill is not None
        self.assertEqual(skill.route, "POST /api/v1/social-search")
        self.assertIn("Reddit", skill.description)
        self.assertIn("Polymarket", skill.instructions)

    def test_route_registered_in_main_app(self):
        # FastAPI >= 0.115 defers include_router: the routes only
        # materialise when the app starts, so check through a live
        # TestClient against the real app, not app.routes.
        from fastapi.testclient import TestClient

        from app.main import app as main_app

        with patch(
            "app.routes.social_search.search_social",
            return_value={
                "query": "test",
                "items": [{"title": "x", "source": "reddit", "score": 3.1}],
                "sources": {},
                "skipped": [],
            },
        ):
            with TestClient(main_app, raise_server_exceptions=False) as client:
                resp = client.post("/api/v1/social-search", json={"query": "test"})
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.json()["items"][0]["title"], "x")

    def test_route_callable_end_to_end(self):
        from fastapi import FastAPI
        from fastapi.testclient import TestClient

        from app.routes.social_search import router

        app = FastAPI()
        app.include_router(router, prefix="/api/v1")
        client = TestClient(app, raise_server_exceptions=False)
        with patch(
            "app.routes.social_search.search_social",
            return_value={
                "query": "test",
                "items": [{"title": "x", "source": "reddit", "score": 3.1}],
                "sources": {},
                "skipped": [],
            },
        ):
            resp = client.post("/api/v1/social-search", json={"query": "test"})
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.json()["items"][0]["title"], "x")

    def test_route_rejects_empty_query(self):
        from fastapi import FastAPI
        from fastapi.testclient import TestClient

        from app.routes.social_search import router

        app = FastAPI()
        app.include_router(router, prefix="/api/v1")
        client = TestClient(app, raise_server_exceptions=False)
        resp = client.post("/api/v1/social-search", json={"query": ""})
        self.assertEqual(resp.status_code, 422)


if __name__ == "__main__":
    unittest.main()
