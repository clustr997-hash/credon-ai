"""Round 4, Track 1 — auto web-search decision + source relevance.

Regression tests for the defects in Swapnil's chat-export PDF
(credon-chat-60d0de3b.pdf, 3 Dec 2026, 4 questions):

Q1 "Tomorrow is my exam and i haven't learn anything" — study-plan
    answer, but all 7 sources were LinkedIn/Instagram/GitHub profiles
    of people named "Swapnil Shinde". Root cause: the chat route
    prepends a [USER_PROFILE] block (Name: Swapnil Shinde, ...) to the
    model query, and that same query was passed to retrieve_sources —
    subject_search_query keeps the name words and drops most of the
    real question, so the engine searched for the user's name.
Q2 "Why aren't you talking about my subject" — Credon answered about
    "your expertise" (Java, Spring Boot, Deloitte, PitchBook) taken
    from same-name strangers' profiles. Personal questions must answer
    ONLY from the user's own saved profile/memory.
Q3 "Bhai sustainable happiness ka exam hai" — same name-search
    sources as Q1, zero relevance to Sustainable Happiness.
Q4 "Sustainable Happiness exam practice questions" — sources include
    a facial-feminization-surgery YouTube video (name match only), an
    IP India patent PDF, a GitHub gist, a Purdue dissertation list.

Also covers Order 1 (no user-facing web-search toggle: the backend
decides per question) and Order 2e (export tables never split
mid-table across a page).

All offline except the retrieve_sources engine-capture test, which
patches every search engine — no network is used anywhere here.
"""

from __future__ import annotations

import io
import sys
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from pypdf import PdfReader

from app.services.decision_policy import is_about_me_query, should_search_web
# The backend suite stubs app.services.retrieval_v2 in sys.modules
# (only retrieve_sources/search_images) before this file is collected
# — several test modules install that stub at import time — so the
# REAL module is loaded by file path under its own name for the
# title-cleaning / query-stripping tests below. Its lazy import of
# credon_brain still resolves to the real module via sys.modules.
import importlib.util

_spec = importlib.util.spec_from_file_location(
    "_real_retrieval_v2",
    Path(__file__).resolve().parents[1] / "app" / "services" / "retrieval_v2.py",
)
retrieval_v2 = importlib.util.module_from_spec(_spec)  # type: ignore[arg-type]
_spec.loader.exec_module(retrieval_v2)  # type: ignore[union-attr]
_clean_source_title = retrieval_v2._clean_source_title
retrieve_sources = retrieval_v2.retrieve_sources
strip_user_profile_block = retrieval_v2.strip_user_profile_block
from app.services.doc_generator import generate_notes_pdf
from app.routes.chat import (
    _about_me_answer,
    _evaluate_sources,
    _filter_sources_by_answer,
    _profile_name_terms,
    _query_source_overlap_score,
)

PROFILE_METADATA = {
    "user_profile": {
        "name": "Swapnil Shinde",
        "role": "3rd year engineering student",
        "subjects": "DBMS, Sustainable Happiness",
        "language": "Hinglish",
    }
}
NAME_TERMS = frozenset({"swapnil", "shinde"})

# ── The PDF's questions ──────────────────────────────────────────
Q1 = "Tomorrow is my exam and i haven't learn anything"
Q2 = "Why aren't you talking about my subject"
Q3 = "Bhai sustainable happiness ka exam hai"
Q4 = "Sustainable Happiness exam practice questions"

Q1_PROFILE_SOURCES = [
    {"title": "Swapnil Shinde - San Francisco Bay Area | Professional ...",
     "url": "https://www.linkedin.com/in/shindeswapnil",
     "snippet": "View Swapnil Shinde's profile on LinkedIn, a professional community of 1 billion members."},
    {"title": "Swapnil Shinde - Building internet of agents @Zynd | LinkedIn",
     "url": "https://in.linkedin.com/in/swapnil-shinde-5ba45118b",
     "snippet": "What Happens When One AI Agent Calls Another? first-principles walkthrough."},
    {"title": "swapnilshinde1101 (Swapnil Shinde) · GitHub",
     "url": "https://github.com/swapnilshinde1101/",
     "snippet": "swapnilshinde1101 has repositories on GitHub."},
    {"title": "1400+ \"Swapnil Shinde\" profiles | LinkedIn",
     "url": "https://www.linkedin.com/pub/dir/Swapnil+/Shinde+/in-0-India",
     "snippet": "1400+ Swapnil Shinde profiles on LinkedIn."},
    {"title": "Swapnil Shinde (@swapnil) • Instagram photos and videos",
     "url": "https://www.instagram.com/swapnil/",
     "snippet": "Swapnil Shinde on Instagram: photos and videos."},
]

