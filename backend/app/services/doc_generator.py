"""Document generation service — PDF notes, cheat sheets, PYQ compilations.

Exports:
  generate_notes_pdf(title, content, subject, metadata) -> bytes
  generate_cheat_sheet_pdf(title, points, subject) -> bytes
  generate_pyq_pdf(title, questions, subject, year) -> bytes

Typography
----------
PDFs are set in Inter (SIL Open Font License). The fonts are committed
under ``backend/app/assets/fonts/`` as base64 text files (``*.ttf.b64``,
because the GitHub push tooling only accepts UTF-8 text) and are
decoded at first use into a temp cache dir — no runtime download, so
the Render deploy works offline. Inter is the same family the chat UI
already uses, so a PDF export looks like the chat it came from. If the
font files are ever missing or undecodable, rendering falls back to
Helvetica.

Hierarchy (was flat before — title, question, answer and sources all
looked the same weight/size):
  * brand bar + document title (bold, 22pt), with clear air between
    the title rule and the first content
  * ``#`` / ``##`` / ``###`` headings (16 / 13.5 / 12pt bold)
  * ``Question`` / ``Answer`` labels (small bold caps, 11pt, accent colour)
  * question paragraph bold 12.5pt, body 11pt, bullets/numbered lists indented, blockquotes italic
  * one Q&A pair is separated from the next by extra air (plus the
    ``---`` rule where the export uses one), never by a wall of text
  * ``Sources:`` citations as numbered ``[n] Title`` lines with the
    real URL underneath on its own line as a clickable link — never a
    bare "Source" — with a hairline under the Sources heading and a
    clear gap between entries

Glyph safety: every string passes through :func:`_safe_text`, which
checks characters against the embedded font's cmap. Emoji (no glyph
in Inter) are removed, Devanagari runs become ``[Hindi text]``
(Inter has no Devanagari glyphs), and anything else the font cannot
render is dropped — never replaced with "?" or a tofu box.

Content sanity: model-generated points / quiz items pass through
``app.services.content_sanity`` before rendering. That module fixes
only slips verifiable from general knowledge (e.g. "Rankine" claimed
as a refrigeration cycle, the nonsense rating "SEER-EIR"); anything
dubious but unverifiable is left untouched.

Best explanation, not bare bullets (round-3 phone test): the shipped
"How to create a cheat-sheet quickly" PDF was 10 one-line fragments
with zero explanations, zero examples, zero structure. A cheat sheet
must now be the BEST version of the thing asked for:
  * every key point gets a 1-3 sentence explanation in plain language
    (see ``build_cheat_sheet_prompt`` — the canonical prompt every
    cheat-sheet caller should use — and the system-prompt rule in
    ``generation_v2`` that says the same);
  * points may be structured dicts {"title", "explanation",
    "example"}; the renderer prints the title bold, the explanation
    as body text, and the example as an italic line, keeping each
    point together on one page;
  * ``generate_cheat_sheet_pdf`` takes optional ``how_to_use`` text
    and a ``common_mistakes`` list, rendered as their own sections;
  * ``assess_cheat_sheet_points`` / ``is_bare_bullet_list`` detect
    the old failure shape deterministically (a point counts as
    explained when it carries real explanatory text — >= 15 words or
    >= 2 sentences, or a non-empty explanation field). The renderer
    cannot invent explanations for bare points, so the check is the
    gate: callers must not ship a sheet it flags as bare.

Titles are cleaned, never dumped (round 4, Worker 13): the shipped
"Exam prep: Sustainable happiness. Make a cheat-sheet (8-12 key
points) and a 10-" PDFs carried the raw user goal as the title,
truncated mid-sentence at 80 chars. ``clean_document_title`` derives
a topic-only title (first sentence, instruction clauses and skill
prefixes stripped, word-boundary truncation with an ellipsis) and
both PDF generators apply it, so a raw goal can never reach a title
block again.

Markdown hygiene (round 4, Worker 13): ``_strip_markdown`` keeps
``**bold**`` for the ``markdown=True`` render paths, but table cells
and title/heading lines are rendered WITHOUT markdown parsing — a
``**`` there printed literally (the shipped cheat-sheet's "Key
terms" table showed "**Kindness Actions**"). ``strip_markdown_markers``
removes every marker for those plain-text paths, and
``_strip_markdown`` drops a lone unmatched ``**`` instead of letting
it leak. A cheat-sheet point whose explanation was folded into its
title ("Optimism Cultivation – Reframing...") also renders wrong:
``_split_title_explanation`` now splits on an explicit ``:`` / ``–``
separator with only >= 4 words of tail, so the explanation becomes
its own body line instead of a bold title.

The "Key terms at a glance" table is GONE (round 4, Worker 13): it
was capped at 8 rows (so 4 of 12 terms never appeared) and its
"What it means" column repeated each point's explanation verbatim —
a partial duplicate that added nothing the numbered list did not
already say. The list already carries term + explanation + example,
so no table column can add value without inventing facts; the table
was removed rather than shipped partial. The notes-path
``_render_table`` (real Markdown tables from chat content) stays,
with plain-stripped cells.

Layout guarantees (added after a shipped cheat-sheet + quiz PDF put
the "Quiz" heading on the same line as the last bullet and split a
question from its answer across a page break):
  * a "Quiz" section heading always starts a fresh page in rendered
    notes content (a real section break, never glued to the last
    bullet), and no section heading is ever the last line of a page
  * a quiz question is never separated from its answer: the whole
    Q&A block is measured first and moved to the next page when it
    does not fit in the remaining space
  * a quiz answer carries a one-line "Why:" explanation (round 4,
    Worker 13): the shipped quiz answers were bare one-word phrases
    ("Ans: Gratitude") with no reason attached. ``generate_pyq_pdf``
    renders an ``explanation`` / ``why`` field when the item has one;
    the exam pipeline must supply it (prompt + derivation from the
    cheat-sheet points) — the renderer never invents one.
"""

from __future__ import annotations

from __future__ import annotations

import base64
import hashlib
import json
import re
import tempfile
from pathlib import Path
from typing import Any

try:  # sanity pass over model-generated points / quiz items
    from .content_sanity import sanitize_points, sanitize_quiz, sanitize_text
except ImportError:  # pragma: no cover - direct module import
    def sanitize_points(points):  # type: ignore[no-redef]
        return list(points), []

    def sanitize_quiz(questions):  # type: ignore[no-redef]
        return [dict(q) for q in questions], []

    def sanitize_text(text):  # type: ignore[no-redef]
        return text, []

# ---------------------------------------------------------------------------
# Fonts
# ---------------------------------------------------------------------------

_FONTS_DIR = Path(__file__).resolve().parent.parent / "assets" / "fonts"
_FONT_NAMES = {
    "": "Inter-Regular",
    "B": "Inter-Bold",
    "I": "Inter-Italic",
    "BI": "Inter-BoldItalic",
}


def _resolve_font_files() -> dict[str, Path]:
    """Resolve the four Inter font files as real .ttf paths for fpdf2.

    The fonts are committed as base64 text (``*.ttf.b64``) because the
    GitHub push tooling only accepts UTF-8 text files. At first use
    each one is decoded into a temp cache dir (never the repo) and the
    decoded path is handed to fpdf2 exactly as the old committed .ttf
    file was. A real ``*.ttf`` sitting next to the .b64 file is
    preferred when present (local dev convenience). The cache file
    name carries a hash of the decoded bytes, so a changed font never
    collides with a stale cached copy. Any failure returns {} and the
    caller falls back to Helvetica.
    """
    resolved: dict[str, Path] = {}
    try:
        cache = Path(tempfile.gettempdir()) / "credon-inter-fonts"
        cache.mkdir(parents=True, exist_ok=True)
        for style, name in _FONT_NAMES.items():
            ttf = _FONTS_DIR / f"{name}.ttf"
            if ttf.is_file():
                resolved[style] = ttf
                continue
            b64_path = _FONTS_DIR / f"{name}.ttf.b64"
            data = base64.b64decode(b64_path.read_text(encoding="ascii"))
            digest = hashlib.sha256(data).hexdigest()[:16]
            cached = cache / f"{name}-{digest}.ttf"
            if not (
                cached.is_file()
                and hashlib.sha256(cached.read_bytes()).hexdigest()[:16] == digest
            ):
                cached.write_bytes(data)
            resolved[style] = cached
    except Exception:
        return {}
    return resolved if len(resolved) == len(_FONT_NAMES) else {}


