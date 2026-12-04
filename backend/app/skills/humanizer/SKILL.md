---
name: humanizer
description: Rewrite AI-written text so it sounds like a person wrote it, without changing what it says. Use when the user asks to humanize text, remove AI slop, make writing sound less like AI, or rewrite a draft in a human voice.
when_to_use: "humanize this text", "make this sound human", "remove AI slop from this", "rewrite this so it sounds less like AI", "make this sound like a person wrote it"
inputs: pasted text or a file path
outputs: the rewritten text (same claims, plain phrasing) + a short list of the tells that were fixed
route: POST /api/v1/agent/run (generic agent plan)
mode: agent
---
# Humanizer

Rewrite AI-written text so it sounds like a person wrote it, without
changing what it says. Built on Wikipedia's "Signs of AI writing" — 26
named patterns, strongest first. It is NOT a detector-evader: detectors
still flag most of its output, and that is fine. The point is text a
human reader trusts, not text that fools a check.

Credon already runs the mechanical half of this automatically
(`humanize_answer` in `answer_validator.py`, wired into
`clean_final_answer` and the chat sanitizer): the safe regex rewrites
for the patterns below. This skill is the other half — the patterns
that need judgement, applied to text the user pastes or a file they
point at.

1. Read the text in full before editing, including a file it wrote
   earlier in the session. Never rewrite from a summary of it.
2. Find the tells, strongest first. The 26 patterns, grouped:

   A. Staging instead of stating
   - 1. Not X but Y — "It's not just X, it's Y", "This doesn't mean
     X. It means Y." State the point directly.
   - 2. One-line closers and dramatic fragments — "Let that sink
     in.", "That is the real win." after every section, "This shows
     the importance of…" after an example. Cut the closer that
     repeats or explains the example; merge fragments into a
     specific claim.
   - 3. Sayings that sound deep — "At its core, what matters is…",
     "X is the language of Y". Replace the saying with the specific
     claim.
   - 4. Staged run-up before the point — "Here's the thing.",
     "Honestly?", "The hard part is…". Remove the run-up and state
     the point; name what "the part" stands for.
   - 5. Arguing with no one — "This isn't mainly about…", "A
     tempting approach would be…". Remove the unraised objection or
     fake option; keep any real claim.

   B. Rhythm by rule
   - 6. Forced triads — "innovation, inspiration, and insights";
     three examples plus a lesson. Use the number of items the
     meaning needs.
   - 7. Repeated sentence openings — "She noted… She noted… She
     filed…". Merge the sentences or change the subject.
   - 8. Dashes as the universal connector — weak alone. Use
     periods, commas, colons, or parentheses; match a sample that
     uses dashes.
   - 9. Stacked qualifiers — weak alone. "could potentially
     possibly be argued". Keep only qualifiers the source supports.
   - 10. Hyphenated pairs everywhere — weak alone. Keep the hyphen
     before the noun or where the dictionary always uses one.
   - 11. Passive voice and missing subjects — weak alone. "No
     configuration file needed". Name the actor when that makes the
     action clearer.

   C. Inflation and borrowed authority
   - 12. Overused AI words — "delve… testament… landscape…
     showcasing". Use plain words.
   - 13. Inflated significance — "marking a pivotal moment",
     "Despite challenges… continues to thrive", "The future looks
     bright". Keep the fact and drop the significance; end on the
     last concrete fact.
   - 14. Vague connection or association — "associated with the
     leadership of", "in connection with". Name the relationship if
     you know it.
   - 15. Shallow -ing phrases — "symbolizing… reflecting…
     showcasing…". Keep only what the source supports.
   - 16. Sales language — "nestled within the breathtaking region".
     State what the thing is.
   - 17. Borrowed authority — "Experts believe…", "cited in NYT,
     BBC, FT, and The Hindu". Name a real source and what it said,
     or remove the claim or the list.
   - 18. Avoiding is, are, and has — "serves as… features…
     boasts". Use "is" and "has".

   D. Formatting by rule
   - 19. Bold as decoration — "**OKRs**, **KPIs**"; "**Performance:**
     Performance improved". Remove the bold; turn a labeled list
     into prose.
   - 20. Decorative headings — "Strategic Negotiations And
     Partnerships", "🚀 Launch Phase:", "The decision, on one
     screen". Sentence case; remove emojis and arrows; name what
     the section holds.
   - 21. Curly quotation marks — weak alone. `said “the project”`
     becomes `said "the project"`.

   E. Leftovers from the chat and the draft
   - 22. Chatbot residue — "Great question! … I hope this helps!".
     Remove the wrapper and keep the content.
   - 23. Knowledge-limit disclaimers and guesses — "While details
     are limited in available sources, it appears…". State what
     the source does not show, or cut the sentence.
   - 24. A heading repeated in the first sentence — "## Performance"
     + "Speed matters.". Let the heading do the work.
   - 25. Writing about the document instead of its subject — "This
     function was added to replace…", "compiled from…", "The table
     below compares…". Describe the subject; state a convention
     only when the reader cannot infer it.

   F. Writing for the wrong reader
   - 26. Re-explaining what the reader knows — a reply that walks
     the diagnosis and proves the plan works before the decision.
     Lead with the decision; leave the diagnosis and the proof for
     the ticket that follows.

3. Edit any of the first five on one sighting. A pattern marked
   "weak alone" only counts when other tells appear in the same
   passage — a careful writer may use any one of them on purpose.
4. Draft the rewrite, merging, splitting, or reordering sentences
   and paragraphs as needed, then check the draft against the
   patterns AND the original claims before writing the final
   version. Where the text is generic, add a specific detail you
   know to be true. Keep every claim the original made: never
   invent a fact, never drop one, never renumber a figure.
5. Edit only the prose. Leave code, data, frontmatter, tables,
   maths, citations, quoted text, and link targets alone. Personal
   writing keeps the writer's opinions and quirks; technical and
   reference prose stays neutral and plain. Informal human text,
   such as chat messages, rants, and angry reviews, is left alone
   unless two unrelated tells appear together — and keep the
   writer's anger at full strength.
6. If the user gave a writing sample, follow its rhythm, word
   choice, punctuation, and deliberate quirks, including dashes if
   the sample uses them.
7. Show the work: the rewritten text, then a short list of the
   tells that were fixed (strongest first), then any tell that
   survived the rewrite and why it stayed. If the text was already
   clean, say so and change nothing. If a section could not be
   covered, name it.