Q4_SOURCES = [
    {"title": "85 questions with answers in SUSTAINABILITY MANAGEMENT | Science topic",
     "url": "https://www.researchgate.net/topic/Sustainability-Management",
     "snippet": "85 questions with answers in Sustainability Management."},
    {"title": "Theses and Dissertations Available from ProQuest-Purdue e-Pubs",
     "url": "https://docs.lib.purdue.edu/dissertations/",
     "snippet": "Theses and dissertations available from ProQuest."},
    {"title": "My journey from Swapnil to Saisha Shinde | Facial Feminization Surgery India | Designer Bodyz",
     "url": "https://www.youtube.com/watch?v=0op2v75_DR0",
     "snippet": "My journey from Swapnil to Saisha Shinde, facial feminization surgery in India."},
    {"title": "Applications received during 1 to 31 January, 2026",
     "url": "https://ipindia.gov.in/storage/uploads/docs-operator/a3330c87.pdf",
     "snippet": "Applications received during 1 to 31 January, 2026, patents."},
    {"title": "review · GitHub",
     "url": "https://gist.github.com/Rajayaswanthvarma/0a87e88ff18f1075e0ec7d37b5296a1e",
     "snippet": "review gist on GitHub."},
    {"title": "\"The right college doesn't just give you a degree... it shapes your future.\" | K K Wagh Polytechnic",
     "url": "https://www.facebook.com/KKWaghPolytechincNashik/videos/2258252971653276/",
     "snippet": "The right college doesn't just give you a degree, it shapes your future."},
    {"title": "Snehal Shinde-Zeni",
     "url": "https://www.linkedin.com/in/snehalshinde",
     "snippet": "Snehal Shinde profile on LinkedIn."},
]

Q4_ANSWER = (
    "Hi Swapnil! Below are practice items for your Sustainable Happiness exam — "
    "multiple-choice and short-answer questions covering sustainability management "
    "and systems thinking. 1. Which framework best integrates economic, environmental, "
    "and social goals in a business strategy? a) Life-Cycle Assessment (LCA) "
    "b) Triple Bottom Line (TBL) c) SWOT Analysis d) Porter's Five Forces. "
    "2. Systems thinking in sustainability emphasizes interconnected feedback loops. "
    "3. The Circular Economy model aims to reduce resource extraction by reusing materials. "
    "In corporate sustainability reporting, GRI stands for Global Reporting Initiative. "
    "Define sustainable development in one sentence. Explain why life-cycle assessment "
    "(LCA) is important for product sustainability."
)

Q1_ANSWER = (
    "Quick-Start Study Plan for the next 24 hrs. Prioritize topics from past exams "
    "and the syllabus. Chunk and tackle in 50-minute blocks with 10-minute breaks. "
    "Active recall after each block. Practice questions: solve 1-2 past-paper "
    "questions per topic. Rest and nutrition: sleep 6-7 hrs tonight."
)


