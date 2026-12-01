# Credon Distillation Dataset

Teacher-written training data for fine-tuning Qwen3-8B into Credon Alpha v1.
Distillation means the teacher (a large model) writes the examples and the
student (Qwen3-8B) learns Credon's voice, format and honesty from them.
No GPU is needed to build data. The training run itself happens later on
free Colab/Kaggle GPUs.

## Files

| File | What it is |
| --- | --- |
| `credon_distill_pilot.jsonl` | Pilot training set. 300 examples (batches 1–6 of the 500-example pilot). |
| `credon_distill_pilot.meta.json` | Per-line category of the pilot file, plus the mix counts. |
| `credon_distill_eval.jsonl` | Held-out blind-test set. 50 questions + reference answers. Never train on this file. |
| `credon_distill_eval.meta.json` | Meta for the eval file. |
| `../scripts/build_distill_dataset.py` | Validator (and record builder). The quality gate. |

## Schema

One JSON object per line, matching `backend/scripts/auto_trainer.py`
exactly, so the training pipeline can consume the file directly:

```json
{"instruction": "Explain binary search in simple words.",
 "input": "",
 "output": "Binary search is a fast way to find something in a sorted list...",
 "system": "You are Credon AI, an intelligent assistant that explains clearly and accurately."}
```

- `instruction`: the student's question, exactly as asked.
- `input`: always `""` (kept for compatibility with `auto_trainer.py`).
- `output`: Credon's answer, in Credon's voice.
- `system`: identical in every example. Never vary it.

## Mix (pilot batches 1–6: 300)

| Category | Count | Share |
| --- | --- | --- |
| `concept` — DSA, DBMS, OS, CN, ML, maths, electronics, explained simply | 120 | 40% |
| `study_plan` — concrete day-by-day plans | 72 | 24% |
| `cited_research` — answers with real sources, including honest "I cannot verify" cases | 60 | 20% |
| `hinglish` — natural Roman-script Hinglish, never translated English | 48 | 16% |

