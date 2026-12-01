---
name: build-tool
description: Build a small working tool or app from a description — code as files, run it, and report that it works. Use when the user asks to build, make, or code a small tool, app, or calculator.
when_to_use: "build me a tool", "make a small app", "build a calculator", "write a program that does this", "build a small tool"
inputs: a description of the tool to build
outputs: working code as files + a run report showing it works
route: POST /api/v1/agent/run (build-tool plan)
mode: agent
---
# Build a Small Tool

1. Read the description and pick the simplest thing that does the job —
   one small tool, not a framework.
2. Write the working code as files in the workspace.
3. Run it (or its tests) and record the real output in a short run report.
4. If it fails, fix it or say exactly what failed — never claim it works
   without running it.
5. Needs a working model to write and run the code. If no model is live,
   say so honestly instead of faking files or a run report.