class TestAutoSearchDecision(unittest.TestCase):
    """Order 1: the backend decides per question — no toggle."""

    def test_pdf_questions_never_search(self):
        for q in (Q1, Q3, Q4):
            search, reason = should_search_web(q)
            self.assertFalse(search, f"{q!r} must not search ({reason})")

    def test_about_me_never_searches(self):
        search, reason = should_search_web(Q2)
        self.assertFalse(search, f"Q2 must not search ({reason})")
        self.assertTrue(is_about_me_query(Q2))
        self.assertTrue(is_about_me_query("what is my name"))
        self.assertTrue(is_about_me_query("talk about my skills"))
        self.assertFalse(is_about_me_query(Q1))
        self.assertFalse(is_about_me_query(Q3))
        self.assertFalse(is_about_me_query(Q4))

    def test_head_to_head_comparisons_still_search(self):
        # Comparisons of named things need external facts — answering
        # from memory is how invented benchmark scores got streamed
        # live in round 3 ("GPT-6.2 Astra").
        for q in (
            "You vs opus 5.5",
            "opus 4.5 vs gpt 5.1",
            "compare ID3 and C4.5 algorithms",
        ):
            search, _ = should_search_web(q)
            self.assertTrue(search, f"{q!r} genuinely needs the web")

    def test_fresh_facts_still_search(self):
        for q in (
            "latest news on India",
            "what is the price of iPhone 17",
            "current weather in Mumbai",
            "who won the election in 2026",
        ):
            search, _ = should_search_web(q)
            self.assertTrue(search, f"{q!r} genuinely needs the web")

    def test_explicit_request_still_searches(self):
        search, reason = should_search_web(
            "search the web for quantum computing breakthroughs")
        self.assertTrue(search)
        self.assertEqual(reason, "explicit_web_request")

    def test_explicit_request_beats_attachment(self):
        search, _ = should_search_web(
            "search the web for the latest on this topic",
            has_pdf=True, has_attachment=True)
        self.assertTrue(search)

    def test_attachment_grounds_answer_without_search(self):
        search, _ = should_search_web("Answers", has_pdf=True)
        self.assertFalse(search)
        search, _ = should_search_web(
            "what does chapter 3 say", has_attachment=True)
        self.assertFalse(search)

    def test_greetings_and_maths_never_search(self):
        for q in ("Hi", "hello", "thanks", "what is 12*8", "calculate 15 + 27"):
            search, _ = should_search_web(q)
            self.assertFalse(search, f"{q!r} must not search")

    def test_plain_knowledge_questions_answer_without_search(self):
        search, _ = should_search_web("what is photosynthesis")
        self.assertFalse(search)


class TestNameNeverReachesSearch(unittest.TestCase):
    """Order 2a: the user's name must never enter a search query."""

    def test_profile_block_stripped(self):
        query = (
            "[USER_PROFILE]\nName: Swapnil Shinde\nRole/goal: 3rd year "
            "engineering student\nSubjects/topics: DBMS\n[/USER_PROFILE]"
            "\n\nUser request: Tomorrow is my exam"
        )
        cleaned = strip_user_profile_block(query)
        self.assertNotIn("Swapnil", cleaned)
        self.assertNotIn("USER_PROFILE", cleaned)
        self.assertIn("Tomorrow is my exam", cleaned)

    def test_retrieve_sources_never_sends_name_to_engines(self):
        seen: list[str] = []

        def _capture(query: str, max_results: int = 6):
            seen.append(query)
            return [{
                "title": "Swapnil Shinde - Senior Business Analyst | Digital ... - LinkedInSwapnil Shinde - Data Analyst",
                "href": "https://www.linkedin.com/in/shindeswapnils",
                "body": "View Swapnil Shinde's profile on LinkedIn.",
            }]

        profiled_query = (
            "[USER_PROFILE]\nName: Swapnil Shinde\n[/USER_PROFILE]"
            "\n\nUser request: Tomorrow is my exam and i haven't learn anything"
        )
        with (
            patch.object(retrieval_v2, "_direct_fetch_sources", lambda q: []),
            patch.object(retrieval_v2, "_ddg_search", _capture),
            patch.object(retrieval_v2, "_langsearch_search", lambda q, mr=6: []),
            patch.object(retrieval_v2, "_serper_search", lambda q, mr=6: []),
            patch.object(retrieval_v2, "_google_scrape_search", lambda q, mr=6: []),
        ):
            results = retrieve_sources(profiled_query, max_results=6)
        self.assertTrue(seen, "an engine should have been called")
        for query in seen:
            self.assertNotIn("Swapnil", query, f"name leaked into engine query: {query!r}")
            self.assertNotIn("Shinde", query)
            self.assertNotIn("USER_PROFILE", query)
        # And the mashed title the engine returned is cleaned, not passed on.
        self.assertEqual(len(results), 1)
        self.assertNotIn("Data Analyst", results[0]["title"])
        self.assertEqual(
            results[0]["title"],
            "Swapnil Shinde - Senior Business Analyst | Digital ... - LinkedIn",
        )


