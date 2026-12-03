"use client";

import { useEffect, useRef, useState } from "react";
import { API } from "@/lib/api";
import { ModalShell } from "./shell";
import { IconCheck, IconFile, IconX } from "@/components/chat/icons";

type Ingested = {
  filename: string;
  ok: boolean;
  text?: string;
  /** Backend document_id — needed to open the right entry and to delete
   *  it. Every ingest response returns one; notes generate one here. */
  id?: string;
};

type SavedDocument = {
  document_id: string;
  title: string;
  text: string;
  source_type?: string;
};

export function KnowledgeModal({
  open,
  onClose,
  userId,
  onOpenDocument,
}: {
  open: boolean;
  onClose: () => void;
  userId: string;
  /** Open a library row's document in the canvas (ArtifactPanel),
   * where Refine is available. Rows without readable text can't open. */
  onOpenDocument?: (doc: { title: string; text: string }) => void;
}) {
  const [mode, setMode] = useState<"upload" | "text">("upload");
  const [title, setTitle] = useState("");
  const [text, setText] = useState("");
  const [busy, setBusy] = useState(false);
  const [result, setResult] = useState<string>("");
  const [notice, setNotice] = useState<string>("");
  const [ingested, setIngested] = useState<Ingested[]>([]);
  const [expandedKey, setExpandedKey] = useState<string | null>(null);
  const [confirmDeleteKey, setConfirmDeleteKey] = useState<string | null>(null);
  const [deletingKey, setDeletingKey] = useState<string | null>(null);
  const fileRef = useRef<HTMLInputElement>(null);

  // Saved entries from earlier sessions, not just this modal session:
  // the list used to show only files uploaded while the modal was open,
  // so a note saved yesterday never appeared here at all. The list
  // endpoint (GET /api/v1/ingest/documents/{user_id}) is a backend
  // handoff — until it lands this fetch 404s and is ignored, and the
  // session rows below still work.
  useEffect(() => {
    if (!open || !userId) return;
    let cancelled = false;
    void fetch(`${API}/api/v1/ingest/documents/${encodeURIComponent(userId)}`)
      .then((r) => (r.ok ? r.json() : null))
      .then((data) => {
        if (cancelled || !data || !Array.isArray((data as { documents?: unknown }).documents)) return;
        const saved: Ingested[] = ((data as { documents: SavedDocument[] }).documents || [])
          .map((d) => ({
            filename: String(d.title || "Untitled"),
            ok: true,
            text: String(d.text || "") || undefined,
            id: String(d.document_id || "") || undefined,
          }))
          .filter((d) => d.id);
        if (saved.length === 0) return;
        setIngested((prev) => {
          const seen = new Set(prev.map((p) => p.id).filter(Boolean));
          const fresh = saved.filter((s) => s.id && !seen.has(s.id));
          return fresh.length ? [...fresh, ...prev] : prev;
        });
      })
      .catch(() => { /* list endpoint not live yet — session rows still work */ });
    return () => { cancelled = true; };
  }, [open, userId]);

  async function deleteEntry(item: Ingested, key: string) {
    // No backend id (shouldn't happen — every ingest returns one):
    // the row was never confirmed saved, so dropping it locally is all
    // there is to do.
    if (!item.id) {
      setIngested((prev) => prev.filter((p) => p !== item));
      setConfirmDeleteKey(null);
      return;
    }
    setDeletingKey(key);
    try {
      const res = await fetch(
        `${API}/api/v1/ingest/document/${encodeURIComponent(item.id)}?user_id=${encodeURIComponent(userId)}`,
        { method: "DELETE" }
      );
      const data = await res.json().catch(() => ({} as Record<string, unknown>));
      if (res.ok && (data as { ok?: unknown }).ok !== false) {
        setIngested((prev) => prev.filter((p) => p !== item));
        setExpandedKey((prev) => (prev === key ? null : prev));
        setNotice(`Deleted “${item.filename}”.`);
        setResult("");
      } else {
        setResult(
          "Couldn't delete that entry — the engine doesn't support deleting it yet. It stays in your library."
        );
      }
    } catch {
      setResult("Couldn't reach the engine to delete that entry. It stays in your library.");
    } finally {
      setDeletingKey(null);
      setConfirmDeleteKey(null);
    }
  }

  async function uploadFiles(files: FileList | null) {
    if (!files || files.length === 0) return;
    setBusy(true);
    setResult("");
    for (const file of Array.from(files)) {
      const form = new FormData();
      form.append("user_id", userId);
      form.append("file", file);
      form.append("source_type", "pdf");
      try {
        const endpoint = file.type.startsWith("image/") ? "/api/v1/ingest/image" : "/api/v1/ingest/pdf";
        const response = await fetch(`${API}${endpoint}`, { method: "POST", body: form });
        const data = await response.json();
        // Keep the readable text with the row so tapping it can open
        // the document in the canvas (Refine). Images return it as
        // vision_text; PDFs as text (ocr_text for scanned ones).
        const readText = String(data.vision_text || data.text || data.ocr_text || "");
        const docId = String(data.document_id || "") || undefined;
        setIngested((prev) => [...prev, { filename: file.name, ok: response.ok && data.ok, text: readText || undefined, id: docId }]);
        if (!response.ok || !data.ok) {
          setResult(data.warning || `Failed to read ${file.name}`);
        }
      } catch {
        setIngested((prev) => [...prev, { filename: file.name, ok: false }]);
        setResult(`Couldn't reach the reader service for ${file.name}.`);
      }
    }
    setBusy(false);
    if (fileRef.current) fileRef.current.value = "";
  }

  async function saveText() {
    if (!text.trim()) return;
    setBusy(true);
    setResult("");
    setNotice("");
    const docId = `note-${Date.now().toString(36)}`;
    try {
      const response = await fetch(`${API}/api/v1/ingest/text`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          user_id: userId,
          document_id: docId,
          title: title.trim() || "Untitled note",
          text,
          source_type: "note",
        }),
      });
      const data = await response.json();
      if (response.ok && data.ok) {
        setIngested((prev) => [...prev, { filename: title.trim() || "Untitled note", ok: true, text, id: docId }]);
        setTitle("");
        setText("");
      } else {
        setResult("Could not save the note.");
      }
    } catch {
      setResult("Could not reach the reader service.");
    }
    setBusy(false);
  }

  return (
    <ModalShell
      open={open}
      onClose={onClose}
      title="Knowledge library"
      subtitle="Upload PDFs, images or notes — then just ask questions about them in chat."
      width={560}
    >
      {/* mode switch */}
      <div className="mb-4 flex gap-1 rounded-xl border p-1" style={{ borderColor: "var(--border)", background: "var(--surface-2)" }}>
        {(
          [
            ["upload", "Files"],
            ["text", "Paste notes"],
          ] as const
        ).map(([key, label]) => (
          <button
            key={key}
            onClick={() => setMode(key)}
            className="flex-1 rounded-lg py-1.5 text-[13px] font-medium transition-all"
            style={mode === key ? { background: "var(--surface-3)", color: "var(--text)" } : { color: "var(--text-dim)" }}
          >
            {label}
          </button>
        ))}
      </div>

      {mode === "upload" ? (
        <>
          <button
            onClick={() => fileRef.current?.click()}
            disabled={busy}
            className="flex w-full flex-col items-center justify-center gap-3 rounded-2xl border-2 border-dashed px-6 py-10 transition-colors hover:border-[rgba(224,129,88,0.5)] hover:bg-[var(--accent-softer)]"
            style={{ borderColor: "var(--border-strong)" }}
          >
            <span className="flex h-12 w-12 items-center justify-center rounded-2xl" style={{ background: "var(--accent-softer)", color: "var(--accent-text)" }}>
              <IconFile size={22} />
            </span>
            <span>
              <span className="block text-[14px] font-medium">{busy ? "Reading documents…" : "Drop or choose PDFs & images"}</span>
              <span className="mt-0.5 block text-[12.5px]" style={{ color: "var(--text-faint)" }}>
                Textbooks, papers, handwritten notes, screenshots
              </span>
            </span>
          </button>
          <input
            ref={fileRef}
            type="file"
            hidden
            multiple
            accept="application/pdf,image/*,.pdf,.png,.jpg,.jpeg,.webp"
            onChange={(e) => uploadFiles(e.target.files)}
          />
        </>
      ) : (
        <div className="space-y-3">
          <input
            value={title}
            onChange={(e) => setTitle(e.target.value)}
            placeholder="Note title (e.g. DBMS unit 3 summary)"
            className="h-11 w-full rounded-xl border px-3.5 text-[14px] outline-none transition-colors focus:border-[rgba(224,129,88,0.5)] placeholder:text-[var(--text-faint)]"
            style={{ borderColor: "var(--border)", background: "var(--surface-2)", color: "var(--text)" }}
          />
          <textarea
            rows={8}
            value={text}
            onChange={(e) => setText(e.target.value)}
            placeholder="Paste lecture notes, definitions, formulas…"
            className="w-full resize-none rounded-xl border px-3.5 py-3 text-[13.5px] outline-none transition-colors focus:border-[rgba(224,129,88,0.5)] placeholder:text-[var(--text-faint)]"
            style={{ borderColor: "var(--border)", background: "var(--surface-2)", color: "var(--text)" }}
          />
          <button
            onClick={saveText}
            disabled={busy || !text.trim()}
            className="h-10 w-full rounded-xl text-[13.5px] font-medium text-white transition-transform hover:-translate-y-px disabled:opacity-40"
            style={{ background: "var(--accent)" }}
          >
            {busy ? "Saving…" : "Save to library"}
          </button>
        </div>
      )}

      {result && (
        <p className="anim-scale-in mt-3 rounded-xl border px-3.5 py-2.5 text-[13px]" style={{ borderColor: "rgba(251,191,36,0.3)", background: "rgba(251,191,36,0.07)", color: "#fbbf24" }}>
          {result}
        </p>
      )}

      {notice && (
        <p className="anim-scale-in mt-3 flex items-center gap-2 rounded-xl px-3.5 py-2.5 text-[13px]" style={{ background: "var(--accent-softer)", color: "var(--accent-text)" }}>
          <IconCheck size={14} /> {notice}
        </p>
      )}

      {ingested.length > 0 && (
        <ul className="mt-4 space-y-1">
          {ingested.map((item, i) => {
            // Every row opens and deletes. Tapping the title expands the
            // full text inline; "Open" sends it to the canvas (Refine
            // lives there); "Delete" asks first, then deletes the saved
            // entry — it used to be a dead <li> with no controls at all.
            const key = item.id ?? `${item.filename}-${i}`;
            const openable = Boolean(item.ok && item.text && onOpenDocument);
            const expanded = expandedKey === key;
            const confirming = confirmDeleteKey === key;
            const deleting = deletingKey === key;
            return (
              <li key={key} className="anim-fade-up rounded-lg border px-3 py-2" style={{ borderColor: "var(--border)" }}>
                <div className="flex items-center gap-2.5 text-[13px]">
                  <span style={{ color: item.ok ? "var(--ok)" : "var(--err)" }}>{item.ok ? <IconCheck size={14} /> : <IconX size={14} />}</span>
                  <button
                    type="button"
                    onClick={() => setExpandedKey(expanded ? null : key)}
                    title={item.text ? (expanded ? "Hide full text" : "Show full text") : undefined}
                    disabled={!item.text}
                    className="min-w-0 flex-1 truncate text-left font-medium disabled:opacity-60"
                  >
                    {item.filename}
                  </button>
                  <span className="shrink-0 text-[11.5px]" style={{ color: item.ok ? "var(--ok)" : "var(--text-faint)" }}>
                    {item.ok ? (item.text ? (expanded ? "open" : "tap to read") : "indexed") : "failed"}
                  </span>
                  {openable && (
                    <button
                      type="button"
                      onClick={() => onOpenDocument!({ title: item.filename, text: item.text! })}
                      title="Open in workspace to refine"
                      className="shrink-0 rounded-lg px-2 py-1 text-[11.5px] font-medium"
                      style={{ background: "var(--surface-3)", color: "var(--accent-text)" }}
                    >
                      Open
                    </button>
                  )}
                  {item.ok && (
                    <button
                      type="button"
                      onClick={() => setConfirmDeleteKey(confirming ? null : key)}
                      disabled={deleting}
                      aria-label={`Delete ${item.filename}`}
                      title="Delete this entry"
                      className="shrink-0 rounded-lg px-2 py-1 text-[11.5px] font-medium disabled:opacity-40"
                      style={{ background: "var(--surface-3)", color: "var(--text-dim)" }}
                    >
                      Delete
                    </button>
                  )}
                </div>
                {expanded && item.text && (
                  <div
                    className="mt-2 max-h-48 overflow-y-auto rounded-lg border px-3 py-2 text-[12.5px] leading-relaxed whitespace-pre-wrap"
                    style={{ borderColor: "var(--border)", background: "var(--surface-2)", color: "var(--text-dim)" }}
                  >
                    {item.text}
                  </div>
                )}
                {confirming && (
                  <div className="mt-2 flex flex-wrap items-center gap-2 rounded-lg border px-3 py-2 text-[12.5px]" style={{ borderColor: "rgba(220,38,38,0.35)", background: "rgba(220,38,38,0.06)" }}>
                    <span className="min-w-0 flex-1" style={{ color: "var(--text)" }}>
                      Delete “{item.filename}” for good? This can&apos;t be undone.
                    </span>
                    <button
                      type="button"
                      onClick={() => void deleteEntry(item, key)}
                      disabled={deleting}
                      className="shrink-0 rounded-lg px-2.5 py-1 text-[11.5px] font-medium text-white disabled:opacity-40"
                      style={{ background: "#dc2626" }}
                    >
                      {deleting ? "Deleting…" : "Delete"}
                    </button>
                    <button
                      type="button"
                      onClick={() => setConfirmDeleteKey(null)}
                      className="shrink-0 rounded-lg px-2.5 py-1 text-[11.5px] font-medium"
                      style={{ background: "var(--surface-3)", color: "var(--text-dim)" }}
                    >
                      Keep it
                    </button>
                  </div>
                )}
              </li>
            );
          })}
        </ul>
      )}

      {ingested.some((i) => i.ok) && (
        <p className="mt-3 text-[12.5px]" style={{ color: "var(--accent-text)" }}>
          Ready — go back to chat and ask anything about these documents.
        </p>
      )}
    </ModalShell>
  );
}