_FONT_FILES = _resolve_font_files()
_FONTS_OK = bool(_FONT_FILES)
FONT_FAMILY = "Inter" if _FONTS_OK else "Helvetica"

# Accent / text colours (Credon ember orange, darkened for print).
ACCENT = (180, 84, 32)
LINK_BLUE = (37, 99, 235)
DIM = (70, 70, 70)
FAINT = (130, 130, 130)


def _load_cmap() -> set[int] | None:
    """Codepoints the embedded font can render, or None to fall back
    to latin-1 (when the font files are missing)."""
    if not _FONTS_OK:
        return None
    try:
        from fontTools.ttLib import TTFont  # fpdf2 dependency

        return set(TTFont(str(_FONT_FILES[""])).getBestCmap().keys())
    except Exception:
        return None


_FONT_CMAP = _load_cmap()

# ---------------------------------------------------------------------------
# Safe text
# ---------------------------------------------------------------------------

# Emoji / pictographs have no glyph in Inter: strip them instead of
# letting a fallback turn each one into "?" — that is the "Hey! ?"
# greeting and the "?" section headings in old exported chat PDFs.
_EMOJI_RANGES = (
    (0x1F000, 0x1FAFF),  # emoticons, pictographs, symbols
    (0x2600, 0x27BF),  # misc symbols and dingbats
    (0x2B00, 0x2BFF),  # misc symbols and arrows
    (0x2190, 0x21FF),  # arrows
    (0xFE00, 0xFE0F),  # variation selectors
    (0x200D, 0x200D),  # zero-width joiner
)


def _is_emoji(cp: int) -> bool:
    # Keep a symbol if the font actually has a glyph for it (Inter
    # covers ->, check marks, stars, ...). Strip it only when the
    # font cannot render it.
    if _FONT_CMAP is not None and cp in _FONT_CMAP:
        return False
    return any(lo <= cp <= hi for lo, hi in _EMOJI_RANGES)


# ASCII fallbacks, used only when the font lacks the glyph.
_FALLBACKS = {
    "\u2248": "~=",
    "\u2260": "!=",
    "\u2264": "<=",
    "\u2265": ">=",
    "\u221a": "sqrt",
    "\u221e": "infinity",
    "\u00d7": "x",
    "\u00f7": "/",
    "\u2192": "->",
    "\u2190": "<-",
    "\u2194": "<->",
    "\u2713": "[x]",
    "\u2714": "[x]",
    "\u2717": "[ ]",
    "\u2605": "*",
    "\u2b50": "*",
}

# Inter has no Devanagari glyphs. Mark such runs honestly instead of
# silently deleting a user's words.
_DEVANAGARI_RE = re.compile(r"[\u0900-\u097F]+")


def _safe_text(text: str) -> str:
    """Make text safe for the PDF font.

    Emoji are removed (not replaced with '?'), Devanagari runs become
    a ``[Hindi text]`` marker, and any remaining character the font
    cannot render is dropped rather than turned into a stray '?'
    glyph or a tofu box.
    """
    if not isinstance(text, str):
        text = str(text)
    text = _DEVANAGARI_RE.sub(" [Hindi text] ", text)
    out: list[str] = []
    for ch in text:
        cp = ord(ch)
        if ch in ("\n", "\t") or cp >= 32:
            if _is_emoji(cp):
                continue
            if _FONT_CMAP is not None:
                if cp in _FONT_CMAP:
                    out.append(ch)
                elif ch in _FALLBACKS:
                    out.append(_FALLBACKS[ch])
                # else: drop — never "?" or a box.
            else:
                out.append(ch)
    text = "".join(out)
    if _FONT_CMAP is None:
        # Helvetica fallback: latin-1 only, drop the rest.
        text = text.encode("latin-1", errors="ignore").decode("latin-1")
    return text


_URL_RE = re.compile(r"https?://\S+")


def _strip_markdown(text: str) -> str:
    """Convert basic Markdown to plain text for PDF rendering.

    ``**bold**`` is kept: the content renderer passes it to fpdf2
    with ``markdown=True`` so it actually renders bold. Single-asterisk
    italics (which fpdf2 markdown does not support) become plain text.

    URLs are stashed first: the ``_..._`` italics pattern would
    otherwise eat underscores inside URLs (e.g. a Wikipedia link
    ``Transformer_(deep_learning_...)`` came out corrupted, both as
    visible text and as the clickable link target).
    """
    urls: list[str] = []

    def _stash(m: re.Match[str]) -> str:
        urls.append(m.group(0))
        return f"\x00{len(urls) - 1}\x00"

    text = _URL_RE.sub(_stash, text)
    text = re.sub(r"^#{1,6}\s+", "", text, flags=re.MULTILINE)
    # Single-asterisk italics only (not part of a **bold** pair, which
    # fpdf2 renders with markdown=True). The naive r"\*(.+?)\*" would
    # eat one asterisk off each **bold** marker.
    text = re.sub(r"(?<!\*)\*([^*]+)\*(?!\*)", r"\1", text)
    text = re.sub(r"__(.+?)__", r"\1", text)
    text = re.sub(r"_(.+?)_", r"\1", text)
    # " -- " is an em dash in prose, but fpdf2 markdown reads "--" as
    # a strikethrough marker and swallows it — use a real em dash.
    text = re.sub(r"\s--\s", " \u2014 ", text)
    text = re.sub(r"```[\s\S]*?```", lambda m: m.group().strip("`").strip(), text)
    text = re.sub(r"`(.+?)`", r"\1", text)
    # Links [text](url) → text (URLs live in the Sources section).
    text = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", text)
    text = re.sub(r"\x00(\d+)\x00", lambda m: urls[int(m.group(1))], text)
    # An unmatched "**" has no bold pair for fpdf2 to render, so it
    # would print literally (a model slipping one "**" into a
    # paragraph leaked it into the PDF). Drop the lone marker.
    if text.count("**") % 2 == 1:
        idx = text.rfind("**")
        text = text[:idx] + text[idx + 2 :]
    return text


def strip_markdown_markers(text: str) -> str:
    """Strip ALL Markdown markers to plain text.

    ``_strip_markdown`` deliberately keeps ``**bold**`` for the
    ``markdown=True`` render paths. This is the variant for every
    path that renders WITHOUT markdown parsing — table cells, title
    blocks, section headings, quiz lines — where a kept marker would
    print literally (the shipped "Key terms" table showed
    "**Kindness Actions**"). Links become their text, code spans lose
    their backticks, headings lose their ``#``.
    """
    # Links first: _strip_markdown stashes bare URLs before the link
    # rule runs, and its URL pattern swallows the link's closing
    # paren ("[text](https://…)" would survive untouched). Converting
    # links here keeps only the link text.
    text = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", str(text or ""))
    text = _strip_markdown(text)
    text = text.replace("**", "").replace("__", "")
    text = re.sub(r"`+", "", text)
    text = re.sub(r"(?m)^#{1,6}\s+", "", text)
    # A "*" glued to a word is a leftover italic marker ("*word");
    # a "*" standing alone with spaces around it is maths ("2 * 3")
    # and stays. Single "_" stays too — identifiers ("my_var") win
    # over an unpaired italic marker.
    text = re.sub(r"\*(?=\S)|(?<=\S)\*", "", text)
    return re.sub(r"[ \t]+", " ", text).strip()


# Skill-panel instruction wrappers ("Exam prep: …", "Research
# report: …") that must never reach a document title: the shipped
# PDFs titled themselves with the whole raw goal.
_SKILL_PREFIX_RE = re.compile(
    r"^(exam prep|research report|deep research|build a small tool|"
    r"code review|test writer|security audit|expense calculator)\s*:\s*",
    re.I,
)
# A trailing instruction clause after the topic ("… make a
# cheat-sheet", "… and a 10-question quiz"): cut only when the head
# is a real topic (>= 10 chars), so a topic that IS an instruction
# ("How to make a cheat-sheet quickly") survives intact.
_INSTRUCTION_TAIL_RE = re.compile(
    r"\s+(?:and\s+)?(?:make|create|generate|build|prepare|write|give(?:\s+me)?)"
    r"\s+(?:a\s+|an\s+|the\s+|\d+\s+)?"
    r"(?:cheat[\s-]?sheet|quiz|pdf|notes?|questions?)\b.*$",
    re.I,
)
_MAX_TITLE_CHARS = 60