class TestTitleCleaning(unittest.TestCase):
    """Order 2c: mashed multi-title strings become one readable title."""

    def test_linkedin_mash_cut_at_glued_title(self):
        title = (
            "Swapnil Shinde - Senior Business Analyst | Digital ... - LinkedIn"
            "Swapnil Shinde - Building internet of agents @Zynd | LinkedIn"
            "Swapnil Shinde - Data Analyst | Data Scientist | Python ..."
        )
        self.assertEqual(
            _clean_source_title(title),
            "Swapnil Shinde - Senior Business Analyst | Digital ... - LinkedIn",
        )

    def test_instagram_blogger_glue_cut(self):
        title = (
            "Swapnil Shinde (@swapnil) • Instagram photos and videos"
            "Blogger: User Profile: Swapnil Shinde"
            "Swapnil Shinde (@swapnil__official) • Instagram photos and videos"
        )
        self.assertEqual(
            _clean_source_title(title),
            "Swapnil Shinde (@swapnil) • Instagram photos and videos",
        )

    def test_facebook_description_mash_keeps_site_suffix(self):
        title = (
            '"The right college doesn\'t just give you a degree... it shapes '
            'your future." Every successful career begins with the right '
            'guidance, the right opportunities, and the rig | K K Wagh Polytechnic'
        )
        self.assertEqual(
            _clean_source_title(title),
            '"The right college doesn\'t just give you a degree... | K K Wagh Polytechnic',
        )

    def test_clean_titles_pass_through(self):
        for title in (
            "85 questions with answers in SUSTAINABILITY MANAGEMENT | Science topic",
            "I am not a gay man: Bollywood designer Swapnil Shinde comes ...",
            "Swapnil Shinde - Senior Business Analyst | Digital ... - LinkedIn",
            "Paris - Wikipedia",
        ):
            self.assertEqual(_clean_source_title(title), title)


class TestSourceRelevanceFilter(unittest.TestCase):
    """Order 2b: only sources supporting the question/answer survive."""

    def test_name_only_overlap_scores_zero(self):
        source = {
            "title": "Swapnil Shinde - Senior Business Analyst | Digital",
            "url": "https://www.linkedin.com/in/shindeswapnils",
            "snippet": "View Swapnil Shinde's profile on LinkedIn.",
        }
        score = _query_source_overlap_score(
            "Swapnil Shinde Tomorrow exam", source, NAME_TERMS)
        self.assertEqual(score, 0.0)

    def test_zero_overlap_scores_zero_despite_good_domain(self):
        source = {
            "title": "Theses and Dissertations Available from ProQuest",
            "url": "https://docs.lib.purdue.edu/dissertations/",
            "snippet": "Theses and dissertations available from ProQuest Purdue e-Pubs.",
        }
        score = _query_source_overlap_score(Q4, source, NAME_TERMS)
        self.assertEqual(score, 0.0)

    def test_q1_profile_sources_all_dropped_no_fallback(self):
        selected, diag = _evaluate_sources(
            Q1, Q1_PROFILE_SOURCES, excluded_terms=NAME_TERMS)
        self.assertEqual(selected, [])
        self.assertEqual(diag["selected_sources"], 0)

    def test_q4_only_topic_page_survives_query_stage(self):
        selected, _ = _evaluate_sources(
            Q4, Q4_SOURCES, excluded_terms=NAME_TERMS)
        urls = [s["url"] for s in selected]
        self.assertNotIn("https://www.youtube.com/watch?v=0op2v75_DR0", urls)
        self.assertNotIn("https://ipindia.gov.in/storage/uploads/docs-operator/a3330c87.pdf", urls)
        self.assertNotIn("https://gist.github.com/Rajayaswanthvarma/0a87e88ff18f1075e0ec7d37b5296a1e", urls)
        self.assertNotIn("https://docs.lib.purdue.edu/dissertations/", urls)
        self.assertNotIn("https://www.linkedin.com/in/snehalshinde", urls)

    def test_profile_sources_dropped_even_with_topic_words(self):
        # A LinkedIn profile that happens to mention the topic in its
        # snippet is still a profile page, not a source — unless the
        # question explicitly asks about that platform.
        sources = [{
            "title": "Swapnil Shinde - Sustainable Happiness Researcher | LinkedIn",
            "url": "https://www.linkedin.com/in/swapnil-shinde-x",
            "snippet": "Researching sustainable happiness and exam preparation.",
        }]
        selected, _ = _evaluate_sources(
            Q4, sources, excluded_terms=NAME_TERMS)
        self.assertEqual(selected, [])

    def test_profile_sources_kept_when_platform_explicitly_asked(self):
        sources = [{
            "title": "Swapnil Shinde | LinkedIn",
            "url": "https://www.linkedin.com/in/swapnil-shinde-x",
            "snippet": "Swapnil Shinde on LinkedIn, software engineer.",
        }]
        selected, _ = _evaluate_sources(
            "find my LinkedIn profile", sources, excluded_terms=NAME_TERMS)
        self.assertEqual(len(selected), 1)

    def test_relevant_source_kept(self):
        sources = [{
            "title": "Sustainable Happiness - Positive Psychology Research",
            "url": "https://example.edu/sustainable-happiness",
            "snippet": "Sustainable happiness research covers positive psychology, well-being and long-term happiness practices.",
        }]
        selected, _ = _evaluate_sources(
            Q4, sources, excluded_terms=NAME_TERMS)
        self.assertEqual(len(selected), 1)


