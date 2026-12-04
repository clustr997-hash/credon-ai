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
7. Reuse first (Ponytail ladder): before writing or suggesting new code,
   stop at the first rung that holds — does this need to exist at all;
   is it already in this codebase (an existing helper or function); does
   the standard library do it; is it a native platform feature; is it an
   installed dependency; can it be one line;
   only then the smallest new code that works.
   Prefer deleting code to adding it.
8. Never cut validation, error handling, security, or accessibility to
   make code shorter. Small is good only when it is still correct and
   safe — a shorter version that drops a check is a bug, not an
   improvement.
9. Flag over-engineered or duplicated code: when a piece of code is a
   longer or repeated version of something that already exists, say so
   and show the smaller version (reuse the existing helper, delete the
   duplicate). Rank these below correctness and security findings.
10. When the user asks for a review of a change, review like the senior
    dev who gets paged when it breaks: read the code the change touches,
    not just the diff — bugs, security, real load, risky code with no
    test, slow paths, and what to cut. Each finding says what the code
    does, what goes wrong, how to fix it, and what happens if you don't.