# Words that stay lowercase inside a title ("Sustainable happiness"
# -> "Sustainable Happiness", but "How to make …" keeps "to").
_TITLE_SMALL_WORDS = frozenset(
    {"a", "an", "the", "and", "or", "of", "to", "in", "on", "for", "with", "at", "by", "vs", "vs."}
)


def _title_case(text: str) -> str:
    """Title-case a topic, preserving acronyms ("PANAS", "SWLS")
    and mixed-case words, and keeping small words lowercase.
    Hyphenated words capitalise each part ("cheat-sheet" ->
    "Cheat-Sheet")."""
    words = text.split(" ")
    out: list[str] = []
    for i, w in enumerate(words):
        core = w.lower().strip(".,:;—–-")
        if i not in (0, len(words) - 1) and core in _TITLE_SMALL_WORDS:
            out.append(w.lower())
        elif len(w) > 1 and any(c.isupper() for c in w[1:]):
            out.append(w)
        else:
            out.append("-".join(p[:1].upper() + p[1:] for p in w.split("-")))
    return " ".join(out)


def clean_document_title(raw: str) -> str:
    """Derive a clean topic-only title from a raw goal or topic.

    Never dumps the raw prompt: strips skill prefixes, keeps only
    the first sentence (the topic — "Sustainable happiness. Make a
    cheat-sheet (8-12 key points) and a 10-question quiz." becomes
    "Sustainable happiness"), drops parenthetical counts and trailing
    instruction clauses, and truncates at a word boundary with an
    ellipsis instead of mid-word mid-sentence. Returns "Exam Prep"
    when nothing usable remains.
    """
    text = strip_markdown_markers(str(raw or "")).strip()
    text = _SKILL_PREFIX_RE.sub("", text)
    # First sentence only — the topic, not the instructions after it.
    parts = re.split(r"(?<=[.?!])\s+", text, maxsplit=1)
    text = parts[0].strip()
    # Cut a trailing instruction clause only when the head left over
    # is a real topic (>= 10 chars): "How to make a cheat-sheet
    # quickly" must survive intact, its head ("How to") is too short.
    m_tail = _INSTRUCTION_TAIL_RE.search(text)
    if m_tail and m_tail.start() >= 10:
        text = text[: m_tail.start()].strip()
    text = re.sub(r"\s*\([^)]*\)\s*", " ", text)
    text = re.sub(r"\s+", " ", text).strip(" .,:;—–-")
    if text:
        text = _title_case(text)
    if len(text) > _MAX_TITLE_CHARS:
        cut = text[:_MAX_TITLE_CHARS].rsplit(" ", 1)[0] or text[:_MAX_TITLE_CHARS]
        text = cut.rstrip(" .,:;—–-") + "…"
    return text or "Exam Prep"


# ---------------------------------------------------------------------------
# PDF scaffolding
# ---------------------------------------------------------------------------


class _CredonPDF:
    """fpdf2 FPDF subclass with a footer on every page."""

    def __new__(cls):
        from fpdf import FPDF  # type: ignore[import-untyped]

        class CredonPDF(FPDF):
            def footer(self) -> None:
                self.set_y(-15)
                self.set_font(FONT_FAMILY, "I", 8)
                self.set_text_color(*FAINT)
                self.cell(
                    0,
                    10,
                    f"Generated by Credon AI  |  Page {self.page_no()}/{{nb}}",
                    align="C",
                )

        return CredonPDF()


def _new_pdf() -> Any:
    pdf: Any = _CredonPDF()
    pdf.set_auto_page_break(auto=True, margin=20)
    if _FONTS_OK:
        for style, path in _FONT_FILES.items():
            pdf.add_font(FONT_FAMILY, style, str(path))
    pdf.alias_nb_pages()
    pdf.add_page()
    return pdf


def _cell_line(pdf: Any, w: float, h: float, text: str, align: str = "L") -> None:
    """Write one line while supporting both fpdf2 and legacy pyfpdf APIs."""
    try:
        pdf.cell(w, h, text, new_x="LMARGIN", new_y="NEXT", align=align)
    except TypeError:
        pdf.cell(w, h, text, ln=True, align=align)


def _pdf_bytes(pdf: Any) -> bytes:
    """Return PDF bytes across fpdf2/pyfpdf output variants."""
    try:
        raw = pdf.output(dest="S")
    except TypeError:
        raw = pdf.output()

    if isinstance(raw, (bytes, bytearray)):
        return bytes(raw)
    if isinstance(raw, str):
        return raw.encode("latin-1", errors="replace")
    return bytes(raw)


def _multi_cell_full(pdf: Any, h: float, text: str, markdown: bool = False) -> None:
    """Full-width multi_cell that works on fpdf2 2.x.

    fpdf2's multi_cell defaults new_x to RIGHT, so a following
    multi_cell(0, ...) would see zero available width and raise
    "Not enough horizontal space to render a single character".
    Reset x to the left margin first.
    """
    pdf.set_x(pdf.l_margin)
    pdf.multi_cell(0, h, text, markdown=markdown)


def _rule(pdf: Any, color: tuple[int, int, int] = (200, 200, 200)) -> None:
    pdf.set_draw_color(*color)
    pdf.line(pdf.l_margin, pdf.get_y(), pdf.w - pdf.r_margin, pdf.get_y())
    pdf.ln(4)


# ---------------------------------------------------------------------------
# Layout guards — keep headings with their content, keep Q&A pairs whole.
# ---------------------------------------------------------------------------


def _remaining_height(pdf: Any) -> float:
    """Millimetres left before fpdf2's automatic page break fires."""
    return pdf.page_break_trigger - pdf.get_y()


def _at_page_top(pdf: Any) -> bool:
    """True when nothing has been written on the current page yet."""
    return pdf.get_y() <= pdf.t_margin + 5


def _ensure_space(pdf: Any, needed: float) -> None:
    """Start a new page unless ``needed`` mm fit in the space left.

    Used before headings and labels so a heading is never the last
    line of a page, and before a block so it does not start with a
    single orphan line at the bottom.
    """
    if _remaining_height(pdf) < needed:
        pdf.add_page()


def _measure_lines(pdf: Any, text: str, w: float, h: float, markdown: bool = False) -> int:
    """How many lines a full-width multi_cell of ``text`` would take.

    A dry run: nothing is printed and the cursor does not move. The
    caller must have set the font that will be used to render.
    """
    lines = pdf.multi_cell(w=w, h=h, text=text, dry_run=True, output="LINES", markdown=markdown)
    return max(1, len(lines))


def _full_width(pdf: Any) -> float:
    return pdf.w - pdf.l_margin - pdf.r_margin


def _section_heading(pdf: Any, text: str, size: float = 13.5) -> None:
    """A ``##``-style subheading with orphan control: the heading plus
    at least two lines of following content must fit, or the heading
    moves to the next page."""
    _ensure_space(pdf, 7.5 + 2 * 6 + 4)
    pdf.ln(4)
    pdf.set_font(FONT_FAMILY, "B", size)
    pdf.set_text_color(*ACCENT)
    _multi_cell_full(pdf, 7.5, _safe_text(strip_markdown_markers(text)))
    pdf.set_text_color(0, 0, 0)
    pdf.ln(1)
    _rule(pdf, color=(224, 129, 88))


def _brand_header(pdf: Any) -> None:
    """Dark brand bar at the top of the first page."""
    pdf.set_fill_color(7, 20, 30)
    pdf.set_text_color(255, 255, 255)
    pdf.set_font(FONT_FAMILY, "B", 11)
    try:
        pdf.cell(0, 9, "CREDON AI", border=0, ln=True, align="C", fill=True)
    except TypeError:
        pdf.cell(0, 9, "CREDON AI", border=0, new_x="LMARGIN", new_y="NEXT", align="C", fill=True)
    pdf.set_text_color(0, 0, 0)
    # Reset the fill colour: fpdf2 tables capture the *current* fill
    # colour into every cell's style, so leaving the dark brand-bar
    # fill active would paint every table row dark.
    pdf.set_fill_color(255, 255, 255)
    pdf.ln(3)


