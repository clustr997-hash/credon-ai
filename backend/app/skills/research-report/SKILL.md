---
name: research-report
description: Write a sourced report on a topic from live web sources, with a couldn't-verify list for claims that could not be confirmed. Use when the user asks for a report or what sources say about a topic.
when_to_use: "research this topic", "write a report on this", "what do sources say about this", "research report"
inputs: a topic or question
outputs: sourced report + couldn't-verify list
route: POST /api/v1/agent/run (generic agent plan)
mode: agent
---
# Research Report

1. Search live web sources for the topic — prefer primary sources, docs,
   and reputable reporting over aggregators.
2. Write a structured report: the answer first, then the evidence, with a
   source next to every non-obvious claim.
3. Anything that could not be confirmed from a source goes in a separate
   "Couldn't verify" list — never stated as fact, never dropped silently.
4. Keep it tight: if the user asked for a short report, give a short report.
5. Needs a working model to write the report. If no model is live, say so
   honestly instead of faking a report.
