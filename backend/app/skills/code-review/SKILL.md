---
name: code-review
description: Review pasted code for bugs, logic errors, and security issues, with concrete fixes for each finding. Use when the user asks to review, check, or debug their code.
when_to_use: "review my code", "find bugs in this code", "check this code for problems", "debug my code"
inputs: pasted code (+ language, optional)
outputs: bug list + security notes + concrete fixes
route: POST /api/v1/agent/run (generic agent plan)
mode: agent
---
# Code Review

1. Read the pasted code as given — review only, do not run it.
2. List real findings, each with the line or function, what is wrong, and a
   concrete fix. Rank by impact: correctness bugs first, then security,
   then readability.
3. Call out security issues (injection, secrets in code, unsafe input
   handling) separately from style nits.
4. If the code is fine, say so and name the one or two things worth
   improving — never invent bugs to fill a list.
5. Review only — the code was not run. Never include a sample run
   report, sample output, or pass/fail counts: there was no execution
   to report, and invented output reads as a real result.
6. Needs a working model to read the code. If no model is live, say so
   honestly instead of faking a review.