def _title_block(pdf: Any, title: str, meta: str = "") -> None:
    pdf.set_font(FONT_FAMILY, "B", 22)
    _cell_line(pdf, 0, 12, _safe_text(strip_markdown_markers(title)), align="C")
    if meta:
        pdf.ln(2)
        pdf.set_font(FONT_FAMILY, "I", 10)
        pdf.set_text_color(*DIM)
        _cell_line(pdf, 0, 7, _safe_text(strip_markdown_markers(meta)), align="C")
        pdf.set_text_color(0, 0, 0)
    pdf.ln(4)
    _rule(pdf)
    # Air between the title rule and the first content, so the title
    # reads as a title and not as the first line of the body.
    pdf.ln(2)


# ---------------------------------------------------------------------------
# Structured content rendering (notes / chat transcripts)
# ---------------------------------------------------------------------------

_SOURCE_LINE_RE = re.compile(r"^-\s+(.*?):\s+(https?://\S+)\s*$")
_BULLET_RE = re.compile(r"^[-*\u2022]\s+(.*)$")
_NUMBERED_RE = re.compile(r"^(\d+)[.)]\s+(.*)$")
_TABLE_SEP_RE = re.compile(r"^\|[\s:|-]+\|$")


def _split_table_row(line: str) -> list[str]:
    return [c.strip() for c in line.strip().strip("|").split("|")]


def _parse_markdown_table(block: list[str]) -> tuple[list[str], list[list[str]]] | None:
    """Parse a run of ``|...|`` lines as a Markdown table, or None.

    Requires >= 2 lines, the 2nd a separator row (``|---|---|``), and
    >= 2 columns with at least one data row. A lone ``|`` line (a typo,
    or a code-ish line) is not a table.
    """
    if len(block) < 2:
        return None
    if not _TABLE_SEP_RE.match(block[1].strip()):
        return None
    header = _split_table_row(block[0])
    if len(header) < 2:
        return None
    rows = [_split_table_row(line) for line in block[2:]]
    rows = [r for r in rows if any(c for c in r)]
    if not rows:
        return None
    return header, rows


def _estimate_table_height(
    pdf: Any,
    header: list[str],
    rows: list[list[str]],
    col_widths_pct: tuple[float, ...],
    line_height: float = 5.5,
) -> float:
    """Millimetres a rendered table will take, header + all rows.

    Measured with the table font (10pt) via dry-run multi_cell wraps,
    so wrapped cells count their real lines. Used for keep-together:
    a table that fits on one page but not in the space left moves to
    the next page whole, instead of splitting mid-table across the
    page break (the shipped chat-export PDF split the Q2 expertise
    table and the Q3 themes table). fpdf2 repeats the header row when
    a table genuinely taller than one page must split, so only the
    fits-on-one-page case needs moving.
    """
    full = _full_width(pdf)
    pdf.set_font(FONT_FAMILY, "", 10)
    total = 0.0
    for row in [header] + [list(r) for r in rows]:
        lines = 1
        for i, cell in enumerate(row):
            pct = col_widths_pct[i] if i < len(col_widths_pct) else col_widths_pct[-1]
            width = max(10.0, full * pct / 100.0 - 4.0)
            lines = max(
                lines,
                _measure_lines(
                    pdf,
                    _safe_text(_strip_markdown(str(cell))),
                    width,
                    line_height,
                ),
            )
        total += lines * line_height + 2.0
    return total + 2.0


def _ensure_table_space(
    pdf: Any,
    header: list[str],
    rows: list[list[str]],
    col_widths_pct: tuple[float, ...],
    line_height: float = 5.5,
) -> None:
    """Start a new page when the whole table fits on one page but not
    in the space left. A table taller than a page is left to split —
    fpdf2 repeats its header row on the continuation page."""
    estimated = _estimate_table_height(pdf, header, rows, col_widths_pct, line_height)
    usable = pdf.page_break_trigger - pdf.t_margin
    if estimated <= usable and _remaining_height(pdf) < estimated:
        pdf.add_page()


def _render_table(pdf: Any, header: list[str], rows: list[list[str]]) -> None:
    """Render a parsed Markdown table with fpdf2: accent header row,
    grid lines, wrapped cell text."""
    from fpdf.fonts import FontFace  # type: ignore[import-untyped]

    ncols = len(header)
    col_widths = tuple(100 / ncols for _ in range(ncols))
    # Keep-together: a table that fits on one page starts on a fresh
    # page rather than splitting mid-table across the break.
    _ensure_table_space(pdf, header, rows, col_widths)
    pdf.set_font(FONT_FAMILY, "", 10)
    with pdf.table(
        col_widths=col_widths,
        text_align="LEFT",
        v_align="TOP",
        line_height=5.5,
        headings_style=FontFace(emphasis="B", color=ACCENT, fill_color=(255, 243, 235)),
    ) as table:
        header_row = table.row()
        for cell in header:
            # Plain text: table cells do not parse Markdown, so a kept
            # "**bold**" marker would print literally.
            header_row.cell(_safe_text(strip_markdown_markers(cell)))
        for row in rows:
            table_row = table.row()
            for cell in (row + [""] * ncols)[:ncols]:
                table_row.cell(_safe_text(strip_markdown_markers(cell)))


def _empty_heading_lines(lines: list[str]) -> set[int]:
    """Indices of ``#`` headings whose section has no content.

    A heading is empty when everything under it — up to the next
    heading or the end — is blank (a lone ``---`` rule does not count
    as content). Headings inside fenced code blocks are code, not
    headings. The renderer skips these, so a notes PDF never shows a
    bare heading with nothing under it ("## Sources" as the last
    line, or one heading straight after another).
    """
    headings: list[int] = []
    in_code = False
    for i, raw in enumerate(lines):
        stripped = raw.strip()
        if stripped.startswith("```"):
            in_code = not in_code
            continue
        if not in_code and re.match(r"^#{1,3}\s+\S", stripped):
            headings.append(i)
    empty: set[int] = set()
    for pos, h in enumerate(headings):
        end = headings[pos + 1] if pos + 1 < len(headings) else len(lines)
        has_content = False
        inner_fence = False
        for body in lines[h + 1 : end]:
            stripped = body.strip()
            if stripped.startswith("```"):
                inner_fence = not inner_fence
                continue
            if not stripped or stripped in {"---", "***", "___"}:
                continue
            has_content = True
            break
        if not has_content:
            empty.add(h)
    return empty


