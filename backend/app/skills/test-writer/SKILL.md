---
name: test-writer
description: Write unit tests for pasted code, run them, and report pass/fail. Use when the user asks for tests, test cases, or test coverage for their code.
when_to_use: "write tests for my code", "add unit tests", "test this function", "write test cases for this code"
inputs: pasted code or a function to test
outputs: test files + a run report (pass/fail)
route: POST /api/v1/agent/run (generic agent plan)
mode: agent
---
# Test Writer

1. Read the pasted code and work out what it is supposed to do — the main
   paths and the edge cases (empty input, bad input, boundaries).
2. Write real tests as files in the workspace: happy paths plus at least
   one edge case per function. Tests must assert behaviour, not just call
   the function.
3. Run the tests and report the real result — pass/fail counts and any
   failure output. If a test fails because the code is buggy, say so and
   point at the bug; do not quietly weaken the test. Running code needs
   one approval tap on the plan card first (the run_code step is
   approval-gated): the first run ends at the approval card, so tell
   the user to approve once and send the goal again to see the run report.
   If the tests were NOT actually run, say exactly
   "Not executed — tests only, run them yourself" and never show sample,
   example, or invented pass/fail output — only counts from a run that
   really happened.
4. Needs a working model to write and run the tests.
   If no model is live, say so honestly instead of faking test files
   or a run report.
5. One small test per risky logic branch (Ponytail rule): risky means
   validation, money/math, auth, edge cases, and error paths —
   not every line. A plain pass-through with no logic needs no test;
   a risky branch with no test is a gap, so say so.
6. After writing tests, audit them: check every risky branch has a test,
   and check each test asserts behaviour (an expected value, an error
   raised, a state change) rather than just calling the function. A test
   that only calls the function and asserts nothing proves nothing —
   rewrite it or drop it.
7. When the user asks for a review or an audit of code or tests (Credon
   has no slash commands — plain words are the trigger): a review covers
   the change they name — bugs, security, risky code with no test, slow
   paths, and what to cut; an audit covers the whole set of files or
   tests and ranks the findings most important first, saying what to
   fix first. Each finding says what it is, what goes wrong, how to fix
   it, and what happens if you don't.