class TestAnswerGroundingFilter(unittest.TestCase):
    """Order 2b: only sources supporting a claim in the ANSWER show."""

    def test_q4_junk_sources_dropped_against_answer(self):
        kept = _filter_sources_by_answer(Q4_ANSWER, Q4_SOURCES, Q4, NAME_TERMS)
        urls = [s["url"] for s in kept]
        for junk in (
            "https://www.youtube.com/watch?v=0op2v75_DR0",  # surgery video
            "https://ipindia.gov.in/storage/uploads/docs-operator/a3330c87.pdf",  # patent PDF
            "https://gist.github.com/Rajayaswanthvarma/0a87e88ff18f1075e0ec7d37b5296a1e",
            "https://docs.lib.purdue.edu/dissertations/",
            "https://www.facebook.com/KKWaghPolytechincNashik/videos/2258252971653276/",
            "https://www.linkedin.com/in/snehalshinde",
        ):
            self.assertNotIn(junk, urls, f"{junk} supports no claim in the Q4 answer")

    def test_q1_answer_keeps_no_profile_sources(self):
        kept = _filter_sources_by_answer(
            Q1_ANSWER, Q1_PROFILE_SOURCES, Q1, NAME_TERMS)
        self.assertEqual(kept, [])

    def test_attached_document_always_survives(self):
        sources = [{"title": "Attached document", "url": "", "snippet": "x"}]
        kept = _filter_sources_by_answer(Q4_ANSWER, sources, Q4, NAME_TERMS)
        self.assertEqual(len(kept), 1)

    def test_supporting_source_survives(self):
        sources = [{
            "title": "Triple Bottom Line - Sustainability Management",
            "url": "https://example.edu/triple-bottom-line",
            "snippet": "The triple bottom line integrates economic, environmental and social goals in sustainability management.",
        }]
        kept = _filter_sources_by_answer(Q4_ANSWER, sources, Q4, NAME_TERMS)
        self.assertEqual(len(kept), 1)


class TestAboutMeAnswer(unittest.TestCase):
    """Order 2d: about-me answers come only from the saved profile."""

    def test_q2_uses_saved_subjects_never_stranger_careers(self):
        answer = _about_me_answer(Q2, PROFILE_METADATA, "en")
        self.assertIn("DBMS", answer)
        self.assertIn("Sustainable Happiness", answer)
        for stranger_claim in ("Deloitte", "PitchBook", "Java", "Spring Boot", "fintech", "blockchain"):
            self.assertNotIn(stranger_claim, answer)

    def test_q2_without_saved_subjects_is_honest_not_invented(self):
        answer = _about_me_answer(Q2, {"user_profile": {"name": "Swapnil Shinde"}}, "en")
        self.assertIn("aren't saved yet", answer)
        for stranger_claim in ("Deloitte", "PitchBook", "Java", "Spring Boot"):
            self.assertNotIn(stranger_claim, answer)

    def test_profile_name_terms(self):
        self.assertEqual(
            _profile_name_terms(PROFILE_METADATA), frozenset({"swapnil", "shinde"}))
        self.assertEqual(_profile_name_terms({}), frozenset())


