---
name: pptx
description: Read a PowerPoint deck and answer/summarise it; generate a presentation from an outline or notes. Use when the user shares a .pptx or asks for slides.
when_to_use: Skills panel Documents card; "make a presentation", "give me slides", "make a ppt"
inputs: attached .pptx, or title + slides (each with a title and bullet points)
outputs: answers/summary grounded on the deck, or a .pptx file download
route: Skills panel Documents card → POST /api/v1/documents/read (read), POST /api/v1/documents/pptx (generate)
mode: agent
---
# PPTX

Read and write PowerPoint decks with the standard library only
(`app.services.doc_formats` — PPTX is a ZIP of XML; no python-pptx
dependency, so this works on the free tier with no extra installs).

## Read

1. Pick the file in the Skills panel → Documents card — it uploads to `POST /api/v1/documents/read` (multipart `file`, `.pptx`). Response: `{format, filename, text, char_count, slides}` —
   one entry per slide with `title`, `paragraphs` and `text`.
2. Answer or summarise from that extracted text only. If the endpoint
   returns 400 ("no readable text"), say the deck could not be read —
   never invent slide content.

## Generate

`POST /api/v1/documents/pptx` with JSON:

```json
{"title": "DBMS Revision", "slides": [
  {"title": "Normalisation", "bullets": ["1NF: atomic values", "2NF: no partial dependency"]},
  {"title": "Joins", "bullets": ["Inner join: matching rows only"]}
]}
```

Slides also accept plain title strings (`["Intro", "Summary"]`) or one
markdown string (`"## Normalisation\n- 1NF: atomic values"`). Each slide
is a title plus bullet points, 16:9. Returns the `.pptx` as a download.

## Limits

- Slides are title + bullets only — no images, charts, animations or
  speaker notes. Keep bullets short; a slide holds what fits on screen.
- Generating the *content* (the outline, the bullets) needs a working
  model key; writing the file itself does not.
