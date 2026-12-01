---
name: csv-summarizer
description: Summarise an attached CSV file — row and column counts plus real per-column stats (numeric ranges and averages, most common text values). Use when the user attaches a CSV or spreadsheet and asks what is in it.
when_to_use: "summarise this csv", "analyse this spreadsheet", "what is in this csv file", "csv stats", "summarise the data in this file"
inputs: an attached CSV file (its text)
outputs: row/column counts + per-column stats + a short summary
route: POST /api/v1/chat (query + document_context = CSV text)
mode: chat
---
# CSV Summariser

This skill runs with NO model and NO web search: the backend reads the
attached CSV text and computes real stats with the stdlib `csv` module
(`backend/app/skills/csv_summary.py`), wired through the existing chat
document path — a question about an attached CSV is answered from the
file itself, never by searching the web for the question words.

1. Parse the attached CSV (header row + data rows). If it doesn't parse
   as a table, say so plainly instead of inventing numbers.
2. Report: row count, column count, and per column — numeric columns get
   min / max / average / median; text columns get distinct-value counts
   and the most common values.
3. Never invent a value that isn't in the file. If the file is large, say
   that only the first part was read.
4. Offer the next step: the user can ask about one column ("which month
   had the highest spend?") and it is worked out from the same file.
