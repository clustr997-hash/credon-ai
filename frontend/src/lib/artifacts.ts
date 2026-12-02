"use client";

import type { jsPDF as JsPDFType } from "jspdf";

/**
 * Artifact exporters — client-side PDF (jsPDF) and PPTX (pptxgenjs).
 * Works with the backend offline.
 */

export type Slide = { title: string; bullets: string[]; notes?: string };

function stripMarkdown(md: string): string {
  return md
    .replace(/```[\s\S]*?```/g, " ")
    .replace(/!\[[^\]]*\]\([^)]*\)/g, "")
    .replace(/\[([^\]]+)\]\([^)]*\)/g, "$1")
    .replace(/^#{1,6}\s+/gm, "")
    .replace(/[*_~`>]/g, "")
    .replace(/\${1,2}[^$]*\${1,2}/g, " ")
    .trim();
}

/** Parse "## Slide N:" sections into structured slides; falls back to chunking. */
export function extractSlides(md: string): Slide[] {
  const sections = md.split(/^##\s+Slide\s*\d*\s*[:.]?\s*/im).slice(1);
  if (sections.length >= 2) {
    return sections.map((section) => {
      const [titleLine, ...rest] = section.split("\n");
      const bullets = rest
        .join("\n")
        .split(/\n+/)
        .map((line) => stripMarkdown(line.replace(/^[-•*]\s*/, "").trim()))
        .filter((line) => line.length > 1)
        .slice(0, 6);
      return { title: stripMarkdown(titleLine).slice(0, 80), bullets };
    });
  }
  // fallback: split by H2/H3 sections
  const parts = md.split(/^##?\s+/m).slice(1);
  const source = parts.length >= 3 ? parts : chunk(md, 5);
  return source.map((part, i) => {
    const lines = part.split("\n").filter(Boolean);
    const title = stripMarkdown(lines[0] || `Section ${i + 1}`).slice(0, 70);
    const bullets = lines
      .slice(1)
      .join(" ")
      .split(/(?<=\.)\s+|\n+/)
      .map((s) => stripMarkdown(s.replace(/^[-•*]\s*/, "").trim()))
      .filter((s) => s.length > 2)
      .slice(0, 5);
    return { title, bullets };
  });
}

function chunk(text: string, paragraphsPerChunk: number): string[] {
  const paragraphs = text.split(/\n{2,}/).filter((p) => p.trim());
  const chunks: string[] = [];
  for (let i = 0; i < paragraphs.length; i += paragraphsPerChunk) {
    chunks.push(paragraphs.slice(i, i + paragraphsPerChunk).join("\n\n"));
  }
  return chunks.length ? chunks : [text];
}

type PdfDoc = InstanceType<typeof JsPDFType>;

/* ── Content sanity (port of backend/app/services/content_sanity.py) ──
   The backend generator sanitizes model output before rendering; the
   client-side exporter used to render it verbatim, so a confident
   slip ("Rankine" as a refrigeration cycle, the nonsense rating
   "SEER-EIR") landed in the downloaded PDF unchanged. Same rules,
   same narrowness: a fix fires only in the sentence that makes the
   wrong claim, and nothing is ever invented. */
const SENTENCE_SPLIT_RE = /(?<=[.!?])\s+(?=[A-Z0-9(])/g;

function fixRankineInSentence(sentence: string): [string, boolean] {
  if (!/rankine/i.test(sentence) || !/refrigerat/i.test(sentence)) return [sentence, false];
  let next = sentence;
  next = next.replace(/\bthe\s+Rankine\s+cycle\b/gi, "the vapor-compression cycle");
  next = next.replace(/\bthe\s+Rankine\s+and\s+/gi, "the ");
  next = next.replace(/\bRankine\s+and\s+/gi, "");
  next = next.replace(/\s+and\s+Rankine\b/gi, "");
  next = next.replace(/\bRankine,?\s*/gi, "");
  if (next !== sentence) {
    next = next.replace(
      /based on the vapor compression processes\b/gi,
      "based on the vapor-compression process",
    );
    return [next.replace(/\s{2,}/g, " ").trim(), true];
  }
  return [sentence, false];
}

const SEER_EIR_RE = /\bSEER[\s\-/]*EIR\b/i;

function fixSeerEirInSentence(sentence: string): [string, boolean] {
  if (!SEER_EIR_RE.test(sentence)) return [sentence, false];
  let fixed = sentence;
  fixed = fixed.replace(/,\s*and\s+SEER[\s\-/]*EIR\b/gi, "");
  fixed = fixed.replace(/,\s*SEER[\s\-/]*EIR\s*,/gi, ",");
  fixed = fixed.replace(/,\s*SEER[\s\-/]*EIR\b(?=[\s.,;:!?]|$)/gi, "");
  fixed = fixed.replace(/\bSEER[\s\-/]*EIR\s*,\s*and\b/gi, "and");
  fixed = fixed.replace(/\bSEER[\s\-/]*EIR\s*,\s*(?=[A-Z])/gi, "");
  fixed = fixed.replace(/\s{2,}/g, " ");
  fixed = fixed.replace(/\s+([,.])/g, "$1").trim();
  if (fixed !== sentence) return [fixed, true];
  // Token present but not removable as a list member: leave it
  // unchanged rather than guessing what the model meant.
  return [sentence, false];
}

/** Apply the sanity rules sentence by sentence. Returns the original
 * text unchanged when nothing fires (or when a fix would gut it). */
export function sanitizeContentText(text: string): string {
  if (!text || !text.trim()) return text;
  const out = text.split(SENTENCE_SPLIT_RE).map((sentence) => {
    const [a] = fixRankineInSentence(sentence);
    const [b] = fixSeerEirInSentence(a);
    return b;
  });
  const cleaned = out.join(" ");
  return cleaned.trim() ? cleaned : text;
}

/** Strip inline Markdown markers but keep `**bold**` (the rich-text
 * renderer below turns it into real bold). */
function stripInline(text: string): string {
  return text
    .replace(/`([^`]*)`/g, "$1")
    .replace(/!\[([^\]]*)\]\([^)]*\)/g, "$1")
    .replace(/\[([^\]]+)\]\([^)]*\)/g, "$1")
    .replace(/(?<!\*)\*([^*]+)\*(?!\*)/g, "$1")
    .replace(/__([^_]+)__/g, "$1")
    .replace(/(?<!_)_([^_]+)_(?!_)/g, "$1")
    .replace(/~~([^~]+)~~/g, "$1");
}