def _render_content(pdf: Any, content: str) -> None:
    """Render Markdown-ish content with real hierarchy.

    Understands ``#``/``##``/``###`` headings, ``---`` rules, bullets,
    numbered lists, ``>`` blockquotes, fenced code blocks, the
    ``Question`` / ``Answer`` labels used by chat-transcript exports,
    and the ``Sources:`` citation block (``- Title: URL`` lines become
    numbered citations with clickable URLs).
    """
    lines = content.split("\n")
    empty_headings = _empty_heading_lines(lines)
    in_code = False
    in_sources = False
    source_no = 0
    pending_bold = False  # first paragraph after a "Question" label
    qa_seen = False  # a Q&A pair has started — the next Question gets extra air

    i = 0
    while i < len(lines):
        raw_line = lines[i]
        raw_stripped = raw_line.strip()

        # Markdown table — a run of lines starting with "|". Rendered as
        # a real table (header fill + grid) instead of literal pipes,
        # which is what the shipped notes PDFs showed. A lone "|" line
        # is not a table and falls through to normal rendering.
        if raw_stripped.startswith("|") and not in_code:
            run: list[str] = []
            j = i
            while j < len(lines) and lines[j].strip().startswith("|"):
                run.append(lines[j])
                j += 1
            parsed = _parse_markdown_table(run)
            if parsed is not None:
                in_sources = False
                _render_table(pdf, parsed[0], parsed[1])
                i = j
                continue
        i += 1

        # Fenced code block — detected on the raw line, before any
        # markdown stripping (which would mangle the backticks).
        if raw_stripped.startswith("```"):
            in_code = not in_code
            pdf.ln(2)
            continue
        if in_code:
            pdf.set_font("Courier", "", 9.5)
            pdf.set_text_color(*DIM)
            pdf.set_x(pdf.l_margin + 6)
            pdf.multi_cell(w=pdf.w - pdf.l_margin - pdf.r_margin - 6, h=5.5, text=_safe_text(raw_line.rstrip()))
            pdf.set_text_color(0, 0, 0)
            continue

        # Heading detection also runs on the raw line: _strip_markdown
        # removes "#" markers, so it must not run first.
        m_head = re.match(r"^(#{1,3})\s+(.*)$", raw_stripped)
        if m_head:
            if (i - 1) in empty_headings:
                # A heading with nothing under it: skip it entirely
                # (no orphan page-break, no bare heading line).
                continue
            in_sources = False
            level = len(m_head.group(1))
            size = {1: 16, 2: 13.5, 3: 12}[level]
            heading_text = _strip_markdown(m_head.group(2)).strip()
            if heading_text.lower() == "quiz" and not _at_page_top(pdf):
                # A real section break before the Quiz: the shipped
                # bug was "Quiz" glued onto the last cheat-sheet
                # bullet's line. A quiz section always starts on a
                # fresh page, never mid-page after the last bullet.
                pdf.add_page()
            else:
                # Orphan control: a heading must never be the last
                # line of a page — the heading plus at least two
                # lines of body must fit, or it moves to next page.
                _ensure_space(pdf, 30 if level == 1 else 24)
            pdf.ln(4 if level > 1 else 5)
            pdf.set_font(FONT_FAMILY, "B", size)
            _multi_cell_full(pdf, 7.5, _safe_text(heading_text))
            if level == 1:
                pdf.ln(1)
                _rule(pdf, color=(224, 129, 88))
            pdf.ln(1)
            continue

        line = _strip_markdown(raw_line.rstrip())
        stripped = line.strip()

        if not stripped:
            in_sources = False
            pending_bold = False
            pdf.ln(3)
            continue

        # Horizontal rule.
        if stripped in {"---", "***", "___"}:
            in_sources = False
            pdf.ln(3)
            _rule(pdf)
            continue

        # Headings are handled above, on the raw line.

        # Chat-transcript labels.
        if stripped in {"Question", "Answer"}:
            in_sources = False
            # Keep the label with the text that follows it: the label
            # plus at least the first line of the question/answer must
            # fit, or the whole pair starts on the next page.
            _ensure_space(pdf, 16 if stripped == "Question" else 13)
            if stripped == "Question" and qa_seen:
                # A clear visual gap between one Q&A pair and the next,
                # even when the export joins blocks without a "---" rule
                # (the all-chats export does). The separator is air,
                # not another rule — "---" already does that job where
                # the export uses one.
                pdf.ln(3)
            pdf.ln(4)
            pdf.set_font(FONT_FAMILY, "B", 11)
            pdf.set_text_color(*ACCENT)
            _multi_cell_full(pdf, 6, stripped.upper())
            pdf.set_text_color(0, 0, 0)
            pending_bold = stripped == "Question"
            if stripped == "Question":
                qa_seen = True
            continue

        # Sources block.
        if stripped == "Sources:":
            # A "Sources:" label with no citation line after it is an
            # empty section — skip it instead of printing a bare
            # "Sources" heading with nothing under it.
            has_citation = False
            for ahead in lines[i:]:
                ahead_stripped = ahead.strip()
                if not ahead_stripped:
                    continue
                has_citation = bool(_SOURCE_LINE_RE.match(ahead_stripped))
                break
            if not has_citation:
                continue
            in_sources = True
            source_no = 0
            _ensure_space(pdf, 16)
            pdf.ln(5)
            pdf.set_font(FONT_FAMILY, "B", 10.5)
            _multi_cell_full(pdf, 6, "Sources")
            pdf.ln(1)
            _rule(pdf, color=(230, 230, 230))
            continue
        if in_sources:
            sm = _SOURCE_LINE_RE.match(stripped)
            if sm:
                source_no += 1
                title, url = sm.group(1).strip(), sm.group(2).strip()
                pdf.set_x(pdf.l_margin + 6)
                pdf.set_font(FONT_FAMILY, "B", 10)
                pdf.multi_cell(
                    w=pdf.w - pdf.l_margin - pdf.r_margin - 6,
                    h=5.5,
                    # Plain text: this line is not rendered with
                    # markdown=True, so a kept "**" would print.
                    text=_safe_text(f"[{source_no}] {strip_markdown_markers(title)}"),
                )
                pdf.set_x(pdf.l_margin + 12)
                pdf.set_font(FONT_FAMILY, "", 9)
                pdf.set_text_color(*LINK_BLUE)
                # The URL sits on its own line under the title and is a
                # real clickable link — never inline after the title,
                # where a long URL would crowd it.
                pdf.write(5, _safe_text(url), link=url)
                pdf.set_text_color(0, 0, 0)
                # A clear gap between one citation entry and the next,
                # so [1] / [2] / [3] read as separate entries.
                pdf.ln(7)
                continue
            # A non-citation line ends the sources block.
            in_sources = False

        # Blockquote.
        if stripped.startswith("> "):
            pdf.set_font(FONT_FAMILY, "I", 11)
            pdf.set_text_color(*DIM)
            pdf.set_x(pdf.l_margin + 6)
            pdf.multi_cell(
                w=pdf.w - pdf.l_margin - pdf.r_margin - 6,
                h=6,
                text=_safe_text(stripped[2:]),
                markdown=True,
            )
            pdf.set_text_color(0, 0, 0)
            pdf.ln(1)
            continue

        # Bullets.
        bm = _BULLET_RE.match(stripped)
        if bm:
            pdf.set_font(FONT_FAMILY, "", 11)
            pdf.set_x(pdf.l_margin + 6)
            pdf.multi_cell(
                w=pdf.w - pdf.l_margin - pdf.r_margin - 6,
                h=6,
                text=_safe_text(f"\u2022 {bm.group(1)}"),
                markdown=True,
            )
            pdf.ln(1)
            continue

        # Numbered list items.
        nm = _NUMBERED_RE.match(stripped)
        if nm:
            pdf.set_font(FONT_FAMILY, "", 11)
            pdf.set_x(pdf.l_margin + 6)
            pdf.multi_cell(
                w=pdf.w - pdf.l_margin - pdf.r_margin - 6,
                h=6,
                text=_safe_text(stripped),
                markdown=True,
            )
            pdf.ln(1)
            continue

        # Plain paragraph (bold if it is the question after its label).
        pdf.set_font(FONT_FAMILY, "B" if pending_bold else "", 12.5 if pending_bold else 11)
        _multi_cell_full(pdf, 6.2, _safe_text(stripped), markdown=True)
        pdf.ln(2)


# ---------------------------------------------------------------------------
# Generators
# ---------------------------------------------------------------------------


def generate_notes_pdf(
    title: str,
    content: str,
    subject: str = "",
    metadata: dict[str, str] | None = None,
) -> bytes:
    """Generate a structured notes PDF from Markdown content."""
    pdf = _new_pdf()
    _brand_header(pdf)
    meta_parts: list[str] = []
    if subject:
        meta_parts.append(f"Subject: {subject.title()}")
    if metadata:
        for key, val in metadata.items():
            if val:
                meta_parts.append(f"{key.title()}: {val}")
    _title_block(pdf, title, " | ".join(meta_parts))
    # Raw-JSON guard (round 4, defect A): model output that is (or
    # contains) bare JSON is rendered as formatted Markdown / code,
    # never printed literally — the shipped notes PDF printed
    # {"cheatsheetpoints":[...] as document text.
    content = _render_json_blocks_as_markdown(content)
    _render_content(pdf, content)
    return _pdf_bytes(pdf)


