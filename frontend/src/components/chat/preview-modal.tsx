"use client";

import { useEffect, useRef, useState } from "react";
import { IconX } from "./icons";
import { renderPdfPages } from "@/lib/pdf";

export type PreviewTarget = {
  kind: "image" | "pdf";
  name: string;
  url?: string; // object URL for images
  text?: string; // extracted PDF text
};

function PdfPages({ url, name }: { url: string; name: string }) {
  const hostRef = useRef<HTMLDivElement | null>(null);
  const [state, setState] = useState<"loading" | "done" | "failed">("loading");
  const [progress, setProgress] = useState("");
  const [total, setTotal] = useState(0);

  useEffect(() => {
    let cancelled = false;
    setState("loading");
    setProgress("");
    setTotal(0);
    if (hostRef.current) hostRef.current.innerHTML = "";
    renderPdfPages(
      { url },
      (canvas, pageNumber, numPages) => {
        if (cancelled) return;
        setTotal(numPages);
        setProgress(`Page ${pageNumber} of ${numPages}…`);
        hostRef.current?.appendChild(canvas);
      },
      20
    )
      .then(({ numPages }) => {
        if (cancelled) return;
        setTotal(numPages);
        setProgress("");
        setState("done");
      })
      .catch(() => {
        if (!cancelled) setState("failed");
      });
    return () => {
      cancelled = true;
    };
  }, [url]);

  if (state === "failed") {
    return (
      <div className="flex flex-col items-center justify-center gap-4 p-8 text-center">
        <div className="text-4xl" aria-hidden>
          📄
        </div>
        <p className="text-sm" style={{ color: "var(--text-dim)" }}>
          This PDF could not be rendered here. Download it to open it in your PDF app.
        </p>
        <a
          href={url}
          download={name}
          className="rounded-full bg-[var(--accent)] px-4 py-2 text-sm font-medium text-white"
        >
          Download {name}
        </a>
      </div>
    );
  }
  return (
    <div className="min-h-[320px] p-4">
      {state === "loading" && (
        <p className="pb-3 text-center text-xs" style={{ color: "var(--text-faint)" }}>
          Rendering PDF{progress ? ` — ${progress}` : "…"}
        </p>
      )}
      {total > 20 && state === "done" && (
        <p className="pb-3 text-center text-xs" style={{ color: "var(--text-faint)" }}>
          Showing the first 20 of {total} pages — download for the rest.
        </p>
      )}
      <div ref={hostRef} />
    </div>
  );
}

export function PreviewModal({
  target,
  onClose,
}: {
  target: PreviewTarget | null;
  onClose: () => void;
}) {
  const [tab, setTab] = useState<"file" | "text">("file");

  useEffect(() => {
    if (target) setTab(target.kind === "image" ? "file" : target.url ? "file" : "text");
  }, [target]);

  if (!target) return null;

  return (
    <div className="fixed inset-0 z-[70] flex items-center justify-center p-4 sm:p-8">
      <div className="anim-fade-in absolute inset-0 bg-black/70 backdrop-blur-sm" onClick={onClose} />
      <div className="anim-scale-in relative flex h-full max-h-[88dvh] w-full max-w-3xl flex-col overflow-hidden rounded-2xl border shadow-2xl" style={{ borderColor: "var(--border-strong)", background: "var(--surface)" }}>
        <header className="flex items-center gap-3 border-b px-4 py-3" style={{ borderColor: "var(--border)" }}>
          <span className="min-w-0 flex-1 truncate text-[14px] font-medium">{target.name}</span>
          {target.url && (
            <a
              href={target.url}
              download={target.name}
              className="shrink-0 rounded-lg border px-3 py-1.5 text-[12px] font-medium"
              style={{ borderColor: "var(--border)", color: "var(--text-dim)" }}
            >
              Download
            </a>
          )}
          {target.kind === "pdf" && target.text && (
            <button
              onClick={() => setTab((t) => (t === "file" ? "text" : "file"))}
              className="rounded-lg border px-3 py-1.5 text-[12px] font-medium"
              style={{ borderColor: "var(--border)", color: "var(--text-dim)" }}
            >
              {tab === "file" ? "Read extracted text" : "View original"}
            </button>
          )}
          <button onClick={onClose} aria-label="Close preview" className="flex h-8 w-8 items-center justify-center rounded-lg hover:bg-white/[0.05]" style={{ color: "var(--text-dim)" }}>
            <IconX size={16} />
          </button>
        </header>
        <div className="min-h-0 flex-1 overflow-auto bg-black/20">
          {tab === "file" ? (
            target.kind === "image" && target.url ? (
              // eslint-disable-next-line @next/next/no-img-element
              <img src={target.url} alt={target.name} className="mx-auto max-h-full max-w-full object-contain" />
            ) : target.kind === "pdf" && target.url ? (
              // pdf.js renders the real pages. The old <iframe> with the
              // blob URL never renders on Android Chrome — it shows a
              // download/open placeholder with the blob's UUID instead.
              <PdfPages url={target.url} name={target.name} />
            ) : (
              <p className="p-8 text-center text-[13px]" style={{ color: "var(--text-faint)" }}>
                Preview unavailable — the extracted text is what Credon reads.
              </p>
            )
          ) : (
            <pre className="p-5 font-mono text-[12.5px] leading-relaxed whitespace-pre-wrap" style={{ color: "var(--text-dim)" }}>
              {target.text?.slice(0, 12000) ||
                "Credon couldn't read any text from this file — it's probably a scanned or image-based file. Try a text-based PDF, or ask about the file and Credon will say what it can and can't read instead of guessing."}
            </pre>
          )}
        </div>
      </div>
    </div>
  );
}
