# Credon Distillation Dataset

Teacher-written training data for fine-tuning Qwen3-8B into Credon Alpha v1.
Distillation means the teacher (a large model) writes the examples and the
student (Qwen3-8B) learns Credon's voice, format and honesty from them.
No GPU is needed to build data. The training run itself happens later on
free Colab/Kaggle GPUs.

## Files

| File | What it is |
| --- | --- |
| `credon_distill_pilot.jsonl` | Pilot training set. 150 examples (batches 1–3 of the 500-example pilot). |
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

## Mix (pilot batches 1–3: 150)

| Category | Count | Share |
| --- | --- | --- |
| `concept` — DSA, DBMS, OS, CN, ML, maths, electronics, explained simply | 60 | 40% |
| `study_plan` — concrete day-by-day plans | 36 | 24% |
| `cited_research` — answers with real sources, including honest "I cannot verify" cases | 30 | 20% |
| `hinglish` — natural Roman-script Hinglish, never translated English | 24 | 16% |

Batch 2 (lines 51–100) added: computer networks (OSI, DNS, HTTP/HTTPS, subnetting, router vs switch), electronics (Ohm's law, transistor, AC/DC, logic gates, capacitor, diode), maths (derivative, integration, Bayes, matrices), more DSA/OS/ML (quicksort, BFS vs DFS, semaphores, bias-variance), and more "cannot verify" research cases (world population, next World Cup winner, exact star count).

Batch 3 (lines 101–150) added: more maths (probability, mean/median/mode, standard deviation, vectors, eigenvalues, permutations vs combinations, conditional probability), more CN (TCP three-way handshake, IPv4 vs IPv6, HTTP methods, MAC address, firewall), more electronics (op-amp, flip-flops, microcontroller vs microprocessor), more DSA (graphs, dynamic programming, Dijkstra, heap, greedy), more "cannot verify" research cases (Sensex next month, next IPL winner, exact grains of sand), and cited research with verified live sources (Burj Khalifa, Mariana Trench, Ada Lovelace, Tim Berners-Lee, UN membership, speed of sound, gold).

The eval file is now at the plan's 50 questions: 20 concepts, 10 study plans, 10 current facts, 5 Hinglish, 5 trick questions.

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

## Growing 150 to 500

- Batches 4–10: repeat in batches of 50 until 500. Keep the mix at 40/25/20/15.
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
