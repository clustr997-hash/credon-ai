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

Layout guarantees (added after a shipped cheat-sheet + quiz PDF put
the "Quiz" heading on the same line as the last bullet and split a
question from its answer across a page break):
  * a "Quiz" section heading always starts a fresh page in rendered
    notes content (a real section break, never glued to the last
    bullet), and no section heading is ever the last line of a page
  * a quiz question is never separated from its answer: the whole
    Q&A block is measured first and moved to the next page when it
    does not fit in the remaining space
  * the cheat sheet gets a "Key terms at a glance" summary table
    built only from points already shaped "Term: definition" — no
    facts are invented for the table
"""

from __future__ import annotations

import base64
import hashlib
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
    return re.sub(r"\x00(\d+)\x00", lambda m: urls[int(m.group(1))], text)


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
    _multi_cell_full(pdf, 7.5, _safe_text(text))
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
    _cell_line(pdf, 0, 12, _safe_text(title), align="C")
    if meta:
        pdf.ln(2)
        pdf.set_font(FONT_FAMILY, "I", 10)
        pdf.set_text_color(*DIM)
        _cell_line(pdf, 0, 7, _safe_text(meta), align="C")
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


def _render_table(pdf: Any, header: list[str], rows: list[list[str]]) -> None:
    """Render a parsed Markdown table with fpdf2: accent header row,
    grid lines, wrapped cell text."""
    from fpdf.fonts import FontFace  # type: ignore[import-untyped]

    ncols = len(header)
    _ensure_space(pdf, 20)
    pdf.set_font(FONT_FAMILY, "", 10)
    with pdf.table(
        col_widths=tuple(100 / ncols for _ in range(ncols)),
        text_align="LEFT",
        v_align="TOP",
        line_height=5.5,
        headings_style=FontFace(emphasis="B", color=ACCENT, fill_color=(255, 243, 235)),
    ) as table:
        header_row = table.row()
        for cell in header:
            header_row.cell(_safe_text(_strip_markdown(cell)))
        for row in rows:
            table_row = table.row()
            for cell in (row + [""] * ncols)[:ncols]:
                table_row.cell(_safe_text(_strip_markdown(cell)))


def _render_content(pdf: Any, content: str) -> None:
    """Render Markdown-ish content with real hierarchy.

    Understands ``#``/``##``/``###`` headings, ``---`` rules, bullets,
    numbered lists, ``>`` blockquotes, fenced code blocks, the
    ``Question`` / ``Answer`` labels used by chat-transcript exports,
    and the ``Sources:`` citation block (``- Title: URL`` lines become
    numbered citations with clickable URLs).
    """
    lines = content.split("\n")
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
                    text=_safe_text(f"[{source_no}] {title}"),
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
    _render_content(pdf, content)
    return _pdf_bytes(pdf)


_TERM_POINT_RE = re.compile(r"^(?P<term>[^:–—]{2,45}?)\s*[:–—]\s*(?P<def>.+)$")
_MAX_TABLE_ROWS = 8
_MAX_TABLE_DEF_CHARS = 180


def _split_term_point(point: str) -> tuple[str, str] | None:
    """Split a "Term: definition" point for the key-terms table.

    Only points already shaped that way qualify — the table never
    invents a term or a definition. Returns None for plain sentences
    ("HVAC stands for ...") and for terms that are really a list or a
    sentence fragment.
    """
    m = _TERM_POINT_RE.match(point)
    if not m:
        return None
    term, definition = m.group("term").strip(), m.group("def").strip()
    if term.endswith((".", "?", "!")) or "," in term:
        return None
    if len(definition) < 10:
        return None
    return term, definition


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
        "Requirements:\n"
        "1. Cover the topic in clear sections with headings (e.g. key concepts, formulas or rules, worked example).\n"
        "2. EVERY key point gets a 1-3 sentence explanation in plain language — say what it is AND why it matters. "
        "Never write a bare one-line point with no explanation.\n"
        "3. Define every key term on first use.\n"
        "4. Include at least one worked example or concrete illustration where one fits.\n"
        "5. End with a short 'How to use this sheet' block and a 'Common mistakes' block (2-4 mistakes).\n\n"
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


def _split_title_explanation(text: str) -> tuple[str, str]:
    """Split a "Title: explanation..." string, or return (text, "").

    Only splits when the head looks like a title (<= 60 chars) and
    the tail is real explanatory text (>= 8 words) — a plain sentence
    with a colon in it stays whole.
    """
    m = re.match(r"^(?P<title>[^:–—\n]{2,60}?)\s*[:–—]\s*(?P<rest>.+)$", text, re.DOTALL)
    if m and _point_word_count(m.group("rest")) >= _MIN_EXPLANATION_WORDS:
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
            title, explanation = _split_title_explanation(_strip_markdown(title))
        return (
            _strip_markdown(title),
            _strip_markdown(explanation),
            _strip_markdown(example),
        )
    text = _strip_markdown(str(point)).strip()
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
    pdf.set_font(FONT_FAMILY, "B", 10.5)
    t_lines = (
        _measure_lines(pdf, _safe_text(title_text), _full_width(pdf), 5.5, markdown=True)
        if title_text
        else 0
    )
    e_lines = 0
    if explanation:
        pdf.set_font(FONT_FAMILY, "", 10.5)
        e_lines = _measure_lines(pdf, _safe_text(explanation), body_w, 5.5, markdown=True)
    x_lines = 0
    if example:
        pdf.set_font(FONT_FAMILY, "I", 10)
        x_lines = _measure_lines(
            pdf, _safe_text(f"Example: {example}"), body_w, 5.5, markdown=True
        )
    needed = (t_lines + e_lines + x_lines) * 5.5 + 2
    if pdf.get_y() + needed > pdf.page_break_trigger:
        pdf.add_page()

    if title_text:
        pdf.set_font(FONT_FAMILY, "B", 10.5)
        _multi_cell_full(pdf, 5.5, _safe_text(title_text), markdown=True)
    if explanation:
        pdf.set_font(FONT_FAMILY, "", 10.5)
        pdf.set_x(pdf.l_margin + num_w)
        pdf.multi_cell(w=body_w, h=5.5, text=_safe_text(explanation), markdown=True)
    if example:
        pdf.set_font(FONT_FAMILY, "I", 10)
        pdf.set_text_color(*DIM)
        pdf.set_x(pdf.l_margin + num_w)
        pdf.multi_cell(
            w=body_w, h=5.5, text=_safe_text(f"Example: {example}"), markdown=True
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
    The sheet has a "Key points" numbered list and, when at least
    two points are shaped "Term: definition", a "Key terms at a
    glance" summary table built from those points — the table recaps
    what the list already says, it adds no facts. ``how_to_use``
    and ``common_mistakes`` render as their own sections after the
    table. A bare bullet list is not fixed here — the renderer
    cannot invent explanations — so callers must build points with
    ``build_cheat_sheet_prompt`` and check them with
    ``assess_cheat_sheet_points`` first.
    """
    points = _sanitize_cheat_points(points)
    pdf = _new_pdf()
    _brand_header(pdf)
    _title_block(pdf, f"Cheat Sheet: {title}", f"Subject: {subject.title()}" if subject else "")

    _section_heading(pdf, "Key points")
    for i, point in enumerate(points, 1):
        point_title, explanation, example = _normalize_cheat_point(point)
        if not point_title and not explanation:
            continue
        _render_cheat_point(pdf, i, point_title, explanation, example)

    term_rows = [
        row
        for row in (_split_term_point(_cheat_point_table_text(p)) for p in points)
        if row is not None
    ][:_MAX_TABLE_ROWS]
    if len(term_rows) >= 2:
        _section_heading(pdf, "Key terms at a glance")
        # Heading plus the table's header row and first data row must
        # fit, or the whole table starts on the next page.
        _ensure_space(pdf, 20)
        from fpdf.fonts import FontFace  # type: ignore[import-untyped]

        pdf.set_font(FONT_FAMILY, "", 10)
        with pdf.table(
            col_widths=(28, 72),
            text_align="LEFT",
            v_align="TOP",
            line_height=5.5,
            headings_style=FontFace(
                emphasis="B", color=ACCENT, fill_color=(255, 243, 235)
            ),
        ) as table:
            header = table.row()
            header.cell("Term")
            header.cell("What it means")
            for term, definition in term_rows:
                if len(definition) > _MAX_TABLE_DEF_CHARS:
                    definition = definition[: _MAX_TABLE_DEF_CHARS - 1].rstrip() + "…"
                row = table.row()
                row.cell(_safe_text(term))
                row.cell(_safe_text(definition))

    if how_to_use and how_to_use.strip():
        _section_heading(pdf, "How to use this sheet")
        pdf.set_font(FONT_FAMILY, "", 10.5)
        _multi_cell_full(pdf, 5.5, _safe_text(_strip_markdown(how_to_use.strip())), markdown=True)
        pdf.ln(2)

    if common_mistakes:
        mistakes = [m for m in (_strip_markdown(str(m)).strip() for m in common_mistakes) if m]
        if mistakes:
            _section_heading(pdf, "Common mistakes")
            for mistake in mistakes:
                pdf.set_font(FONT_FAMILY, "", 10.5)
                pdf.set_x(pdf.l_margin + 6)
                pdf.multi_cell(
                    w=pdf.w - pdf.l_margin - pdf.r_margin - 6,
                    h=5.5,
                    text=_safe_text(f"\u2022 {mistake}"),
                    markdown=True,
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


def _cheat_point_table_text(point: str | dict[str, Any]) -> str:
    """The "Term: definition" string a point contributes to the
    key-terms table: the raw string for plain points, "title:
    explanation" for structured ones."""
    if isinstance(point, dict):
        title = str(
            point.get("title") or point.get("point") or point.get("term") or ""
        ).strip()
        explanation = str(
            point.get("explanation") or point.get("definition") or ""
        ).strip()
        return f"{title}: {explanation}" if title and explanation else title
    return _strip_markdown(str(point)).strip()


def generate_pyq_pdf(
    title: str,
    questions: list[dict[str, Any]],
    subject: str = "",
    year: str = "",
) -> bytes:
    """Generate a previous year questions compilation PDF.

    Each question dict: {"question": str, "marks": int|str, "year": str, "answer": str (optional)}

    Questions and answers pass through the content sanity pass first
    (see ``content_sanity``). Each question is kept together with its
    answer: the block's height is measured before writing, and the
    whole pair moves to the next page when it does not fit in the
    remaining space — a question is never the last line of a page
    with its answer on the next.
    """
    questions, _corrections = sanitize_quiz(questions)
    pdf = _new_pdf()
    _brand_header(pdf)
    meta: list[str] = []
    if subject:
        meta.append(f"Subject: {subject.title()}")
    if year:
        meta.append(f"Year: {year}")
    _title_block(pdf, title, " | ".join(meta))

    for i, q in enumerate(questions, 1):
        question_text = q.get("question", "").strip()
        marks = q.get("marks", "")
        q_year = q.get("year", "")
        answer = q.get("answer", "").strip()

        if not question_text:
            continue

        marks_str = f" [{marks} marks]" if marks else ""
        year_str = f" ({q_year})" if q_year else ""
        q_render = _safe_text(f"Q{i}.{marks_str}{year_str} {_strip_markdown(question_text)}")
        a_render = _safe_text(f"Ans: {_strip_markdown(answer)}") if answer else ""

        # Keep-together: measure the whole Q&A block first. If it
        # does not fit in the space left on this page, start the pair
        # on the next page instead of splitting question and answer.
        pdf.set_font(FONT_FAMILY, "B", 11)
        q_lines = _measure_lines(pdf, q_render, _full_width(pdf), 6.2, markdown=True)
        needed = q_lines * 6.2
        if a_render:
            pdf.set_font(FONT_FAMILY, "", 10)
            a_lines = _measure_lines(pdf, a_render, _full_width(pdf), 5.5, markdown=True)
            needed += 1 + a_lines * 5.5
        needed += 6  # gap after the pair
        if pdf.get_y() + needed > pdf.page_break_trigger:
            pdf.add_page()

        pdf.set_font(FONT_FAMILY, "B", 11)
        _multi_cell_full(
            pdf, 6.2, q_render,
            markdown=True,
        )

        if answer:
            pdf.ln(1)
            pdf.set_font(FONT_FAMILY, "", 10)
            pdf.set_text_color(*DIM)
            _multi_cell_full(pdf, 5.5, a_render, markdown=True)
            pdf.set_text_color(0, 0, 0)

        # A clear gap between one question and the next, so a long
        # compilation reads as separate questions, not one wall.
        pdf.ln(6)

    return _pdf_bytes(pdf)
