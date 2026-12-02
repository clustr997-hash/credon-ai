---
name: xlsx
description: Read a spreadsheet and answer questions about its data; generate a spreadsheet from a table, list or quiz results. Use when the user shares a .xlsx/.csv-style table or asks for an Excel file.
when_to_use: Skills panel Documents card; "make an Excel sheet", "give me a spreadsheet", "put this in Excel"
inputs: attached .xlsx, or title + headers + rows (lists, or objects)
outputs: answers grounded on the sheet data, or an .xlsx file download
route: Skills panel Documents card → POST /api/v1/documents/read (read), POST /api/v1/documents/xlsx (generate)
mode: agent
---
# XLSX

Read and write Excel spreadsheets with the standard library only
(`app.services.doc_formats` — XLSX is a ZIP of XML; no openpyxl
dependency, so this works on the free tier with no extra installs).

## Read

1. Pick the file in the Skills panel → Documents card — it uploads to `POST /api/v1/documents/read` (multipart `file`, `.xlsx`). Response: `{format, filename, text, char_count, sheets}` —
   one entry per sheet with `name` and `rows` (lists of cell strings).
2. Answer questions from those rows only. Quote the actual cell values;
   do not guess missing cells or invent totals. If the endpoint returns
   400 ("no readable text"), say the sheet could not be read.

## Generate

`POST /api/v1/documents/xlsx` with JSON:

```json
{"title": "Quiz Results", "headers": ["Topic", "Score", "Weak?"], "rows": [
  ["DBMS", 8, "No"],
  ["OS", 5, "Yes"]
]}
```

Rows also accept objects (`[{"Topic": "DBMS", "Score": 8}]` — headers are
inferred from the keys). Numbers stay numeric cells; the header row is
bold. Returns the `.xlsx` as a download. The title becomes the sheet name
(max 31 characters, Excel's limit).

## Limits

- One sheet per file; no formulas, charts or cell formatting beyond a
  bold header row.
- Generating the *content* (the table itself) needs a working model key;
  writing the file itself does not.
