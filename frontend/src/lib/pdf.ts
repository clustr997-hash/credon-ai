"use client";

/**
 * In-browser PDF text extraction — lets Credon read documents even when
 * the backend reader service is offline. Falls back gracefully.
 */

let pdfjs: typeof import("pdfjs-dist") | null = null;
let workerReady = false;

export async function ensurePdfjs() {
  if (!pdfjs) {
    pdfjs = await import("pdfjs-dist");
  }
  if (!workerReady) {
    try {
      pdfjs.GlobalWorkerOptions.workerSrc = new URL(
        "pdfjs-dist/build/pdf.worker.min.mjs",
        import.meta.url
      ).toString();
    } catch {
      /* main-thread fallback */
    }
    workerReady = true;
  }
  return pdfjs;
}

/**
 * Render a PDF's pages to canvases (for the preview modal). The old modal
 * used an <iframe> with the blob URL — on Android Chrome that never
 * renders: the browser shows a download/open placeholder with the blob
 * UUID instead of pages. pdf.js rendering shows the real pages.
 * Renders progressively (first pages first), up to maxPages.
 */
export async function renderPdfPages(
  source: { url: string } | { data: ArrayBuffer },
  onPage: (canvas: HTMLCanvasElement, pageNumber: number, numPages: number) => void,
  maxPages = 20,
): Promise<{ numPages: number; rendered: number }> {
  const lib = await ensurePdfjs();
  const doc = await lib.getDocument(source).promise;
  const total = doc.numPages;
  const count = Math.min(total, maxPages);
  for (let i = 1; i <= count; i++) {
    const page = await doc.getPage(i);
    const viewport = page.getViewport({ scale: 1.6 });
    const canvas = document.createElement("canvas");
    canvas.width = Math.floor(viewport.width);
    canvas.height = Math.floor(viewport.height);
    canvas.style.width = "100%";
    canvas.style.height = "auto";
    canvas.style.display = "block";
    canvas.style.background = "#fff";
    canvas.style.borderRadius = "6px";
    canvas.style.marginBottom = "12px";
    const ctx = canvas.getContext("2d");
    if (!ctx) continue;
    await page.render({ canvasContext: ctx, viewport }).promise;
    onPage(canvas, i, total);
  }
  return { numPages: total, rendered: count };
}

export async function extractPdfText(file: File, maxChars = 14000): Promise<{ text: string; pages: number }> {
  // Send must never hang forever on a damaged/huge PDF: race the real
  // extraction against a 30s timeout with an honest error.
  let timer: ReturnType<typeof setTimeout> | undefined;
  const timeout = new Promise<never>((_, reject) => {
    timer = setTimeout(
      () => reject(new Error(`Reading ${file.name} timed out after 30 seconds — the file may be very large or damaged. Try a smaller file.`)),
      30_000
    );
  });
  try {
    return await Promise.race([extractPdfTextInner(file, maxChars), timeout]);
  } finally {
    if (timer !== undefined) clearTimeout(timer);
  }
}

async function extractPdfTextInner(file: File, maxChars = 14000): Promise<{ text: string; pages: number }> {
  const lib = await ensurePdfjs();
  const buffer = await file.arrayBuffer();
  const doc = await lib.getDocument({ data: buffer }).promise;

  let text = "";
  const pageBudget = Math.min(doc.numPages, 60);
  for (let i = 1; i <= pageBudget; i++) {
    if (text.length >= maxChars) break;
    const page = await doc.getPage(i);
    const content = await page.getTextContent();
    const pageText = content.items
      .map((item) => ("str" in item ? item.str : ""))
      .join(" ")
      .replace(/\s+/g, " ")
      .trim();
    if (pageText) text += `\n\n[Page ${i}] ${pageText}`;
  }

  if (text.length > maxChars) text = `${text.slice(0, maxChars)}\n\n[Document truncated for length]`;

  return { text: text.trim(), pages: doc.numPages };
}
