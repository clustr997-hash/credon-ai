"use client";

import { useCallback, useEffect, useState } from "react";
import { MetaPage } from "@/components/meta-page";
import { resolveApiBase } from "@/lib/api";

/* Live status, read straight from the backend's own health endpoints.
 * Nothing here is hardcoded green: a provider only shows Operational when
 * /health/providers says ok:true for it. Configured-but-failing providers
 * show their real error (401 key rejected, 402 balance exhausted, …). */

type ProviderCheck = {
  configured: boolean;
  ok: boolean;
  http_status?: number;
  error?: string;
  /** Round 4.2: actionable fix + flag when a human env change is needed. */
  fix?: string;
  needs_env_change?: boolean;
};

type ProvidersResponse = {
  ready_providers?: number;
  checks?: Record<string, ProviderCheck>;
};

type Row = {
  label: string;
  group: string;
  state: "up" | "down" | "off" | "checking";
  note: string;
};

const GROUPS: { key: string; title: string; blurb: string }[] = [
  { key: "engine", title: "Credon engine", blurb: "The backend that answers, plans and runs agent jobs." },
  { key: "models", title: "Model providers", blurb: "The free-tier models Credon falls back through, in order. When all of these are down, Credon cannot generate fresh answers." },
  { key: "search", title: "Web search", blurb: "Live search used to check answers against real sources." },
  { key: "storage", title: "Storage", blurb: "Where signed-in chats and saved files live — chats need Firestore, saved notes use Supabase (Firestore as fallback). If both stores are down, the engine keeps chats and notes in its own on-disk store instead, so your work still saves — it just doesn't sync to other devices until a store is back, and a server restart can wipe it." },
];

const MODEL_ORDER = ["deepseek", "groq", "openrouter", "gemini", "cerebras", "ollama"];
const MODEL_LABELS: Record<string, string> = {
  deepseek: "DeepSeek",
  groq: "Groq",
  openrouter: "OpenRouter",
  gemini: "Gemini",
  cerebras: "Cerebras",
  ollama: "Ollama (local)",
};

function shortError(error?: string): string {
  if (!error) return "Check failed";
  const lower = error.toLowerCase();
  if (lower.includes("402") || lower.includes("insufficient balance")) return "402 — balance exhausted";
  if (lower.includes("401")) return "401 — key rejected";
  if (lower.includes("missing_api_key")) return "No API key configured";
  if (lower.includes("disabled_by_env")) return "Disabled";
  // Round 4.2: the backend now reports the REAL Firestore failure
  // (bad key, missing service-account file, …) after the prefix —
  // show it instead of the old flat "Could not start", which told
  // nobody what to fix. Same for the Supabase IPv6-only host: name
  // the cause and let the row's fix text carry the remedy.
  if (lower.includes("service_account_file_missing")) return "Service-account file missing on Render";
  if (lower.includes("client_init_failed")) {
    const detail = error.split(/client_init_failed:\s*/i)[1]?.trim() || error;
    return detail.length > 140 ? `${detail.slice(0, 140)}…` : detail;
  }
  if (lower.includes("failed to resolve host") || lower.includes("name or service not known"))
    return "Direct Supabase host is IPv6-only — needs the pooler URL";
  return error.length > 90 ? `${error.slice(0, 90)}…` : error;
}

