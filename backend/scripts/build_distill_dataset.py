"""Build and validate Credon's distillation dataset.

The teacher (a large model) writes the examples; the student (Qwen3-8B)
learns from them. This script is the quality gate: nothing enters the
training file without passing every check here.

Schema (matches backend/scripts/auto_trainer.py exactly, so the training
pipeline can consume the file directly):
    {"instruction": <question>, "input": "", "output": <answer>,
     "system": "You are Credon AI, an intelligent assistant that explains
                clearly and accurately."}

Usage:
    python backend/scripts/build_distill_dataset.py --check \
        backend/data/credon_distill_pilot.jsonl \
        --meta backend/data/credon_distill_pilot.meta.json
    python backend/scripts/build_distill_dataset.py --check \
        backend/data/credon_distill_eval.jsonl \
        --meta backend/data/credon_distill_eval.meta.json \
        --other backend/data/credon_distill_pilot.jsonl
    python backend/scripts/build_distill_dataset.py --stats \
        backend/data/credon_distill_pilot.jsonl
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

SYSTEM_PROMPT = (
    "You are Credon AI, an intelligent assistant that explains clearly "
    "and accurately."
)

MIN_INSTRUCTION_LEN = 3
MAX_INSTRUCTION_LEN = 500
MIN_OUTPUT_LEN = 40
MAX_OUTPUT_LEN = 4000

# Patterns that must never appear in a training example.
FORBIDDEN = [
    (re.compile(r"\[Response style instructions:"), "leaked style-instructions marker"),
    (re.compile(r"\[Source\]"), "bare 'Source' link label"),
    (re.compile(r"(?m)^\s*[-*]\s+Source\s*$"), "bare 'Source' bullet"),
    (re.compile("\ufffd"), "replacement character (encoding damage)"),
]

CATEGORIES = {"concept", "study_plan", "cited_research", "hinglish"}


def build_record(instruction: str, output: str, input_text: str = "") -> dict[str, str]:
    """One training record in the auto_trainer.py schema."""
    return {
        "instruction": instruction.strip(),
        "input": input_text.strip(),
        "output": output.strip(),
        "system": SYSTEM_PROMPT,
    }


def _normalise(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", text.lower()).strip()


def _check_record(rec: object, line_no: int, errors: list[str],
                  min_output_len: int = MIN_OUTPUT_LEN) -> None:
    if not isinstance(rec, dict):
        errors.append(f"line {line_no}: not a JSON object")
        return
    for field in ("instruction", "input", "output", "system"):
        if field not in rec:
            errors.append(f"line {line_no}: missing field '{field}'")
    if errors and f"line {line_no}" in errors[-1]:
        return
    instruction = rec.get("instruction", "")
    output = rec.get("output", "")
    system = rec.get("system", "")
    if not isinstance(instruction, str) or not instruction.strip():
        errors.append(f"line {line_no}: empty instruction")
    elif not MIN_INSTRUCTION_LEN <= len(instruction.strip()) <= MAX_INSTRUCTION_LEN:
        errors.append(
            f"line {line_no}: instruction length {len(instruction.strip())} "
            f"outside {MIN_INSTRUCTION_LEN}-{MAX_INSTRUCTION_LEN}"
        )
    if not isinstance(output, str) or not output.strip():
        errors.append(f"line {line_no}: empty output")
    elif not min_output_len <= len(output.strip()) <= MAX_OUTPUT_LEN:
        errors.append(
            f"line {line_no}: output length {len(output.strip())} "
            f"outside {min_output_len}-{MAX_OUTPUT_LEN}"
        )
    if system != SYSTEM_PROMPT:
        errors.append(f"line {line_no}: system prompt differs from the standard line")
    for pattern, label in FORBIDDEN:
        if isinstance(output, str) and pattern.search(output):
            errors.append(f"line {line_no}: forbidden pattern — {label}")
        if isinstance(instruction, str) and pattern.search(instruction):
            errors.append(f"line {line_no}: forbidden pattern in instruction — {label}")


def load_jsonl(path: Path, min_output_len: int = MIN_OUTPUT_LEN) -> tuple[list[dict], list[str]]:
    records: list[dict] = []
    errors: list[str] = []
    for line_no, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        if not line.strip():
            errors.append(f"line {line_no}: blank line")
            continue
        try:
            rec = json.loads(line)
        except json.JSONDecodeError as exc:
            errors.append(f"line {line_no}: invalid JSON ({exc})")
            continue
        records.append(rec)
        _check_record(rec, line_no, errors, min_output_len)
    return records, errors


def validate(path: Path, meta_path: Path | None, other_path: Path | None,
             expected: int | None, min_output_len: int = MIN_OUTPUT_LEN) -> int:
    records, errors = load_jsonl(path, min_output_len)

    seen: dict[str, int] = {}
    for line_no, rec in enumerate(records, 1):
        if not isinstance(rec, dict):
            continue
        key = _normalise(str(rec.get("instruction", "")))
        if key in seen:
            errors.append(
                f"line {line_no}: duplicate instruction (first seen line {seen[key]})"
            )
        else:
            seen[key] = line_no

    if expected is not None and len(records) != expected:
        errors.append(f"expected {expected} records, found {len(records)}")

    if other_path is not None:
        other_records, other_errors = load_jsonl(other_path, min_output_len)
        errors.extend(f"other file: {e}" for e in other_errors)
        other_keys = {_normalise(str(r.get("instruction", ""))) for r in other_records
                      if isinstance(r, dict)}
        for line_no, rec in enumerate(records, 1):
            if isinstance(rec, dict) and _normalise(str(rec.get("instruction", ""))) in other_keys:
                errors.append(
                    f"line {line_no}: instruction also appears in {other_path.name} "
                    "(eval must be held out from training)"
                )

    if meta_path is not None:
        try:
            meta = json.loads(meta_path.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError) as exc:
            errors.append(f"meta file unreadable: {exc}")
            meta = None
        if meta is not None:
            lines = meta.get("lines", [])
            if len(lines) != len(records):
                errors.append(
                    f"meta lists {len(lines)} lines but file has {len(records)}"
                )
            counts: dict[str, int] = {}
            for entry in lines:
                cat = entry.get("category", "")
                if cat not in CATEGORIES and cat != "eval":
                    errors.append(f"meta line {entry.get('line')}: unknown category '{cat}'")
                counts[cat] = counts.get(cat, 0) + 1
            for cat, want in (meta.get("categories") or {}).items():
                if counts.get(cat, 0) != want:
                    errors.append(
                        f"meta category '{cat}': listed {want}, counted {counts.get(cat, 0)}"
                    )

    total_chars = sum(len(str(r.get("output", ""))) for r in records if isinstance(r, dict))
    print(f"File: {path}")
    print(f"Records: {len(records)}")
    print(f"Mean output length: {total_chars // max(len(records), 1)} chars")
    if errors:
        print(f"FAILED — {len(errors)} problem(s):")
        for err in errors:
            print(f"  - {err}")
        return 1
    print("OK — all checks passed")
    return 0


def stats(path: Path) -> int:
    records, errors = load_jsonl(path)
    if errors:
        print(f"{len(errors)} problem(s) in {path}:")
        for err in errors[:20]:
            print(f"  - {err}")
        return 1
    from collections import Counter

    words = Counter()
    for rec in records:
        words.update(_normalise(str(rec.get("instruction", ""))).split())
    print(f"File: {path}")
    print(f"Records: {len(records)}")
    print("Most common instruction words:", words.most_common(10))
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="Validate Credon distillation data")
    parser.add_argument("--check", metavar="FILE", help="JSONL file to validate")
    parser.add_argument("--stats", metavar="FILE", help="JSONL file to summarise")
    parser.add_argument("--meta", metavar="FILE", help="Meta JSON with per-line categories")
    parser.add_argument("--other", metavar="FILE",
                        help="Second JSONL file that must not share instructions")
    parser.add_argument("--expected", type=int, help="Expected record count")
    parser.add_argument("--min-output", type=int, default=MIN_OUTPUT_LEN,
                        help="Minimum output length (eval reference answers "
                             "may be shorter; default 40)")
    args = parser.parse_args()

    if args.check:
        return validate(Path(args.check),
                        Path(args.meta) if args.meta else None,
                        Path(args.other) if args.other else None,
                        args.expected, args.min_output)
    if args.stats:
        return stats(Path(args.stats))
    parser.print_help()
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