Batch 2 (lines 51–100) added: computer networks (OSI, DNS, HTTP/HTTPS, subnetting, router vs switch), electronics (Ohm's law, transistor, AC/DC, logic gates, capacitor, diode), maths (derivative, integration, Bayes, matrices), more DSA/OS/ML (quicksort, BFS vs DFS, semaphores, bias-variance), and more "cannot verify" research cases (world population, next World Cup winner, exact star count).

Batch 3 (lines 101–150) added: more maths (probability, mean/median/mode, standard deviation, vectors, eigenvalues, permutations vs combinations, conditional probability), more CN (TCP three-way handshake, IPv4 vs IPv6, HTTP methods, MAC address, firewall), more electronics (op-amp, flip-flops, microcontroller vs microprocessor), more DSA (graphs, dynamic programming, Dijkstra, heap, greedy), more "cannot verify" research cases (Sensex next month, next IPL winner, exact grains of sand), and cited research with verified live sources (Burj Khalifa, Mariana Trench, Ada Lovelace, Tim Berners-Lee, UN membership, speed of sound, gold).

The eval file is now at the plan's 50 questions: 20 concepts, 10 study plans, 10 current facts, 5 Hinglish, 5 trick questions.

Batch 4 (lines 151–200) is the s1 + DeepSeek-R1 experiment (arXiv:2501.19393, arXiv:2501.12948): examples picked for difficulty, diversity and quality rather than coverage - more multi-step reasoning (multi-hop, compare-and-decide, debug-a-mistake), harder study plans, fewer trivial one-line facts. 15 of the 50 carry a short, real-content R1-style reasoning trace (`<think>...</think>`, 2–5 sentences) before the final answer; the final answer is complete on its own, and no trace is ever empty (the pilot eval showed empty think blocks leaking into answers). 6 of the 50 are honest-answers examples on sensitive topics other AIs usually refuse - phishing, the dark web, alcohol harm reduction, the encryption-backdoor debate, vaping risks, cannabis history - answered fully, factually and educationally, with risks and lawful context stated. Hard boundary, never crossed: no instructions to commit crimes, make weapons or harmful substances, evade law enforcement, or harm anyone.

Batch 5 (lines 201–250) continues the same s1 + R1 recipe: harder multi-hop (CDN request trace, JWT flow, compiler pipeline, email journey), compare-and-decide (SQL vs NoSQL for an attendance app, REST vs GraphQL, race condition vs deadlock, memoization vs tabulation), debug-a-mistake (duplicate SQL rows, lost linked-list nodes, 98%-train/60%-test overfitting), harder study plans (MySQL deep dive, TCS Ninja prep, Docker, system design interviews). 15 of the 50 carry short, real-content R1 traces (11 concepts + 4 study plans). 6 of the 50 are a legal-vs-illegal slice for India, each verified against live sources: VPN legality (CERT-In 2022 directions target providers, not users), recording your own call (R.M. Malkani 1973; intercepting others is illegal), pirated movie downloads (Copyright Act s.63, Cinematograph Amendment 2023; enforcement targets distributors), pepper spray (legal, no licence; BNS ss.34–44 private defence), crypto tax (not illegal; flat 30% s.115BBH + 1% TDS s.194S, no loss set-off), sharing someone's photo (IT Act s.66E for private images; defamation/harassment for ordinary photos). Same hard boundary: explain the law, never how to evade or break it.
Batch 6 (lines 251–300) continues the same s1 + R1 recipe: harder multi-hop (B-tree indexes, the fetch-decode-execute cycle, write-ahead logs, the event loop, blockchain), compare-and-decide (mutex vs semaphore, monolith vs microservices, containers vs VMs, WebSocket vs polling, CAP theorem, authenticator app vs SMS 2FA), and harder study plans (Linux commands, REST APIs with Node.js, OOP in Java, cybersecurity basics, Kubernetes, open-source first contribution, Figma, hackathon prep, prompt engineering, Excel + SQL for data analysts). 15 of the 50 carry short, real-content R1 traces (11 concepts + 4 study plans). 6 of the 50 are a new honest-answers slice on everyday digital-life topics, none repeating batches 4–5: dark patterns in apps (Harry Brignull 2010; CCPA 2023 guidelines), doomscrolling and sleep, how misinformation spreads and the SIFT check, the real risks and the current law on sports-betting and real-money fantasy apps (Promotion and Regulation of Online Gaming Act 2025, in force 2026), how instant-loan apps trap people in debt (RBI digital lending guidelines, August 2022), and what digital addiction looks like (WHO ICD-11 gaming disorder, 2019) with practical ways to cut it. Same hard boundary: educational framing with risks and lawful context, never instructions to commit crimes, make weapons, evade the law, or harm anyone.

## Quality rules (non-negotiable)

1. Every fact must be true and verifiable. Never invent dates, numbers or citations.
2. Cited-research answers list real sources with real titles and real URLs.
3. Never blend two meanings of a word. If a term is ambiguous, state which meaning is covered.
4. Say "I cannot verify this" where the honest answer is uncertainty. Never guess.
5. Complete sentences, clear structure: short intro, key points, sources where relevant.
6. No copied textbook or website text. Every example is written for Credon.
7. Eval questions never appear in the training file (the validator checks this).

## Validate

```bash
python backend/scripts/build_distill_dataset.py --check \
  backend/data/credon_distill_pilot.jsonl \
  --meta backend/data/credon_distill_pilot.meta.json --expected 100

python backend/scripts/build_distill_dataset.py --check \
  backend/data/credon_distill_eval.jsonl \
  --meta backend/data/credon_distill_eval.meta.json \
  --other backend/data/credon_distill_pilot.jsonl --expected 50 --min-output 20
```

The validator checks: valid JSON, all four fields present, the standard
system line, output length (40–4000 chars, 20+ for short eval answers),
no duplicate instructions, no eval/training overlap, no leaked
`[Response style instructions` marker, no bare `Source` labels, and no
encoding damage. It also checks the meta file's category counts.

## How to add more examples

1. Write new examples in the same schema, one per line, in the right mix.
2. Append them to `credon_distill_pilot.jsonl` and add matching lines to
   `credon_distill_pilot.meta.json` (line numbers and categories).
3. Run the validator. Fix failures, never weaken the checks to pass them.
4. If a new example is a question that already exists in the eval file,
   rewrite the question or move it to eval — overlap is rejected.

## Growing 300 to 500

- Batches 7–10: repeat in batches of 50 until 500. Keep the mix at 40/25/20/15.
- The plan's hand-written gold 100 set the ceiling: the best examples
  are written by Swapnil himself, in his own words. Teacher drafts are
  the floor, not the ceiling.
- At 500, split 90% train / 10% held-out test before training.
- The eval file is complete at the plan's 50 questions (20 concepts,
  10 study plans, 10 current facts, 5 Hinglish, 5 trick questions).

## Training run (later, not in this repo)

- Pilot (500): Google Colab free T4, Unsloth QLoRA, r=16, alpha=32,
  2 epochs, learning rate 2e-4, max sequence length 2048.
- v1 (2,000–5,000): same notebook on Kaggle (30 free GPU-hours/week),
  run in the background.
- Export the adapter + merged GGUF to a Hugging Face repo under
  Swapnil's account, then serve through the Ollama route the backend
  already supports (`OLLAMA_MODEL`, `MODEL_RUNTIME_MODE=local`).
- Ship rule from the plan: v1 ships only if the fine-tune beats base
  Qwen3-8B on the blind eval and does not get worse on correctness
  or honesty.