/* ── Block parsing ────────────────────────────────────────────────
   The old exporter rendered the markdown line by line with one font:
   headings looked like body text, tables came out as literal pipes,
   a "Quiz" heading could glue onto the last bullet, and a question
   could split from its answer across a page break. Parsing into
   blocks first is what makes the layout rules possible. */
export type PdfBlock =
  | { type: "h1" | "h2" | "h3"; text: string }
  | { type: "para"; text: string }
  | { type: "bullet"; text: string }
  | { type: "numbered"; num: string; text: string }
  | { type: "qa"; q: string; a: string }
  | { type: "table"; header: string[]; rows: string[][] }
  | { type: "rule" }
  | { type: "code"; lines: string[] }
  | { type: "quote"; text: string };

const TABLE_SEP_RE = /^\|[\s:|-]+\|$/;

function splitTableRow(line: string): string[] {
  return line
    .trim()
    .replace(/^\||\|$/g, "")
    .split("|")
    .map((c) => c.trim());
}

function parseTableBlock(lines: string[]): { header: string[]; rows: string[][] } | null {
  if (lines.length < 2 || !/-/.test(lines[1]) || !TABLE_SEP_RE.test(lines[1])) return null;
  const header = splitTableRow(lines[0]);
  if (header.length < 2) return null;
  const rows: string[][] = [];
  for (const line of lines.slice(2)) {
    const cells = splitTableRow(line);
    if (cells.length === 1 && !cells[0]) continue;
    rows.push(
      cells.slice(0, header.length).concat(Array(Math.max(0, header.length - cells.length)).fill("")),
    );
  }
  return rows.length ? { header, rows } : null;
}

const QA_NUM_RE = /^((?:Q\s*\d+|\d+)[.)])\s+(.*)$/;
const ANSWER_RE = /^Ans(?:wer)?\s*[:\-]\s*(.*)$/i;

