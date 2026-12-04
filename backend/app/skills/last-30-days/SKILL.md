---
name: last-30-days
description: Search what real people are saying right now — Reddit threads, Hacker News, GitHub, arXiv papers and Polymarket odds from the last 30 days, ranked by real engagement. Use when the user asks what people are saying now, latest opinions or discussion, what is trending, or market sentiment.
when_to_use: "what are people saying about", "what's trending in", "latest discussion on", "what's the latest on", "market sentiment on", "what do people think of"
inputs: a topic or question (e.g. "AI agents", "OpenClaw vs Hermes")
outputs: one brief — conclusion first, what sources agree/disagree on, couldn't-verify list, every claim next to its source
route: POST /api/v1/social-search
mode: agent
---
# Last 30 Days

1. Call POST /api/v1/social-search with {"query": "<the topic>", "limit": 20}.
   It searches Reddit, Hacker News, GitHub, arXiv and Polymarket in
   parallel and returns one list ranked by real engagement
   (upvotes/comments, points, stars, dollars on the line).
2. Synthesise ONE brief from the returned items only — never from
   memory, never from a general web search. Shape it like the Answer
   Refinery: conclusion first, then what the sources agree on, then
   where they disagree, then a couldn't-verify list for anything the
   user asked that no returned item actually covers.
3. Put the source next to every claim ("r/ClaudeCode, 569 upvotes",
   "Polymarket 91%", "GitHub 351K stars"). Engagement numbers are the
   evidence — quote them, don't round them into vague words.
4. If `skipped` names a source, say so in one line ("Reddit was
   unreachable, so this brief has no Reddit signal") and carry on
   with what came back. If `items` is empty, say so plainly — do not
   fill the gap with a general-knowledge answer.
5. Honest limit: only five keyless sources are covered — Reddit,
   Hacker News, GitHub, arXiv, Polymarket. X, YouTube and TikTok are
   NOT searched: they need the user's own keys or browser sessions,
   and Credon never captures sessions or logins. Say that when the
   user asks why a platform is missing.
