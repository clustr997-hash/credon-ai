"""Skill registry — loads SKILL.md packages and matches them to intent.

Shape (agentskills.io, as used by Claude and Antigravity — the shape and
behaviour are copied, not their brands): each skill is a folder
``backend/app/skills/<name>/SKILL.md`` whose YAML frontmatter says what the
skill does AND when to use it. Progressive disclosure: callers see only
names + descriptions until a skill matches, then load its full
instructions via :func:`get_skill`.

Frontmatter is parsed with the stdlib only — PyYAML is not in
``backend/requirements.txt``, so no new dependency is introduced. The
parser handles the flat ``key: value`` frontmatter this registry writes
(single-line scalars, optionally double-quoted); anything else is read as
a plain string. A malformed package is skipped, never fatal: a broken
SKILL.md must not take chat down.

Matching (:func:`match_skill`) is keyword/intent scoring against the
``description`` + ``when_to_use`` text:

* ``when_to_use`` trigger phrases (double-quoted segments, plus ``;``- /
  ``,``-separated segments) score by content-word overlap with the query;
  an exact substring hit scores 1.0.
* Description keywords score by how many distinctive words the query
  shares with the skill's description + when_to_use text.
* A skill only wins at confidence >= :data:`MATCH_THRESHOLD` (0.70), with
  at least 2 matched content words (or a short phrase matched in full),
  and a clear margin over the runner-up — so a plain question such as
  "what is the capital of France" matches nothing, and a genuinely
  ambiguous ask ("write tests and review my code") matches nothing
  instead of guessing.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

SKILLS_DIR = Path(__file__).resolve().parent

#: Minimum confidence for a skill to be suggested. Deliberately high:
#: a false suggestion hijacks a plain question; a missed suggestion just
#: means the user picks the skill from the panel instead.
MATCH_THRESHOLD = 0.70

#: Minimum margin between the best and second-best skill; closer than
#: this, the intent is ambiguous and no skill is suggested.
_AMBIGUITY_MARGIN = 0.08

#: Words too generic to count as skill intent on their own.
_STOPWORDS = {
    "the", "and", "for", "with", "from", "that", "this", "what", "when",
    "where", "which", "into", "about", "your", "yours", "mine", "our",
    "their", "there", "here", "then", "than", "also", "just", "like",
    "make", "write", "give", "show", "help", "want", "need", "tell",
    "explain", "describe", "find", "create", "get", "use", "using",
    "work", "thing", "stuff", "please", "really", "much", "many",
    "some", "more", "most", "other", "over", "under", "between",
    "does", "did", "can", "could", "should", "would", "will", "shall",
    "are", "was", "were", "been", "being", "have", "has", "had", "how",
    "why", "who", "whom", "whose", "let", "lets", "one", "two", "per",
}

#: Short words that are still meaningful (kept despite the length rule).
_KEEP_SHORT = {"csv", "pyq", "sql", "pdf", "ai", "app", "bug", "dsa"}


@dataclass(frozen=True)
class Skill:
    """One skill package, as declared by its SKILL.md frontmatter."""

    name: str
    description: str
    when_to_use: str = ""
    inputs: str = ""
    outputs: str = ""
    route: str = ""
    mode: str = ""
    instructions: str = ""
    path: Path | None = None

    @property
    def title(self) -> str:
        return self.name.replace("-", " ").title()


@dataclass(frozen=True)
class SkillMatch:
    skill: Skill
    confidence: float
    matched_phrase: str = ""


# ── frontmatter parsing (stdlib only) ─────────────────────────────

def _parse_frontmatter(text: str) -> tuple[dict[str, str], str]:
    """Split a SKILL.md into (frontmatter dict, body). No frontmatter →
    ({}, whole text). Raises ValueError on a malformed frontmatter block.
    """
    if not text.startswith("---"):
        return {}, text
    end = text.find("\n---", 3)
    if end < 0:
        raise ValueError("SKILL.md frontmatter is not closed with ---")
    raw = text[3:end].strip("\n")
    body = text[end + 4:].lstrip("\n")
    fields: dict[str, str] = {}
    for line in raw.splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        if ":" not in line:
            raise ValueError(f"bad frontmatter line: {line!r}")
        key, value = line.split(":", 1)
        key = key.strip()
        value = value.strip()
        # Strip surrounding quotes only for a SINGLE quoted string:
        # a value like "a", "b" starts and ends with a quote but is a
        # list of phrases, not one string — stripping its outer quotes
        # would corrupt it.
        if (
            len(value) >= 2
            and value[0] == value[-1]
            and value[0] in "\"'"
            and value[0] not in value[1:-1]
        ):
            value = value[1:-1]
        fields[key] = value
    return fields, body


def _load_skill_file(path: Path) -> Skill | None:
    """Parse one SKILL.md; None when it is missing, malformed, or has no
    name/description. Never raises — a broken package is skipped."""
    try:
        fields, body = _parse_frontmatter(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, ValueError):
        return None
    name = fields.get("name", "").strip()
    description = fields.get("description", "").strip()
    if not name or not description:
        return None
    return Skill(
        name=name,
        description=description,
        when_to_use=fields.get("when_to_use", "").strip(),
        inputs=fields.get("inputs", "").strip(),
        outputs=fields.get("outputs", "").strip(),
        route=fields.get("route", "").strip(),
        mode=fields.get("mode", "").strip(),
        instructions=body.strip(),
        path=path,
    )


def list_skills() -> list[Skill]:
    """All parseable skill packages, sorted by name.

    Document-format skills (pdf/docx/pptx/xlsx, owned by the sibling
    worker) live in the same directory and are listed here too — the
    registry is the one place that sees every package.
    """
    skills: list[Skill] = []
    if not SKILLS_DIR.is_dir():
        return skills
    for path in sorted(SKILLS_DIR.glob("*/SKILL.md")):
        skill = _load_skill_file(path)
        if skill is not None:
            skills.append(skill)
    skills.sort(key=lambda s: s.name)
    return skills


def get_skill(name: str) -> Skill | None:
    """Load one skill package by name (case-insensitive), or None."""
    wanted = (name or "").strip().lower()
    if not wanted:
        return None
    for skill in list_skills():
        if skill.name.lower() == wanted:
            return skill
    return None


# ── intent matching ───────────────────────────────────────────────

_WORD_RE = re.compile(r"[a-z0-9][a-z0-9+\-#]*")
_QUOTED_RE = re.compile(r'"([^"]+)"')


def _content_words(text: str) -> set[str]:
    words = set()
    for word in _WORD_RE.findall(text.lower()):
        word = word.strip("+-#")
        if not word:
            continue
        if len(word) < 3 and word not in _KEEP_SHORT:
            continue
        if word in _STOPWORDS:
            continue
        words.add(word)
    return words


def _trigger_phrases(when_to_use: str) -> list[str]:
    """Trigger phrases from when_to_use: double-quoted segments first,
    then the remaining text split on ';' and ','."""
    phrases = [p.strip() for p in _QUOTED_RE.findall(when_to_use) if p.strip()]
    rest = _QUOTED_RE.sub(" ", when_to_use)
    for part in re.split(r"[;,]", rest):
        part = part.strip().strip("\"'")
        if part:
            phrases.append(part)
    return phrases


def _score_skill(skill: Skill, query: str) -> tuple[float, str]:
    """(confidence, matched phrase) for one skill against the query."""
    q_lower = query.lower()
    q_words = _content_words(query)
    if not q_words:
        return 0.0, ""

    best_phrase = 0.0
    best_phrase_text = ""
    for phrase in _trigger_phrases(skill.when_to_use):
        p_words = _content_words(phrase)
        if not p_words:
            continue
        if phrase.lower() in q_lower:
            overlap, matched = 1.0, len(p_words)
        else:
            matched = len(q_words & p_words)
            overlap = matched / len(p_words)
        # A phrase only counts when it really fires: fully matched (even
        # a short phrase like "quiz me"), or >=60% overlap with at least
        # 2 matched content words.
        if overlap >= 1.0 or (overlap >= 0.6 and matched >= 2):
            if overlap > best_phrase:
                best_phrase = overlap
                best_phrase_text = phrase

    skill_words = _content_words(f"{skill.description} {skill.when_to_use}")
    matched_kw = q_words & skill_words
    keyword_score = len(matched_kw) / 3.0 if len(matched_kw) >= 2 else 0.0
    keyword_score = min(keyword_score, 1.0)

    if best_phrase >= keyword_score:
        return best_phrase, best_phrase_text
    return keyword_score, ""


def match_skill(query: str) -> SkillMatch | None:
    """Best-matching skill for a user message, or None.

    Returns None when nothing reaches :data:`MATCH_THRESHOLD`, and when
    the top two skills are within :data:`_AMBIGUITY_MARGIN` of each other
    (ambiguous intent — never guess). Never raises.
    """
    if not query or not query.strip():
        return None
    try:
        scored: list[tuple[float, str, Skill]] = []
        for skill in list_skills():
            confidence, phrase = _score_skill(skill, query.strip())
            if confidence >= MATCH_THRESHOLD:
                scored.append((confidence, phrase, skill))
        if not scored:
            return None
        scored.sort(key=lambda item: item[0], reverse=True)
        best_conf, best_phrase, best_skill = scored[0]
        if len(scored) > 1 and (best_conf - scored[1][0]) < _AMBIGUITY_MARGIN:
            return None
        return SkillMatch(skill=best_skill, confidence=best_conf, matched_phrase=best_phrase)
    except Exception:
        return None