class TestChatEndpointCases(unittest.TestCase):
    """End-to-end through the chat route's fixed code paths (mocked
    model + retrieval — no network, no keys). The frontend no longer
    sends use_web, so these requests send the STALE use_web=True a
    pre-fix client would send: the backend must still decide itself."""

    @classmethod
    def setUpClass(cls):
        from fastapi import FastAPI
        from fastapi.testclient import TestClient
        from app.routes.chat import router

        app = FastAPI()
        app.include_router(router, prefix="/api/v1")
        cls.client = TestClient(app, raise_server_exceptions=False)

    def _post(self, query, **extra):
        body = {
            "user_id": "test-user",
            "session_id": "test-session",
            "query": query,
            "language": "en",
            "use_web": True,  # stale pre-fix client value — must be ignored
            "metadata": {"user_profile": PROFILE_METADATA["user_profile"]},
        }
        body.update(extra)
        return self.client.post("/api/v1/chat", json=body)

    def test_q1_zero_sources_even_with_stale_use_web_true(self):
        with (
            patch("app.routes.chat.save_message"),
            patch("app.routes.chat.get_transcript", return_value=[]),
            patch("app.routes.chat.manager_plan", return_value={}),
            patch("app.routes.chat.learn_from_conversation"),
            patch("app.routes.chat.retrieve_sources") as mock_search,
            patch("app.routes.chat.generate_grounded_answer",
                  return_value=Q1_ANSWER),
        ):
            resp = self._post(Q1, deep_think=False)
        self.assertEqual(resp.status_code, 200, resp.text)
        data = resp.json()
        self.assertEqual(data["sources"], [])
        mock_search.assert_not_called()

    def test_q2_no_stranger_career_claims(self):
        with (
            patch("app.routes.chat.save_message"),
            patch("app.routes.chat.get_transcript", return_value=[]),
            patch("app.routes.chat.manager_plan", return_value={}),
            patch("app.routes.chat.retrieve_sources") as mock_search,
        ):
            resp = self._post(Q2, deep_think=False)
        self.assertEqual(resp.status_code, 200, resp.text)
        data = resp.json()
        self.assertEqual(data["sources"], [])
        self.assertIn("DBMS", data["answer"])
        for stranger_claim in ("Deloitte", "PitchBook", "Java", "Spring Boot"):
            self.assertNotIn(stranger_claim, data["answer"])
        self.assertEqual(
            data["metadata"]["routing"]["selected_route"], "about_me_profile_only")
        mock_search.assert_not_called()

    def test_q4_no_surgery_or_patent_sources(self):
        with (
            patch("app.routes.chat.save_message"),
            patch("app.routes.chat.get_transcript", return_value=[]),
            patch("app.routes.chat.manager_plan", return_value={}),
            patch("app.routes.chat.learn_from_conversation"),
            patch("app.routes.chat.retrieve_knowledge_context", return_value=[]),
            patch("app.routes.chat.retrieve_sources", return_value=Q4_SOURCES) as mock_search,
            patch("app.routes.chat.think_about_sources", return_value=""),
            patch("app.routes.chat.generate_grounded_answer",
                  return_value=Q4_ANSWER),
            patch("app.routes.chat._maybe_prefer_brain_answer",
                  side_effect=lambda w, m, r, t, th, c: (m, "model")),
            patch("app.routes.chat._apply_cross_check",
                  side_effect=lambda w, a, r, t, c, conf: (a, conf)),
            patch("app.routes.chat._has_available_model", return_value=True),
        ):
            # Force the web path for this case: the question explicitly
            # asks for sources, so retrieval runs and the filters must
            # drop the junk instead of the toggle deciding.
            resp = self._post(
                "Sustainable Happiness exam practice questions, search the web for sources",
                deep_think=True)
        self.assertEqual(resp.status_code, 200, resp.text)
        data = resp.json()
        urls = [s["url"] for s in data["sources"]]
        for junk in (
            "https://www.youtube.com/watch?v=0op2v75_DR0",
            "https://ipindia.gov.in/storage/uploads/docs-operator/a3330c87.pdf",
            "https://gist.github.com/Rajayaswanthvarma/0a87e88ff18f1075e0ec7d37b5296a1e",
            "https://docs.lib.purdue.edu/dissertations/",
            "https://www.linkedin.com/in/snehalshinde",
        ):
            self.assertNotIn(junk, urls)
        # The query that reached retrieval must not contain the name.
        called_query = mock_search.call_args.args[0]
        self.assertNotIn("Swapnil", called_query)
        self.assertNotIn("USER_PROFILE", called_query)

    def test_stream_q2_about_me_branch(self):
        with (
            patch("app.routes.chat.save_message"),
            patch("app.routes.chat.get_transcript", return_value=[]),
            patch("app.routes.chat.manager_plan", return_value={}),
            patch("app.routes.chat.retrieve_sources") as mock_search,
        ):
            resp = self.client.post("/api/v1/chat/stream", json={
                "user_id": "test-user",
                "session_id": "test-session",
                "query": Q2,
                "language": "en",
                "use_web": True,
                "deep_think": False,
                "metadata": {"user_profile": PROFILE_METADATA["user_profile"]},
            })
        self.assertEqual(resp.status_code, 200, resp.text)
        self.assertIn("about_me_profile_only_stream", resp.text)
        for stranger_claim in ("Deloitte", "PitchBook", "Java", "Spring Boot"):
            self.assertNotIn(stranger_claim, resp.text)
        mock_search.assert_not_called()


