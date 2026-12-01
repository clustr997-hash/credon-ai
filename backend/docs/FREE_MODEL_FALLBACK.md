# Free model fallback — what Swapnil must do

## The problem (live, 1 Dec 2026)

- DeepSeek: key is valid, but balance is exhausted — `402 Insufficient Balance`.
  Every chat completion fails, so Credon falls back to web-search synthesis.
- Groq: key on Render is dead — `401`.
- OpenRouter / Gemini / Cerebras: no keys.

## What the code now does (no keys needed for this part)

When DeepSeek fails, Credon tries the next provider **before** any
fallback synthesis, in this order:

1. **DeepSeek** (primary) — `deepseek-reasoner` for chat, `deepseek-chat` for Agent
2. **Groq** (first fallback) — `openai/gpt-oss-20b`
3. **Gemini** (second fallback) — `gemini-2.5-flash`
4. Only then: Ollama / Brain / web synthesis / honest "couldn't verify" answer

A `401`/`402` fails fast to the next provider (no retry of the same one).
`/health/providers` now tests a real tiny generation for Groq and Gemini
too, so it reports honestly whether each fallback lane is alive.
Render logs show the route taken, e.g.
`[Credon] model served by groq:openai/gpt-oss-20b`.

## Steps — only Swapnil can do these (keys / top-up)

### Option A — Groq free key (recommended, do this first)

1. Go to **console.groq.com** and sign up / log in (no credit card needed).
2. **API Keys → Create API Key**, copy the key.
3. Render dashboard → **credon-ai-backend** → **Environment** → replace the
   dead `GROQ_API_KEY` with the new key → **Save** (Render redeploys).
4. Check `https://credon-ai-backend.onrender.com/health/providers`:
   `groq.ok` should be `true`.

Free limits: `openai/gpt-oss-20b` — 30 requests/min, 1,000 requests/day,
8,000 tokens/min, 200,000 tokens/day. (Also free: `openai/gpt-oss-120b`,
`qwen/qwen3-32b`, same limits.) Note: Llama chat models are **not** on the
Groq free tier any more — that is why the code now defaults to
`openai/gpt-oss-20b`. To use a different Groq model, set `GROQ_MODEL` in
Render env instead.

### Option B — Gemini free key (optional second fallback)

1. Go to **aistudio.google.com** → **Get API key** → create a key in a
   Google Cloud project (no credit card for the free tier).
2. Render dashboard → **credon-ai-backend** → **Environment** → add
   `GEMINI_API_KEY=<key>` → **Save** (Render redeploys).
3. Check `/health/providers`: `gemini.ok` should be `true`.

Free limits: `gemini-2.5-flash` is the workhorse. The free allowance is
small and has tightened through 2026 (latest reports ~5 requests/min /
~20 requests/day; older reports were higher) — limits vary by
project/account, check AI Studio. That is why Gemini is the **second**
fallback, not the first.

### Option C — top up DeepSeek instead (or as well)

1. Go to **platform.deepseek.com** → top up the balance on the account
   behind the current `DEEPSEEK_API_KEY`.
2. No code or Render change needed — DeepSeek is still the primary lane,
   and `/health/providers` will show `deepseek.ok: true` again.

## Notes

- No API key is stored in the repo. Keys live only in Render env vars.
- The user-facing behaviour is unchanged: still exactly one model,
  "Credon". Only the provider behind it changes when the primary fails.