def build_cheat_sheet_prompt(topic: str, subject: str = "", from_document: bool = False) -> str:
    """The canonical cheat-sheet prompt every caller should use.

    It asks for the BEST version of a cheat sheet, not the shortest:
    every point explained in plain language, key terms defined on
    first use, a worked example, and "how to use" / "common
    mistakes" blocks. Points come back as structured objects so the
    renderer can print title + explanation + example instead of a
    bare bullet list. (The old prompts asked for "8-12 short points,
    one per line" — that is exactly what produced the shipped
    10-bare-bullet PDF.)
    """
    subject_hint = f" (subject: {subject})" if subject else ""
    doc_rule = (
        "Use ONLY the attached document as the source. Do not add facts from elsewhere.\n"
        if from_document
        else ""
    )
    return (
        f"Create the BEST cheat sheet for: {topic}{subject_hint}\n\n"
        f"{doc_rule}"
        "This must be the best version of a cheat sheet on this topic, not the shortest. "
        "A bare bullet list with no explanations is NOT acceptable.\n\n"
        "STAY ON TOPIC: every point, every example, and every common mistake must be about "
        f"'{topic}' itself — do not drift to other things that share a word with the topic. "
        "If the topic is a 'how to' skill (for example, 'how to create a cheat-sheet quickly'), "
        "every point must teach THAT skill, not general advice about creating other things quickly.\n\n"
        "Requirements:\n"
        "1. Cover the topic in clear sections with headings (e.g. key concepts, formulas or rules, worked example).\n"
        "2. EVERY key point gets a 1-3 sentence explanation in plain language — say what it is AND why it matters. "
        "Never write a bare one-line point with no explanation.\n"
        "3. Define every key term on first use.\n"
        "4. Include at least one worked example or concrete illustration where one fits.\n"
        "5. End with a short 'How to use this sheet' block and a 'Common mistakes' block (2-4 mistakes).\n"
        "6. If a quiz is requested with this sheet, every quiz item needs an "
        '"explanation" field: one line saying WHY the answer is correct. '
        "A bare answer with no explanation is not acceptable.\n\n"
        "Output ONLY valid JSON, no markdown fences, no other text:\n"
        '{"cheat_sheet_points": [{"title": "Short point title", '
        '"explanation": "1-3 plain-language sentences: what it is and why it matters.", '
        '"example": "A concrete example, or empty string if none fits."}], '
        '"how_to_use": "2-3 sentences on how to revise with this sheet.", '
        '"common_mistakes": ["Mistake 1: what goes wrong and how to avoid it.", "..."]}\n'
        "with 8-12 cheat_sheet_points. If JSON is impossible, output one block per point as "
        '"Title: explanation in 1-3 sentences. Example: ..." instead — never bare one-line points.'
    )


# A point counts as "explained" when it carries real explanatory
# text. Threshold calibrated on the two known shapes: the shipped
# failure was 10 fragments of 7-11 words each ("Start with a clear,
# focused topic statement"), while genuine explained points run
# 15+ words ("Safety considerations: proper grounding, explosion
# proof enclosures for refrigerants, and compliance with NFPA
# 90A/90B codes." is 15). A second sentence also qualifies, since
# an explanation is usually more than one sentence.
_MIN_EXPLAINED_WORDS = 15
_MIN_EXPLANATION_WORDS = 8  # for a structured dict's explanation field


def _point_word_count(text: str) -> int:
    return len(str(text or "").split())


def _point_sentence_count(text: str) -> int:
    return len([s for s in re.split(r"[.!?]+", str(text or "")) if s.strip()])


def point_has_explanation(point: str | dict[str, Any]) -> bool:
    """True when one cheat-sheet point actually explains something.

    A structured dict point qualifies through its ``explanation`` /
    ``definition`` field (>= 8 words); a plain-string point qualifies
    when it runs to >= 15 words or >= 2 sentences. A bare fragment
    like "Start with a clear, focused topic statement" fails both.
    """
    if isinstance(point, dict):
        explanation = str(
            point.get("explanation") or point.get("definition") or ""
        ).strip()
        if explanation:
            return (
                _point_word_count(explanation) >= _MIN_EXPLANATION_WORDS
                or _point_sentence_count(explanation) >= 2
            )
        text = str(
            point.get("title") or point.get("point") or point.get("term") or ""
        ).strip()
    else:
        text = _strip_markdown(str(point)).strip()
    return (
        _point_word_count(text) >= _MIN_EXPLAINED_WORDS
        or _point_sentence_count(text) >= 2
    )


def assess_cheat_sheet_points(points: list[str | dict[str, Any]]) -> dict[str, Any]:
    """Score a cheat-sheet point list for the bare-bullet failure.

    Returns {"total", "explained", "bare": [indexes of bare points],
    "bare_bullet_list": bool}. A list is a bare bullet list when
    fewer than half its points explain anything.
    """
    flags = [point_has_explanation(p) for p in (points or [])]
    explained = sum(flags)
    total = len(flags)
    return {
        "total": total,
        "explained": explained,
        "bare": [i for i, f in enumerate(flags) if not f],
        "bare_bullet_list": bool(total) and explained * 2 < total,
    }


def is_bare_bullet_list(points: list[str | dict[str, Any]]) -> bool:
    """True when a cheat-sheet point list is (mostly) bare bullets
    with no explanations — the shipped failure shape."""
    return bool(assess_cheat_sheet_points(points)["bare_bullet_list"])


def normalize_cheat_sheet_points(
    points: list[Any] | None, limit: int = 15
) -> list[str | dict[str, Any]]:
    """Normalize parsed cheat-sheet points for the PDF renderer.

    Structured dict points keep their shape (title / explanation /
    example) with generous per-field caps — the old ``[:300]`` cap in
    the callers cut 1-3 sentence explanations in half. Plain-string
    points are kept whole up to 1200 chars. Empty entries are dropped.
    """
    out: list[str | dict[str, Any]] = []
    for p in points or []:
        if isinstance(p, dict):
            title = str(p.get("title") or p.get("point") or p.get("term") or "").strip()
            explanation = str(p.get("explanation") or p.get("definition") or "").strip()
            example = str(p.get("example") or "").strip()
            if not title and not explanation:
                continue
            out.append(
                {
                    "title": title[:120],
                    "explanation": explanation[:1200],
                    "example": example[:600],
                }
            )
        else:
            text = str(p).strip()
            if text:
                out.append(text[:1200])
    return out[:limit]


# ── Raw-JSON guard (round 4, defect A) ──────────────────────────
#
# The shipped notes-how-to-create-quickly.pdf printed the model's raw
# JSON literally — {"cheatsheetpoints":[{"title":... — on both pages.
# How: the chat "make a PDF" path asks for JSON, parses it with a
# strict extractor, and when that fails (different key spelling,
# trailing comma, prose around the JSON) falls back to a notes PDF
# built from the raw model text — JSON included. A PDF renderer must
# never dump structured data as text: the helpers below parse
# cheat-sheet JSON leniently (key spellings, trailing commas) and
# render it as formatted Markdown, and generate_notes_pdf() runs
# every bare JSON object through them first.


def _normalize_json_key(key: str) -> str:
    """Key spelling without case/punctuation: "cheat_sheet_points",
    "cheatsheetpoints" and "cheatSheetPoints" are the same key."""
    return re.sub(r"[^a-z0-9]", "", str(key).lower())


def _pick_json_field(mapping: dict[str, Any], *aliases: str) -> Any:
    """Value for the first alias present, key-spelling-insensitive."""
    if not isinstance(mapping, dict):
        return None
    by_norm = {_normalize_json_key(k): v for k, v in mapping.items()}
    for alias in aliases:
        if _normalize_json_key(alias) in by_norm:
            return by_norm[_normalize_json_key(alias)]
    return None


def _normalize_cheat_sheet_dict(parsed: dict[str, Any]) -> dict[str, Any] | None:
    """Canonical cheat-sheet dict from a parsed JSON object, or None
    when it holds no cheat-sheet data at all."""
    if not isinstance(parsed, dict):
        return None
    points = _pick_json_field(parsed, "cheat_sheet_points", "points", "key_points")
    how_to_use = _pick_json_field(parsed, "how_to_use", "how_to_use_this_sheet")
    common_mistakes = _pick_json_field(parsed, "common_mistakes", "mistakes")
    quiz = _pick_json_field(parsed, "quiz", "quiz_questions", "questions")
    if points is None and how_to_use is None and common_mistakes is None and quiz is None:
        return None
    return {
        "cheat_sheet_points": points,
        "how_to_use": how_to_use,
        "common_mistakes": common_mistakes,
        "quiz": quiz,
    }


def parse_cheat_sheet_json(text: str) -> dict[str, Any] | None:
    """Leniently parse cheat-sheet JSON out of model output.

    The strict extractor (first "{" to last "}", json.loads) fails
    when the model uses a different key spelling, leaves a trailing
    comma, or wraps the JSON in prose/fences. This strips fences,
    decodes from the first "{", retries after removing trailing
    commas, and normalises key spellings. Returns the canonical dict
    or None when there is no cheat-sheet JSON at all. It never
    invents content — only what the model wrote.
    """
    if not text or "{" not in text:
        return None
    body = text.strip()
    fence = re.search(r"```(?:json)?\s*(.*?)```", body, re.DOTALL)
    if fence:
        body = fence.group(1).strip()
    start = body.find("{")
    if start == -1:
        return None
    decoder = json.JSONDecoder()
    try:
        parsed, _ = decoder.raw_decode(body, start)
    except json.JSONDecodeError:
        repaired = re.sub(r",\s*([}\]])", r"\1", body[start:])
        try:
            parsed, _ = decoder.raw_decode(repaired)
        except json.JSONDecodeError:
            return None
    return _normalize_cheat_sheet_dict(parsed)


