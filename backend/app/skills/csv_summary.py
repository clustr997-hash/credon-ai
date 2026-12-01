"""CSV summariser — the csv-summarizer skill's real engine (stdlib only).

No model, no web, no new dependency: it reads the CSV text the user
attached (sent as ``document_context`` with the chat message) and returns
real column stats. It is wired through the existing ``POST /api/v1/chat``
document path — see ``app/routes/chat.py`` (CSV branch) — because a new
router would need a ``main.py`` registration, which the sibling worker
owns. The skill's SKILL.md records that route honestly.

Limits (so a huge file can't stall chat): at most ``max_chars`` of text
and ``max_rows`` of data rows are parsed; the summary says when it
truncated.
"""

from __future__ import annotations

import csv
import io
import statistics
from typing import Any

MAX_CHARS = 200_000
MAX_ROWS = 5_000
_MAX_COLS = 50

_CURRENCY = "₹$€£¥"


def _strip_document_header(text: str) -> str:
    """Drop the ``Document: <name>`` line the chat composer prepends to
    attached-file text (``Document: expenses.csv\\n...``). Raw CSV text
    sent by the skills panel has no such line and passes through."""
    lines = text.lstrip("\ufeff").splitlines()
    if lines and lines[0].startswith("Document:"):
        return "\n".join(lines[1:])
    return text


def looks_like_csv(text: str) -> bool:
    """True when the text parses as a table: a header row with >= 2
    columns and most of the following rows having the same column count."""
    cleaned = _strip_document_header(text or "")
    lines = [ln for ln in cleaned.splitlines() if ln.strip()][:20]
    if len(lines) < 2:
        return False
    for delimiter in (",", ";", "\t"):
        try:
            rows = list(csv.reader(io.StringIO("\n".join(lines)), delimiter=delimiter))
        except csv.Error:
            continue
        if len(rows) < 2 or len(rows[0]) < 2:
            continue
        width = len(rows[0])
        if width > _MAX_COLS:
            continue
        same_width = sum(1 for r in rows[1:] if len(r) == width)
        if rows[1:] and same_width / len(rows[1:]) >= 0.8:
            return True
    return False


def _detect_delimiter(sample: str) -> str:
    """Pick the delimiter whose rows are most consistently wide."""
    lines = [ln for ln in sample.splitlines() if ln.strip()][:20]
    best_delim, best_score = ",", -1.0
    for delimiter in (",", ";", "\t"):
        try:
            rows = list(csv.reader(io.StringIO("\n".join(lines)), delimiter=delimiter))
        except csv.Error:
            continue
        if len(rows) < 2 or len(rows[0]) < 2:
            continue
        width = len(rows[0])
        same = sum(1 for r in rows[1:] if len(r) == width)
        score = same + (width / 100.0)
        if score > best_score:
            best_delim, best_score = delimiter, score
    return best_delim


def _as_number(value: str) -> float | None:
    """Parse a cell as a number, tolerating thousands separators and a
    leading currency symbol. Returns None for non-numeric cells."""
    cleaned = value.strip().replace(",", "").strip(_CURRENCY).strip()
    if not cleaned:
        return None
    try:
        return float(cleaned)
    except ValueError:
        return None


def _round(value: float) -> int | float:
    rounded = round(value, 2)
    return int(rounded) if rounded == int(rounded) else rounded


def summarize_csv(text: str, *, max_chars: int = MAX_CHARS, max_rows: int = MAX_ROWS) -> dict[str, Any]:
    """Summarise CSV text. Returns a dict with ``ok`` plus, on success,
    ``rows``, ``columns`` (per-column stats), ``truncated`` and
    ``delimiter``. On failure ``ok`` is False and ``error`` explains why
    in plain language — never a fake summary."""
    cleaned = _strip_document_header(text or "")
    if not cleaned.strip():
        return {"ok": False, "error": "The CSV file is empty — there is nothing to summarise."}
    if len(cleaned) > max_chars:
        cleaned = cleaned[:max_chars]
        truncated_chars = True
    else:
        truncated_chars = False
    if not looks_like_csv(cleaned):
        return {
            "ok": False,
            "error": "This doesn't look like a CSV table — I need a header row and comma-separated rows. Check the file and try again.",
        }

    delimiter = _detect_delimiter(cleaned)
    try:
        rows = list(csv.reader(io.StringIO(cleaned), delimiter=delimiter))
    except csv.Error:
        return {"ok": False, "error": "I couldn't parse this CSV file — its rows don't line up. Check for stray quotes or line breaks inside cells."}
    header = [(h.strip() or f"Column {i + 1}") for i, h in enumerate(rows[0])]
    data = [r for r in rows[1:] if any(cell.strip() for cell in r)]
    truncated_rows = len(data) > max_rows
    data = data[:max_rows]

    columns: list[dict[str, Any]] = []
    for idx, name in enumerate(header):
        cells = [r[idx].strip() if idx < len(r) else "" for r in data]
        filled = [c for c in cells if c]
        numbers = [_as_number(c) for c in filled]
        numbers = [n for n in numbers if n is not None]
        col: dict[str, Any] = {
            "name": name,
            "filled": len(filled),
            "missing": len(cells) - len(filled),
        }
        # Numeric when at least 80% of the filled cells parse as numbers.
        if filled and len(numbers) / len(filled) >= 0.8:
            col["type"] = "number"
            col["min"] = _round(min(numbers))
            col["max"] = _round(max(numbers))
            col["mean"] = _round(statistics.fmean(numbers))
            col["median"] = _round(statistics.median(numbers))
        else:
            col["type"] = "text"
            counts: dict[str, int] = {}
            for c in filled:
                counts[c] = counts.get(c, 0) + 1
            top = sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))[:3]
            col["distinct"] = len(counts)
            col["top_values"] = [{"value": v, "count": n} for v, n in top]
        columns.append(col)

    return {
        "ok": True,
        "rows": len(data),
        "columns": columns,
        "delimiter": delimiter,
        "truncated": truncated_chars or truncated_rows,
    }


def render_csv_summary(summary: dict[str, Any], *, language: str = "en") -> str:
    """Render a summary dict as the chat answer (markdown)."""
    if not summary.get("ok"):
        return str(summary.get("error", "I couldn't summarise this CSV file."))
    intro = (
        "Aapki CSV file ka summary — ye real stats hain, file se nikale gaye:"
        if language == "hinglish"
        else "Here's the summary of your CSV file — real stats read from the file itself:"
    )
    lines = [intro, ""]
    lines.append(f"**Rows:** {summary['rows']}  ·  **Columns:** {len(summary['columns'])}")
    if summary.get("truncated"):
        lines.append("_Note: I read the first part of a large file — the stats cover what I read._")
    lines.append("")
    for col in summary["columns"]:
        if col["type"] == "number":
            lines.append(
                f"- **{col['name']}** (number, {col['filled']} filled, {col['missing']} blank): "
                f"min {col['min']}, max {col['max']}, average {col['mean']}, median {col['median']}"
            )
        else:
            top = ", ".join(f"{t['value']} ({t['count']}×)" for t in col["top_values"])
            distinct = f"{col['distinct']} different values" if col["distinct"] > 1 else "1 value"
            lines.append(
                f"- **{col['name']}** (text, {col['filled']} filled, {col['missing']} blank, {distinct})"
                + (f": most common — {top}" if top else "")
            )
    lines.append("")
    lines.append("Want more? Ask me about one column — e.g. \"which month had the highest spend?\" — and I'll work it out from the same file.")
    return "\n".join(lines)