/** Parse Markdown into render blocks. Text fields are sanitized
 * (content-sanity port above); code blocks stay literal. */
export function parsePdfBlocks(markdown: string): PdfBlock[] {
  const lines = (markdown || "").split("\n");
  const blocks: PdfBlock[] = [];
  const clean = (t: string) => sanitizeContentText(t);
  let i = 0;
  while (i < lines.length) {
    const raw = lines[i];
    const line = raw.trim();
    if (!line) {
      i++;
      continue;
    }
    if (line.startsWith("```")) {
      const code: string[] = [];
      i++;
      while (i < lines.length && !lines[i].trim().startsWith("```")) {
        code.push(lines[i]);
        i++;
      }
      i++; // closing fence
      blocks.push({ type: "code", lines: code });
      continue;
    }
    const hm = line.match(/^(#{1,3})\s+(.*)$/);
    if (hm) {
      const level = hm[1].length as 1 | 2 | 3;
      blocks.push({ type: `h${level}` as "h1" | "h2" | "h3", text: clean(hm[2]) });
      i++;
      continue;
    }
    if (line.startsWith("|")) {
      const run = [line];
      let j = i + 1;
      while (j < lines.length && lines[j].trim().startsWith("|")) {
        run.push(lines[j].trim());
        j++;
      }
      const parsed = parseTableBlock(run);
      if (parsed) {
        blocks.push({
          type: "table",
          header: parsed.header.map(clean),
          rows: parsed.rows.map((row) => row.map(clean)),
        });
        i = j;
        continue;
      }
      // A lone |-line is not a table — fall through to paragraph.
    }
    if (/^(---|\*\*\*|___)$/.test(line)) {
      blocks.push({ type: "rule" });
      i++;
      continue;
    }
    if (line.startsWith("> ")) {
      blocks.push({ type: "quote", text: clean(line.slice(2)) });
      i++;
      continue;
    }
    const qm = line.match(QA_NUM_RE);
    if (qm) {
      // A numbered item followed by an Answer: line is one Q&A pair
      // and is rendered as a unit, never split across a page.
      let j = i + 1;
      while (j < lines.length && !lines[j].trim()) j++;
      const am = j < lines.length ? lines[j].trim().match(ANSWER_RE) : null;
      if (am) {
        blocks.push({ type: "qa", q: clean(line), a: clean(am[1]) });
        i = j + 1;
        continue;
      }
      blocks.push({ type: "numbered", num: qm[1], text: clean(qm[2]) });
      i++;
      continue;
    }
    const bm = line.match(/^[-*•]\s+(.*)$/);
    if (bm) {
      blocks.push({ type: "bullet", text: clean(bm[1]) });
      i++;
      continue;
    }
    blocks.push({ type: "para", text: clean(line) });
    i++;
  }
  return blocks;
}

/* ── Rich-text layout (inline **bold**) ───────────────────────────
   jsPDF has no Markdown: words are measured one by one in their own
   style, so `**key terms**` render bold and wrap correctly. */
type RichWord = { text: string; bold: boolean };
type RichLine = RichWord[];

function splitBold(text: string): { text: string; bold: boolean }[] {
  const parts = text.split("**");
  const out: { text: string; bold: boolean }[] = [];
  parts.forEach((p, idx) => {
    if (p) out.push({ text: p, bold: idx % 2 === 1 });
  });
  return out;
}

function layoutRich(doc: PdfDoc, text: string, maxWidth: number, fontSize: number, forceBold = false): RichLine[] {
  const words: RichWord[] = [];
  for (const seg of splitBold(text)) {
    for (const w of seg.text.split(/\s+/).filter(Boolean)) {
      words.push({ text: w, bold: forceBold || seg.bold });
    }
  }
  const lines: RichLine[] = [];
  let line: RichLine = [];
  let lineW = 0;
  for (const w of words) {
    doc.setFont("helvetica", w.bold ? "bold" : "normal");
    doc.setFontSize(fontSize);
    const ww = doc.getTextWidth(w.text);
    const spaceW = line.length ? doc.getTextWidth(" ") : 0;
    if (line.length && lineW + spaceW + ww > maxWidth) {
      lines.push(line);
      line = [w];
      lineW = ww;
    } else {
      line.push(w);
      lineW += spaceW + ww;
    }
  }
  if (line.length) lines.push(line);
  return lines;
}

function drawRichLine(doc: PdfDoc, line: RichLine, x: number, y: number, fontSize: number): void {
  doc.setFontSize(fontSize);
  let cx = x;
  line.forEach((w, idx) => {
    doc.setFont("helvetica", w.bold ? "bold" : "normal");
    if (idx > 0) cx += doc.getTextWidth(" ");
    doc.text(w.text, cx, y);
    cx += doc.getTextWidth(w.text);
  });
}

const ACCENT: [number, number, number] = [180, 84, 32];
const INK: [number, number, number] = [40, 40, 46];
const DIM: [number, number, number] = [70, 70, 70];
const FAINT: [number, number, number] = [130, 130, 130];

/** Build the PDF document (same structured rules as the backend
 * generator: brand bar + title block, heading hierarchy, a real
 * section break before Quiz, Q&A pairs kept together, no orphan
 * headings, real tables). Returns the jsPDF document so callers can
 * preview or save it; exportPdf below is the download path. */
export async function buildPdfDocument(title: string, markdown: string): Promise<PdfDoc> {
  const { jsPDF } = await import("jspdf");
  const doc = new jsPDF({ unit: "pt", format: "a4" });
  const margin = 56;
  const width = doc.internal.pageSize.getWidth() - margin * 2;
  const height = doc.internal.pageSize.getHeight();
  const bottom = height - margin;
  let y = margin;

  const addPage = () => {
    doc.addPage();
    y = margin;
  };
  const ensureSpace = (needed: number) => {
    if (y + needed > bottom) addPage();
  };

  /** Draw rich text, flowing across pages line by line. Returns the
   * y after the last line. */
  const drawRichText = (
    text: string,
    x: number,
    maxWidth: number,
    fontSize: number,
    lineHeight: number,
    color: [number, number, number] = INK,
    forceBold = false,
  ): number => {
    const lines = layoutRich(doc, stripInline(text), maxWidth, fontSize, forceBold);
    for (const line of lines) {
      if (y + lineHeight > bottom) addPage();
      doc.setTextColor(...color);
      drawRichLine(doc, line, x, y, fontSize);
      y += lineHeight;
    }
    return y;
  };
  const measureRich = (text: string, maxWidth: number, fontSize: number, lineHeight: number, forceBold = false): number =>
    layoutRich(doc, stripInline(text), maxWidth, fontSize, forceBold).length * lineHeight;

  /* ── title block: dark brand bar, large centered title, meta line,
   * rule — the same shape as the backend generator's title block. */
  doc.setFillColor(7, 20, 30);
  doc.rect(0, 0, doc.internal.pageSize.getWidth(), 18, "F");
  doc.setFont("helvetica", "bold");
  doc.setFontSize(10);
  doc.setTextColor(255, 255, 255);
  doc.text("CREDON AI", doc.internal.pageSize.getWidth() / 2, 12, { align: "center" });
  y = 40;
  doc.setFont("helvetica", "bold");
  doc.setFontSize(20);
  doc.setTextColor(20, 20, 24);
  const titleLines = doc.splitTextToSize(title || "Credon", width);
  for (const tline of titleLines) {
    doc.text(tline, doc.internal.pageSize.getWidth() / 2, y, { align: "center" });
    y += 24;
  }
  doc.setFont("helvetica", "italic");
  doc.setFontSize(9);
  doc.setTextColor(...DIM);
  doc.text(`Credon AI · ${new Date().toLocaleDateString()}`, doc.internal.pageSize.getWidth() / 2, y, { align: "center" });
  y += 8;
  doc.setDrawColor(200, 200, 200);
  doc.setLineWidth(0.75);
  doc.line(margin, y, margin + width, y);
  y += 14;

  const drawHeading = (text: string, level: 1 | 2 | 3): void => {
    const size = level === 1 ? 16 : level === 2 ? 13.5 : 12;
    const clean = stripInline(text).replace(/\*\*/g, "");
    if (clean.trim().toLowerCase() === "quiz" && y > margin + 1) {
      // A real section break before the Quiz: the shipped bug was the
      // "Quiz" heading glued onto the last cheat-sheet bullet's line.
      addPage();
    } else {
      // Orphan control: the heading plus at least two body lines must
      // fit, or the heading moves to the next page.
      const h = doc.splitTextToSize(clean, width).length * (size + 4);
      ensureSpace(h + 2 * 15 + 4);
    }
    y += 6;
    doc.setFont("helvetica", "bold");
    doc.setFontSize(size);
    doc.setTextColor(...ACCENT);
    for (const hline of doc.splitTextToSize(clean, width)) {
      doc.text(hline, margin, y);
      y += size + 4;
    }
    if (level <= 2) {
      doc.setDrawColor(224, 129, 88);
      doc.setLineWidth(0.75);
      doc.line(margin, y + 1, margin + width, y + 1);
      y += 6;
    } else {
      y += 2;
    }
  };

  const drawTable = (header: string[], rows: string[][]): void => {
    const colW = width / header.length;
    const pad = 4;
    const cellLH = 13;
    const headLines = header.map((h) => layoutRich(doc, stripInline(h), colW - pad * 2, 10, true));
    const bodyLines = rows.map((row) => row.map((c) => layoutRich(doc, stripInline(c), colW - pad * 2, 10)));
    const headH = Math.max(...headLines.map((l) => l.length)) * cellLH + 8;
    const rowHs = bodyLines.map((cells) => Math.max(...cells.map((l) => l.length)) * cellLH + 8);
    // Heading plus the header row and first data row must fit, or the
    // whole table starts on the next page.
    ensureSpace(headH + (rowHs[0] ?? 0) + 4);
    const drawHeaderRow = () => {
      doc.setFillColor(255, 243, 235);
      doc.setDrawColor(200, 200, 200);
      doc.setFontSize(10);
      header.forEach((_, ci) => {
        const x = margin + ci * colW;
        doc.rect(x, y, colW, headH, "FD");
        doc.setTextColor(...ACCENT);
        headLines[ci].forEach((line, li) => {
          drawRichLine(doc, line, x + pad, y + 4 + (li + 1) * cellLH - 4, 10);
        });
      });
      y += headH;
    };
    drawHeaderRow();
    rows.forEach((_, ri) => {
      if (y + rowHs[ri] > bottom) {
        addPage();
        drawHeaderRow();
      }
      const rowY = y;
      doc.setDrawColor(200, 200, 200);
      doc.setFontSize(10);
      bodyLines[ri].forEach((lines, ci) => {
        const x = margin + ci * colW;
        doc.rect(x, rowY, colW, rowHs[ri]);
        doc.setTextColor(...INK);
        lines.forEach((line, li) => {
          drawRichLine(doc, line, x + pad, rowY + 4 + (li + 1) * cellLH - 4, 10);
        });
      });
      y += rowHs[ri];
    });
    y += 6;
  };

  for (const block of parsePdfBlocks(markdown)) {
    switch (block.type) {
      case "h1":
        drawHeading(block.text, 1);
        break;
      case "h2":
        drawHeading(block.text, 2);
        break;
      case "h3":
        drawHeading(block.text, 3);
        break;
      case "para":
        y = drawRichText(block.text, margin, width, 10.5, 15);
        y += 4;
        break;
      case "bullet": {
        const lines = layoutRich(doc, stripInline(block.text), width - 14, 10.5);
        for (const line of lines) {
          if (y + 15 > bottom) addPage();
          doc.setTextColor(...INK);
          if (line === lines[0]) {
            doc.setFont("helvetica", "normal");
            doc.setFontSize(10.5);
            doc.text("•", margin, y);
          }
          drawRichLine(doc, line, margin + 14, y, 10.5);
          y += 15;
        }
        y += 2;
        break;
      }
      case "numbered": {
        const lines = layoutRich(doc, stripInline(block.text), width - 16, 10.5);
        for (const line of lines) {
          if (y + 15 > bottom) addPage();
          doc.setTextColor(...INK);
          if (line === lines[0]) {
            doc.setFont("helvetica", "bold");
            doc.setFontSize(10.5);
            doc.text(block.num, margin, y);
          }
          drawRichLine(doc, line, margin + 16, y, 10.5);
          y += 15;
        }
        y += 2;
        break;
      }
      case "qa": {
        // Keep-together: measure the whole Q&A block first; if it
        // does not fit in the space left, start the pair on the next
        // page instead of splitting question and answer.
        const qH = measureRich(block.q, width, 11, 15.5, true);
        const aH = measureRich(`Ans: ${block.a}`, width, 10, 14);
        const total = qH + 2 + aH + 8;
        if (total <= height - 2 * margin) ensureSpace(total);
        y = drawRichText(block.q, margin, width, 11, 15.5, INK, true);
        y += 2;
        y = drawRichText(`**Ans:** ${block.a}`, margin, width, 10, 14, DIM);
        y += 8;
        break;
      }
      case "table":
        drawTable(block.header, block.rows);
        break;
      case "rule":
        y += 4;
        doc.setDrawColor(200, 200, 200);
        doc.setLineWidth(0.75);
        doc.line(margin, y, margin + width, y);
        y += 8;
        break;
      case "code":
        doc.setFont("courier", "normal");
        doc.setFontSize(9.5);
        doc.setTextColor(...DIM);
        for (const cline of block.lines) {
          for (const piece of doc.splitTextToSize(cline, width - 12)) {
            if (y + 13.5 > bottom) addPage();
            doc.text(piece, margin + 6, y);
            y += 13.5;
          }
        }
        y += 4;
        break;
      case "quote":
        y = drawRichText(block.text, margin + 6, width - 6, 10.5, 15, DIM);
        y += 4;
        break;
    }
  }

  const pageCount = doc.getNumberOfPages();
  for (let i = 1; i <= pageCount; i++) {
    doc.setPage(i);
    doc.setFont("helvetica", "italic");
    doc.setFontSize(8);
    doc.setTextColor(...FAINT);
    doc.text(`Generated by Credon AI  |  Page ${i}/${pageCount}`, margin, height - 24);
  }
  return doc;
}

export async function exportPdf(title: string, markdown: string): Promise<void> {
  const doc = await buildPdfDocument(title, markdown);
  doc.save(`${sanitize(title) || "credon"}.pdf`);
}

export async function exportPptx(title: string, markdown: string): Promise<void> {
  const PptxGenJS = (await import("pptxgenjs")).default;
  const pptx = new PptxGenJS();
  pptx.layout = "LAYOUT_16x9";
  pptx.author = "Credon AI";

  const slides = extractSlides(markdown);
  const ink = "1C1917";
  const dim = "78716C";
  const accent = "C9653C";

  const cover = pptx.addSlide();
  cover.addShape(pptx.ShapeType.rect, { x: 0, y: 0, w: "100%", h: "100%", fill: { color: "0B0B0D" } });
  cover.addShape(pptx.ShapeType.ellipse, { x: 6.1, y: 1.15, w: 0.28, h: 0.28, fill: { color: accent } });
  cover.addText(title.slice(0, 90) || "Credon", {
    x: 0.6, y: 1.6, w: 8.8, fontSize: 34, bold: true, color: "FAF9F6", fontFace: "Georgia",
  });
  cover.addText("Built with Credon AI", { x: 0.62, y: 2.9, fontSize: 13, color: "A8A29E" });

  for (const slide of slides) {
    const s = pptx.addSlide();
    s.addText(slide.title || "Slide", {
      x: 0.55, y: 0.45, w: 8.9, fontSize: 24, bold: true, color: ink, fontFace: "Georgia",
    });
    s.addShape(pptx.ShapeType.rect, { x: 0.58, y: 1.12, w: 0.7, h: 0.045, fill: { color: accent } });
    if (slide.bullets.length) {
      s.addText(slide.bullets.map((b) => ({ text: b, options: { bullet: true, breakLine: true } })), {
        x: 0.62, y: 1.45, w: 8.75, h: 3.9, fontSize: 15, color: "292524", lineSpacingMultiple: 1.25, valign: "top",
      });
    }
    s.addText("Credon AI", { x: 8.7, y: 5.15, w: 1.1, fontSize: 9, color: dim, align: "right" });
  }

  await pptx.writeFile({ fileName: `${sanitize(title) || "credon-slides"}.pptx` });
}

function sanitize(name: string): string {
  return name.replace(/[^\w\s-]/g, "").trim().replace(/\s+/g, "-").slice(0, 60).toLowerCase();
}
