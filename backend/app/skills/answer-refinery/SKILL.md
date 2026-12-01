---
name: answer-refinery
description: Judge several pasted AI answers against the user's intent, critique each one, and build one best answer scored 0-1. Use when the user pastes answers from other AIs and asks which is best or to refine them.
when_to_use: "compare these AI answers", "which answer is best", "refine these answers", "judge these answers"
inputs: one question + the user's intent + 2-6 answers pasted from other AIs
outputs: critique of each answer + scores 0-1 vs the intent + one best answer
route: POST /api/v1/refinery/run
mode: refinery
---
# Answer Refinery

1. Take the question, the user's intent (what a good answer must deliver),
   and 2–6 pasted answers from other AIs.
2. Score each answer 0–1 against the intent (coverage, structure, evidence,
   length) and write a short critique: what is good, what is flawed, what is
   missing. Quote the answer's own words — never invent claims it didn't make.
3. Note real contradictions between answers (same claim, different values),
   not just repeated words.
4. Synthesise ONE best answer from the pasted answers only — no new facts.
   Score the synthesis too.
5. Works without a model: a rules judge scores by the same rubric and the
   response says so. With a model live, the model judges meaning more deeply.
