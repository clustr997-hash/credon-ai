---
name: docx
description: Read a Word document and answer/summarise it; generate a Word document from a cheat-sheet, notes or report. Use when the user shares a .docx or asks for a Word file.
when_to_use: Skills panel Documents card; "make a Word document", "give me a docx", "summarise this Word file"
inputs: attached .docx, or title + markdown-ish text to write
outputs: answers/summary grounded on the document, or a .docx file download
route: Skills panel Documents card → POST /api/v1/documents/read (read), POST /api/v1/documents/docx (generate)
mode: agent
---
# DOCX

Read and write Word documents with the standard library only
(`app.services.doc_formats` — DOCX is a ZIP of XML; no python-docx
dependency, so this works on the free tier with no extra installs).

## Read

1. Pick the file in the Skills panel → Documents card — it uploads to `POST /api/v1/documents/read` (multipart `file`, `.docx`). Response: `{format, filename, text, char_count, paragraphs,
   tables}` — plain text plus tables (rows of cells).
2. Answer or summarise from that extracted text only. If the endpoint
   returns 400 ("no readable text"), say the file could not be read —
   never invent content for it.

## Generate

`POST /api/v1/documents/docx` with JSON:

```json
{"title": "DBMS Cheat Sheet", "content": "# Normalisation\n- 1NF: atomic values\n- 2NF: no partial dependency\n\n## Joins\n**Inner join** returns matching rows only."}
```

Content is markdown-ish: `# ` / `## ` / `### ` headings, `- ` bullets,
`1. ` numbered lists, `> ` quotes, `**bold**`, fenced code blocks.
Returns the `.docx` as a download. The title becomes the document title
and the suggested filename.

## Limits

- Formatting is structural (headings, lists, bold) — no images, headers,
  footers or tracked changes.
- Generating the *content* needs a working model key; writing the file
  itself does not.