def cheat_sheet_data_to_markdown(data: dict[str, Any]) -> str:
    """Render parsed cheat-sheet data as formatted Markdown.

    Points become numbered bold titles with explanation + example
    lines, then How-to-use and Common-mistakes sections — the same
    content the cheat-sheet PDF renders, in the shape the notes
    renderer understands. Used when structured data has to go
    through the notes path instead of the cheat-sheet renderer.
    """
    lines: list[str] = []
    for i, point in enumerate(
        normalize_cheat_sheet_points(data.get("cheat_sheet_points")), 1
    ):
        title, explanation, example = _normalize_cheat_point(point)
        if title and explanation:
            lines.append(f"{i}. **{title}:** {explanation}")
        elif title:
            lines.append(f"{i}. **{title}**")
        elif explanation:
            lines.append(f"{i}. {explanation}")
        if example:
            lines.append(f"   Example: {example}")
    how_to_use = str(data.get("how_to_use") or "").strip()
    if how_to_use:
        lines.append("")
        lines.append("## How to use this sheet")
        lines.append("")
        lines.append(how_to_use)
    mistakes = [
        str(m).strip() for m in (data.get("common_mistakes") or []) if str(m).strip()
    ]
    if mistakes:
        lines.append("")
        lines.append("## Common mistakes")
        lines.append("")
        lines.extend(f"- {m}" for m in mistakes)
    return "\n".join(lines).strip()


def _find_json_end(text: str, start: int) -> int | None:
    """Index just past the JSON value starting at ``start`` ("{" or
    "["), by brace/bracket matching with string awareness. None when
    the value never closes. Used to skip past a JSON object the
    strict decoder rejected (e.g. a trailing comma) after a repair
    parse succeeded — the repaired text's indices do not map back to
    the original, so the end is found by matching instead."""
    stack = ["}" if text[start] == "{" else "]"]
    in_str = False
    esc = False
    i = start + 1
    while i < len(text):
        ch = text[i]
        if in_str:
            if esc:
                esc = False
            elif ch == "\\":
                esc = True
            elif ch == '"':
                in_str = False
        else:
            if ch == '"':
                in_str = True
            elif ch in "{[":
                stack.append("}" if ch == "{" else "]")
            elif ch in "}]":
                if not stack or ch != stack[-1]:
                    return None
                stack.pop()
                if not stack:
                    return i + 1
        i += 1
    return None


def _render_json_blocks_as_markdown(content: str) -> str:
    """Replace bare (unfenced) JSON objects in prose with formatted
    Markdown, so a notes PDF never prints raw JSON.

    - a cheat-sheet-shaped object becomes formatted points;
    - any other JSON object/array becomes a ```json code block
      (readable, and the renderer prints fences as code, not prose).
    Fenced blocks are left alone — they already render as code.
    Text that is not valid JSON is left untouched.
    """
    if "{" not in content and "[" not in content:
        return content
    decoder = json.JSONDecoder()
    out: list[str] = []
    i = 0
    n = len(content)

    def _splice(rendered: str, end: int) -> None:
        """Append a replacement block on its own lines: a fence or a
        points list spliced mid-sentence ("Config: {...}") would
        otherwise run on after the prose — the renderer's fence
        detection only fires at a line start."""
        if out and out[-1] != "\n":
            out.append("\n")
        out.append(rendered)
        if end < n and content[end] != "\n":
            out.append("\n")

    while i < n:
        if content.startswith("```", i):
            end = content.find("```", i + 3)
            if end == -1:
                out.append(content[i:])
                break
            out.append(content[i : end + 3])
            i = end + 3
            continue
        ch = content[i]
        if ch in "{[":
            obj: Any = None
            end: int | None = None
            try:
                obj, end = decoder.raw_decode(content, i)
            except json.JSONDecodeError:
                # Retry after removing trailing commas — the common
                # model slip ("...},]") — and find the object's end
                # by brace matching, since the repaired text's indices
                # do not map back to the original.
                repaired = re.sub(r",\s*([}\]])", r"\1", content[i:])
                try:
                    obj, _ = decoder.raw_decode(repaired)
                    end = _find_json_end(content, i)
                except json.JSONDecodeError:
                    obj = None
            if obj is None or end is None:
                out.append(ch)
                i += 1
                continue
            if isinstance(obj, dict):
                norm = _normalize_cheat_sheet_dict(obj)
                if norm is not None and norm.get("cheat_sheet_points") is not None:
                    rendered = cheat_sheet_data_to_markdown(norm)
                    if rendered:
                        _splice(rendered, end)
                    else:
                        out.append(content[i:end])
                else:
                    _splice(
                        "```json\n"
                        + json.dumps(obj, indent=2, ensure_ascii=False)
                        + "\n```",
                        end,
                    )
                i = end
                continue
            if isinstance(obj, list):
                _splice(
                    "```json\n"
                    + json.dumps(obj, indent=2, ensure_ascii=False)
                    + "\n```",
                    end,
                )
                i = end
                continue
            out.append(ch)
            i += 1
            continue
        out.append(ch)
        i += 1
    return "".join(out)


def _split_title_explanation(text: str) -> tuple[str, str]:
    """Split a "Title: explanation..." string, or return (text, "").

    Only splits when the head looks like a title (<= 60 chars) and
    the tail is real explanatory text. The tail threshold is low
    (>= 4 words): an explicit ": " / " – " separator IS the model
    marking a title/explanation boundary — the shipped "Optimism
    Cultivation – Reframing challenges positively enhances long-term
    satisfaction." has only a 6-word tail, and the old >= 8-word bar
    left the whole thing as one bold title line with no explanation
    body. A plain sentence with a colon in it stays whole when the
    head is too long to be a title.
    """
    m = re.match(r"^(?P<title>[^:–—\n]{2,60}?)\s*[:–—]\s*(?P<rest>.+)$", text, re.DOTALL)
    if m and _point_word_count(m.group("rest")) >= 4:
        return m.group("title").strip(), m.group("rest").strip()
    return text, ""


def _normalize_cheat_point(point: str | dict[str, Any]) -> tuple[str, str, str]:
    """Normalise a point to (title, explanation, example).

    Structured dicts carry the fields directly; plain strings are
    split on "Title: explanation" when shaped that way, otherwise
    the whole string is the title with no explanation (rendered
    as-is — the renderer never invents an explanation).
    """
    if isinstance(point, dict):
        title = str(
            point.get("title") or point.get("point") or point.get("term") or ""
        ).strip()
        explanation = str(
            point.get("explanation") or point.get("definition") or ""
        ).strip()
        example = str(point.get("example") or "").strip()
        if title and not explanation:
            title, explanation = _split_title_explanation(strip_markdown_markers(title))
        return (
            strip_markdown_markers(title),
            strip_markdown_markers(explanation),
            strip_markdown_markers(example),
        )
    text = strip_markdown_markers(str(point)).strip()
    title, explanation = _split_title_explanation(text)
    return title, explanation, ""


def _render_cheat_point(pdf: Any, index: int, title: str, explanation: str, example: str) -> None:
    """Render one cheat-sheet point as a keep-together block: bold
    numbered title, explanation body, italic example line. The whole
    block is measured first and moves to the next page when it does
    not fit — a point is never split across a page break."""
    num_w = 12
    body_w = _full_width(pdf) - num_w
    title_text = f"{index}. {title}" if title else ""
    # Text here is already plain (see _normalize_cheat_point): no
    # markdown parsing, so no marker can leak into the PDF.
    pdf.set_font(FONT_FAMILY, "B", 10.5)
    t_lines = (
        _measure_lines(pdf, _safe_text(title_text), _full_width(pdf), 5.5, markdown=False)
        if title_text
        else 0
    )
    e_lines = 0
    if explanation:
        pdf.set_font(FONT_FAMILY, "", 10.5)
        e_lines = _measure_lines(pdf, _safe_text(explanation), body_w, 5.5, markdown=False)
    x_lines = 0
    if example:
        pdf.set_font(FONT_FAMILY, "I", 10)
        x_lines = _measure_lines(
            pdf, _safe_text(f"Example: {example}"), body_w, 5.5, markdown=False
        )
    needed = (t_lines + e_lines + x_lines) * 5.5 + 2
    if pdf.get_y() + needed > pdf.page_break_trigger:
        pdf.add_page()

    if title_text:
        pdf.set_font(FONT_FAMILY, "B", 10.5)
        _multi_cell_full(pdf, 5.5, _safe_text(title_text), markdown=False)
    if explanation:
        pdf.set_font(FONT_FAMILY, "", 10.5)
        pdf.set_x(pdf.l_margin + num_w)
        pdf.multi_cell(w=body_w, h=5.5, text=_safe_text(explanation), markdown=False)
    if example:
        pdf.set_font(FONT_FAMILY, "I", 10)
        pdf.set_text_color(*DIM)
        pdf.set_x(pdf.l_margin + num_w)
        pdf.multi_cell(
            w=body_w, h=5.5, text=_safe_text(f"Example: {example}"), markdown=False
        )
        pdf.set_text_color(0, 0, 0)
    pdf.ln(2)