export default function StatusPage() {
  const [rows, setRows] = useState<Row[]>([]);
  const [checkedAt, setCheckedAt] = useState("");
  const [loading, setLoading] = useState(true);

  const check = useCallback(async () => {
    setLoading(true);
    const base = resolveApiBase();
    const next: Row[] = [];
    let engineDown = false;

    // Engine: /health
    try {
      const controller = new AbortController();
      const timer = setTimeout(() => controller.abort(), 8000);
      const res = await fetch(`${base}/health`, { signal: controller.signal, cache: "no-store" });
      clearTimeout(timer);
      next.push({
        label: "Credon engine (backend)",
        group: "engine",
        state: res.ok ? "up" : "down",
        note: res.ok ? base : `Returned HTTP ${res.status}`,
      });
      if (!res.ok) engineDown = true;
    } catch {
      next.push({
        label: "Credon engine (backend)",
        group: "engine",
        state: "down",
        note: "Unreachable — the engine may be waking up (free tier cold-start takes up to a minute) or down",
      });
      engineDown = true;
    }

    // Providers: /health/providers
    try {
      const controller = new AbortController();
      const timer = setTimeout(() => controller.abort(), 10000);
      const res = await fetch(`${base}/health/providers`, { signal: controller.signal, cache: "no-store" });
      clearTimeout(timer);
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      const data = (await res.json()) as ProvidersResponse;
      const checks = data.checks ?? {};
      // The header count comes ONLY from the rows shown below. The
      // backend's ready_providers counts every ok check — search and
      // storage included — so printing it next to the model count read
      // as a contradiction ("1 of 6 responding (3 ready in total)").
      // If the backend ever needs its own total, it must count models
      // only; this page no longer mixes the two numbers.

      for (const key of MODEL_ORDER) {
        const c = checks[key];
        if (!c) continue;
        next.push({
          label: MODEL_LABELS[key] ?? key,
          group: "models",
          state: c.ok ? "up" : c.configured ? "down" : "off",
          note: c.ok ? "Generating answers" : shortError(c.error),
        });
      }
      for (const [key, label] of [["serper", "Serper"], ["langsearch", "LangSearch"]] as const) {
        const c = checks[key];
        if (!c) continue;
        next.push({
          label: `${label} (web search)`,
          group: "search",
          state: c.ok ? "up" : c.configured ? "down" : "off",
          note: c.ok ? "Search is working" : shortError(c.error),
        });
      }
      for (const [key, label] of [["firestore", "Firestore"], ["supabase", "Supabase"]] as const) {
        const c = checks[key];
        if (!c) continue;
        // A red DOWN here used to read as "nothing saves", while chats
        // and notes kept persisting fine — the engine falls back to its
        // own on-disk store when Firestore/Supabase is down (see
        // chat_store / knowledge_store local fallback). Say so on the
        // row itself instead of leaving the contradiction standing.
        // Round 4.2: also print the fix when the backend supplies one
        // (Supabase pooler URL) — the remedy is a human env change,
        // and the status page is where it should be readable.
        const down = !c.ok && c.configured;
        const baseNote = c.ok
          ? "Connected"
          : down && !engineDown
            ? `${shortError(c.error)} — chats and notes still save to the engine's on-disk store for now, so nothing is lost; sync across devices resumes when a store is back`
            : shortError(c.error);
        next.push({
          label,
          group: "storage",
          state: c.ok ? "up" : c.configured ? "down" : "off",
          note: c.fix && down ? `${baseNote} Fix: ${c.fix}` : baseNote,
        });
      }
    } catch {
      if (!engineDown) {
        next.push({
          label: "Provider checks",
          group: "models",
          state: "down",
          note: "Could not load /health/providers from the engine",
        });
      }
    }

    setRows(next);
    setCheckedAt(new Date().toLocaleTimeString());
    setLoading(false);
  }, []);

  useEffect(() => {
    void check();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const upModels = rows.filter((r) => r.group === "models" && r.state === "up").length;
  const modelRows = rows.filter((r) => r.group === "models");

  return (
    <MetaPage title="Status">
      {/* Static intro: prerendered, so a crawler (and a visitor on a slow
          connection) sees what this page is before the live check loads. */}
      <p className="mb-8 -mt-4 text-[15px] leading-relaxed text-stone-600">
        Live status of Credon, read straight from the backend&apos;s own health
        endpoints: whether the engine is up, which model providers are
        responding, whether web search works, and whether storage is
        connected. Nothing here is hardcoded green — a provider only shows as
        up when it actually answers.
      </p>
      {loading && rows.length === 0 ? (
        <p className="text-[15px] text-stone-500">Checking the live backend…</p>
      ) : (
        <>
          <div
            className="mb-8 rounded-2xl border px-5 py-4 text-[14.5px] leading-relaxed"
            style={{
              borderColor: upModels > 0 ? "rgba(5,150,105,0.25)" : "rgba(180,83,9,0.3)",
              background: upModels > 0 ? "rgba(5,150,105,0.06)" : "rgba(180,83,9,0.06)",
            }}
          >
            {upModels > 0 ? (
              <>
                <strong>Credon can answer right now.</strong> {upModels} of {modelRows.length}{" "}
                model provider{modelRows.length === 1 ? "" : "s"} responding.
              </>
            ) : (
              <>
                <strong>No model provider is responding right now.</strong> The engine is up but
                every model lane is down or unconfigured — usually a spent balance or a rejected
                key. Answers will fail or fall back until a provider is fixed. This is the honest
                state, not a glitch in this page.
              </>
            )}
          </div>

          {GROUPS.map((group) => {
            const groupRows = rows.filter((r) => r.group === group.key);
            if (groupRows.length === 0) return null;
            return (
              <section key={group.key} className="mb-8">
                <h2 className="!mt-0 text-xl font-semibold">{group.title}</h2>
                <p className="-mt-2 mb-4 text-[13.5px] text-stone-500">{group.blurb}</p>
                <div className="space-y-3">
                  {groupRows.map((row) => (
                    <div
                      key={row.label}
                      className="flex items-center gap-4 rounded-2xl border border-stone-900/[0.07] bg-white px-5 py-4 shadow-sm"
                    >
                      <span
                        className={`h-3 w-3 shrink-0 rounded-full ${
                          row.state === "checking"
                            ? "animate-pulse bg-stone-300"
                            : row.state === "up"
                              ? "bg-emerald-500"
                              : row.state === "down"
                                ? "bg-red-500"
                                : "bg-stone-300"
                        }`}
                      />
                      <div className="min-w-0 flex-1">
                        <p className="text-[15px] font-semibold">{row.label}</p>
                        <p className="truncate text-[13px] text-stone-500" title={row.note}>
                          {row.note}
                        </p>
                      </div>
                      <span
                        className="shrink-0 text-[12px] font-medium uppercase tracking-wider"
                        style={{
                          color:
                            row.state === "up" ? "#059669" : row.state === "down" ? "#dc2626" : "#78716c",
                        }}
                      >
                        {row.state === "up" ? "up" : row.state === "down" ? "down" : "off"}
                      </span>
                    </div>
                  ))}
                </div>
              </section>
            );
          })}

          <div className="mt-2 flex flex-wrap items-center gap-4">
            <button
              onClick={() => void check()}
              disabled={loading}
              className="rounded-xl bg-stone-900 px-5 py-2.5 text-[14px] font-medium text-white transition-transform hover:-translate-y-px disabled:opacity-40"
            >
              {loading ? "Checking…" : "Check again"}
            </button>
            {checkedAt && (
              <p role="status" className="text-[13px] text-stone-500">Last checked at {checkedAt} (your device time).</p>
            )}
          </div>
          <p className="mt-6 text-[13px] leading-relaxed text-stone-500">
            These numbers come straight from the backend&apos;s own health endpoints — this page
            never guesses. If a provider shows down, the fix is on the operator side (a key or a
            top-up), not something you can change from here. See the{" "}
            <a href="/changelog">changelog</a> for what shipped recently.
          </p>
        </>
      )}
    </MetaPage>
  );
}
