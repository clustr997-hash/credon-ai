---
name: exam-prep
description: Turn notes or a PYQ paper into a 1-page cheat-sheet PDF, a 10-question quiz, and weak topics. Use when the user shares study material or asks to prepare for an exam.
when_to_use: notes/PYQ attached; "prepare me for the exam", "make a cheat-sheet", "quiz me", "exam prep for this topic"
inputs: notes text or an attached file (PDF/DOCX/TXT); subject (optional)
outputs: cheat-sheet PDF + quiz PDF + weak-topics list
route: POST /api/v1/agent/run (exam-prep plan)
mode: agent
---
# Exam Prep

Ground everything on the user's own notes or the attached paper first —
never invent syllabus topics. If no notes are attached, research the topic
and say which parts came from sources.

1. Read the notes / PYQ paper and pull out the real topics and question patterns.
2. Write a cheat-sheet: 8–12 key points, one page, definitions + formulas + the
   mistakes students make.
3. Write a 10-question quiz with answers, covering the weak spots, not just
   the easy facts.
4. Save both as PDF files in the workspace and list the weak topics to revise.
5. If the attached file has no readable text (scanned PDF), say so plainly
   instead of guessing its contents.