def generate_cheat_sheet_pdf(
    title: str,
    points: list[str | dict[str, Any]],
    subject: str = "",
    how_to_use: str = "",
    common_mistakes: list[str] | None = None,
) -> bytes:
    """Generate a compact cheat sheet PDF with key points.

    Points pass through the content sanity pass first (see
    ``content_sanity``) — structured dict points are sanitized
    field by field. Each point renders as a keep-together block:
    bold numbered title, explanation body, italic example line.
    The title is cleaned with ``clean_document_title`` first, so a
    raw user goal can never become the document title. There is
    deliberately NO "Key terms" summary table: it was capped at 8
    rows (4 of 12 terms missing in the shipped sheet) and repeated
    each point's explanation verbatim — a partial duplicate that
    added nothing the numbered list does not already say, and no
    table column can add value without inventing facts.
    ``how_to_use`` and ``common_mistakes`` render as their own
    sections after the points. A bare bullet list is not fixed here
    — the renderer cannot invent explanations — so callers must
    build points with ``build_cheat_sheet_prompt`` and check them
    with ``assess_cheat_sheet_points`` first.
    """
    points = _sanitize_cheat_points(points)
    pdf = _new_pdf()
    _brand_header(pdf)
    title = clean_document_title(title)
    heading = title if title.lower().startswith("cheat sheet") else f"Cheat Sheet: {title}"
    _title_block(pdf, heading, f"Subject: {subject.title()}" if subject else "")

    # Renderable points first: a sheet whose points are all empty
    # used to print a bare "Key points" heading with nothing under
    # it — an empty section. The heading only renders when at least
    # one point survives (numbering keeps the original indices).
    renderable = []
    for i, point in enumerate(points, 1):
        point_title, explanation, example = _normalize_cheat_point(point)
        if not point_title and not explanation:
            continue
        renderable.append((i, point_title, explanation, example))
    if renderable:
        _section_heading(pdf, "Key points")
        for i, point_title, explanation, example in renderable:
            _render_cheat_point(pdf, i, point_title, explanation, example)

    if how_to_use and how_to_use.strip():
        _section_heading(pdf, "How to use this sheet")
        pdf.set_font(FONT_FAMILY, "", 10.5)
        _multi_cell_full(pdf, 5.5, _safe_text(strip_markdown_markers(how_to_use.strip())), markdown=False)
        pdf.ln(2)

    if common_mistakes:
        mistakes = [strip_markdown_markers(str(m)).strip() for m in common_mistakes if str(m).strip()]
        if mistakes:
            _section_heading(pdf, "Common mistakes")
            for mistake in mistakes:
                pdf.set_font(FONT_FAMILY, "", 10.5)
                pdf.set_x(pdf.l_margin + 6)
                pdf.multi_cell(
                    w=pdf.w - pdf.l_margin - pdf.r_margin - 6,
                    h=5.5,
                    text=_safe_text(f"\u2022 {mistake}"),
                    markdown=False,
                )
                pdf.ln(1)

    return _pdf_bytes(pdf)


def _sanitize_cheat_points(
    points: list[str | dict[str, Any]],
) -> list[str | dict[str, Any]]:
    """Run the content sanity pass over cheat-sheet points.

    Plain strings go through as before; structured dict points are
    sanitized field by field so a dict is never stringified into
    "{'title': ...}" by the text-only sanitizer.
    """
    cleaned: list[str | dict[str, Any]] = []
    for point in points or []:
        if isinstance(point, dict):
            new_point = dict(point)
            for field in ("title", "point", "term", "explanation", "definition", "example"):
                value = new_point.get(field)
                if isinstance(value, str) and value.strip():
                    fixed, _notes = sanitize_text(value)
                    new_point[field] = fixed
            cleaned.append(new_point)
        else:
            fixed, _notes = sanitize_text(str(point))
            cleaned.append(fixed)
    return cleaned


def generate_pyq_pdf(
    title: str,
    questions: list[dict[str, Any]],
    subject: str = "",
    year: str = "",
) -> bytes:
    """Generate a previous year questions compilation PDF.

    Each question dict: {"question": str, "marks": int|str, "year": str,
    "answer": str (optional), "explanation": str (optional — one line
    saying WHY the answer is correct, rendered as a "Why:" line)}.
    "why" is accepted as an alias for "explanation".

    Questions and answers pass through the content sanity pass first
    (see ``content_sanity``). Each question is kept together with its
    answer and its Why line: the block's height is measured before
    writing, and the whole block moves to the next page when it does
    not fit in the remaining space — a question is never the last
    line of a page with its answer on the next. The title is cleaned
    with ``clean_document_title`` first, so a raw user goal can never
    become the document title.
    """
    questions, _corrections = sanitize_quiz(questions)
    pdf = _new_pdf()
    _brand_header(pdf)
    meta: list[str] = []
    if subject:
        meta.append(f"Subject: {subject.title()}")
    if year:
        meta.append(f"Year: {year}")
    title = clean_document_title(title)
    if not title.lower().endswith("quiz"):
        title = f"{title} — Quiz"
    _title_block(pdf, title, " | ".join(meta))

    for i, q in enumerate(questions, 1):
        question_text = strip_markdown_markers(q.get("question", ""))
        marks = q.get("marks", "")
        q_year = q.get("year", "")
        answer = strip_markdown_markers(q.get("answer", ""))
        explanation = strip_markdown_markers(
            q.get("explanation") or q.get("why") or ""
        )

        if not question_text:
            continue

        marks_str = f" [{marks} marks]" if marks else ""
        year_str = f" ({q_year})" if q_year else ""
        q_render = _safe_text(f"Q{i}.{marks_str}{year_str} {question_text}")
        a_render = _safe_text(f"Ans: {answer}") if answer else ""
        w_render = _safe_text(f"Why: {explanation}") if explanation else ""

        # Keep-together: measure the whole Q&A (+Why) block first. If
        # it does not fit in the space left on this page, start the
        # block on the next page instead of splitting question and
        # answer (or answer and Why) across the break.
        pdf.set_font(FONT_FAMILY, "B", 11)
        q_lines = _measure_lines(pdf, q_render, _full_width(pdf), 6.2, markdown=False)
        needed = q_lines * 6.2
        if a_render:
            pdf.set_font(FONT_FAMILY, "", 10)
            a_lines = _measure_lines(pdf, a_render, _full_width(pdf), 5.5, markdown=False)
            needed += 1 + a_lines * 5.5
        if w_render:
            pdf.set_font(FONT_FAMILY, "I", 10)
            w_lines = _measure_lines(pdf, w_render, _full_width(pdf), 5.5, markdown=False)
            needed += 1 + w_lines * 5.5
        needed += 6  # gap after the pair
        if pdf.get_y() + needed > pdf.page_break_trigger:
            pdf.add_page()

        pdf.set_font(FONT_FAMILY, "B", 11)
        _multi_cell_full(
            pdf, 6.2, q_render,
            markdown=False,
        )

        if answer:
            pdf.ln(1)
            pdf.set_font(FONT_FAMILY, "", 10)
            pdf.set_text_color(*DIM)
            _multi_cell_full(pdf, 5.5, a_render, markdown=False)
            pdf.set_text_color(0, 0, 0)

        if explanation:
            pdf.ln(1)
            pdf.set_font(FONT_FAMILY, "I", 10)
            pdf.set_text_color(*DIM)
            _multi_cell_full(pdf, 5.5, w_render, markdown=False)
            pdf.set_text_color(0, 0, 0)

        # A clear gap between one question and the next, so a long
        # compilation reads as separate questions, not one wall.
        pdf.ln(6)

    return _pdf_bytes(pdf)
