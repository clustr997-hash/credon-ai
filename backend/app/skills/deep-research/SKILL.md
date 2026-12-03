---
name: deep-research
description: Research a topic in depth across many sources and synthesise a cited answer, comparing what different sources say. Use when the user asks for a deep dive, a literature-style review, or a comparison across sources.
when_to_use: "research this in depth", "deep dive into this topic", "compare what multiple sources say", "deep research on this", "literature review"
inputs: a topic or question
outputs: cited synthesis with claim-by-claim sources + couldn't-verify list
route: POST /api/v1/agent/run (generic agent plan)
mode: agent
---
# Deep Research

1. Search broadly — several independent sources, not one page. Compare
   what they agree on and where they disagree, and say so.
2. Synthesise a structured answer: the conclusion first, then the evidence,
   with a source next to every non-obvious claim.
3. Anything that could not be confirmed goes in a "Couldn't verify" list —
   never stated as fact.
4. Go deeper than a single search: follow the key sources one step further
   when the first pass leaves the question half-answered.
5. Needs a working model to synthesise the report. If no model is live, say
   so honestly instead of faking a synthesis.
