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
"""

from __future__ import annotations

import base64
import hashlib
import re
import tempfile
from pathlib import Path
from typing import Any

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

    for raw_line in lines:
        raw_stripped = raw_line.strip()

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
            pdf.ln(4 if level > 1 else 5)
            pdf.set_font(FONT_FAMILY, "B", size)
            _multi_cell_full(pdf, 7.5, _safe_text(_strip_markdown(m_head.group(2))))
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


def generate_cheat_sheet_pdf(
    title: str,
    points: list[str],
    subject: str = "",
) -> bytes:
    """Generate a compact cheat sheet PDF with key points."""
    pdf = _new_pdf()
    _brand_header(pdf)
    _title_block(pdf, f"Cheat Sheet: {title}", f"Subject: {subject.title()}" if subject else "")

    for i, point in enumerate(points, 1):
        clean_point = _strip_markdown(point).strip()
        if not clean_point:
            continue
        pdf.set_font(FONT_FAMILY, "B", 10.5)
        num_w = 12
        pdf.set_x(pdf.l_margin)
        pdf.cell(num_w, 5.5, f"{i}.")
        pdf.set_font(FONT_FAMILY, "", 10.5)
        pdf.multi_cell(
            w=pdf.w - pdf.l_margin - pdf.r_margin - num_w,
            h=5.5,
            text=_safe_text(clean_point),
            markdown=True,
        )
        pdf.ln(2)

    return _pdf_bytes(pdf)


def generate_pyq_pdf(
    title: str,
    questions: list[dict[str, Any]],
    subject: str = "",
    year: str = "",
) -> bytes:
    """Generate a previous year questions compilation PDF.

    Each question dict: {"question": str, "marks": int|str, "year": str, "answer": str (optional)}
    """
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

        pdf.set_font(FONT_FAMILY, "B", 11)
        marks_str = f" [{marks} marks]" if marks else ""
        year_str = f" ({q_year})" if q_year else ""
        _multi_cell_full(
            pdf, 6.2, _safe_text(f"Q{i}.{marks_str}{year_str} {_strip_markdown(question_text)}"),
            markdown=True,
        )

        if answer:
            pdf.ln(1)
            pdf.set_font(FONT_FAMILY, "", 10)
            pdf.set_text_color(*DIM)
            _multi_cell_full(pdf, 5.5, _safe_text(f"Ans: {_strip_markdown(answer)}"), markdown=True)
            pdf.set_text_color(0, 0, 0)

        # A clear gap between one question and the next, so a long
        # compilation reads as separate questions, not one wall.
        pdf.ln(6)

    return _pdf_bytes(pdf)