class TestFallbackSearchGating(unittest.TestCase):
    """generation_v2 fallback must not re-introduce a web search the
    chat route already decided against."""

    def test_fallback_does_not_search_for_exam_question(self):
        from app.services.generation_v2 import _fallback_answer

        profiled = (
            "[USER_PROFILE]\nName: Swapnil Shinde\n[/USER_PROFILE]"
            "\n\nUser request: Tomorrow is my exam and i haven't learn anything"
        )
        with patch(
            "app.services.retrieval_v2.retrieve_sources"
        ) as mock_search:
            answer = _fallback_answer(profiled, [], "en")
        mock_search.assert_not_called()
        self.assertIn("couldn't verify", answer)

    def test_fallback_still_searches_for_explicit_web_request(self):
        from app.services.generation_v2 import _fallback_answer

        with patch(
            "app.services.retrieval_v2.retrieve_sources", return_value=[]
        ) as mock_search:
            _fallback_answer(
                "search the web for the latest quantum computing breakthroughs",
                [], "en")
        mock_search.assert_called_once()
        called_query = mock_search.call_args.args[0]
        self.assertNotIn("USER_PROFILE", called_query)


class TestExportTablesKeepTogether(unittest.TestCase):
    """Order 2e: export tables never split mid-table across a page."""

    def _pages(self, pdf_bytes: bytes) -> list[str]:
        return [(p.extract_text() or "") for p in PdfReader(io.BytesIO(pdf_bytes)).pages]

    def test_short_table_moves_whole_to_next_page(self):
        # 24 filler lines leave ~20-40mm free: the OLD renderer
        # (_ensure_space 20mm) started the table on page 1 and split
        # it — header on both pages. The fixed renderer moves it whole.
        filler = "\n".join(
            f"Filler line {i} with some words to take a line of text."
            for i in range(24)
        )
        table = (
            "|Theme|Subtopics|Why It Matters|\n|---|---|---|\n"
            + "\n".join(
                f"| Theme {i} | Subtopics here | Why it matters |" for i in range(4)
            )
        )
        pages = self._pages(
            generate_notes_pdf(title="T", content=filler + "\n\n" + table, subject="t"))
        header_pages = [i for i, t in enumerate(pages) if "Why It Matters" in t]
        self.assertEqual(header_pages, [1], "table header must appear on exactly one page")
        row_pages = {i for i, t in enumerate(pages) if "Theme 3" in t}
        self.assertEqual(row_pages, {1}, "last row must be on the header's page")

    def test_long_table_still_splits_with_repeated_header(self):
        rows = [
            [f"Theme {i}", "Subtopics here and more words to wrap a bit",
             "Why it matters for the exam"]
            for i in range(40)
        ]
        table = (
            "|Theme|Subtopics|Why It Matters|\n|---|---|---|\n"
            + "\n".join("| " + " | ".join(r) + " |" for r in rows)
        )
        pages = self._pages(
            generate_notes_pdf(title="T", content="## Big table\n\n" + table, subject="t"))
        self.assertGreater(len(pages), 1)
        header_pages = [i for i, t in enumerate(pages) if "Why It Matters" in t]
        self.assertGreaterEqual(len(header_pages), 2, "long table must repeat its header")


if __name__ == "__main__":
    unittest.main()
