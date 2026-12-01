---
name: security-audit
description: Audit pasted code for security vulnerabilities with severity and fixes. Use when the user asks whether code is secure, wants a security audit, or asks to find vulnerabilities.
when_to_use: "security audit this code", "is this code secure", "find vulnerabilities in this code", "check this code for security issues"
inputs: pasted code (+ what it does, optional)
outputs: vulnerability list with severity + concrete fixes
route: POST /api/v1/agent/run (security-audit plan)
mode: agent
---
# Security Audit

1. Audit only — read the code, never exploit anything, never run attacks,
   and never use a finding against a live system.
2. List vulnerabilities with severity (high / medium / low): injection,
   auth/session flaws, secrets and keys in code, unsafe deserialisation,
   path traversal, weak crypto, and missing input validation.
3. Give a concrete fix for each finding, with corrected code where it helps.
4. Say plainly what the audit did NOT cover (no live system was tested).
5. Needs a working model to read the code. If no model is live, say so
   honestly instead of faking an audit.
