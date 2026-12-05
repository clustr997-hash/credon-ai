# Credon training notebooks

## Pilot run — `credon_qlora_pilot.ipynb`

Fine-tunes Qwen3-8B on Credon's first 50 distillation examples with Unsloth
QLoRA, on a free Colab T4 GPU. This is a **smoke test of the pipeline**
(data format, training recipe, save-to-Drive path) — 50 examples will not
produce a good model. The real pilot is 500 examples.

### How to run it

1. Open the notebook in Google Colab: upload
   `backend/notebooks/credon_qlora_pilot.ipynb` to
   [colab.research.google.com](https://colab.research.google.com) (File →
   Upload notebook), or open it from GitHub via Colab's GitHub tab.
2. Pick the GPU runtime: **Runtime → Change runtime type → Hardware
   accelerator → T4 GPU** (free tier). Run **Runtime → Run all** and watch
   the printed progress. Do not run cells by hand unless one fails.
3. When Colab asks to mount Google Drive, approve it — the adapter is
   saved to Drive so it survives the session.

### What to expect

- Total time roughly **30–60 minutes**: install ~5–10 min, model load
  ~3 min, training ~5–15 min (50 examples × 3 epochs), eval ~5–10 min.
- The training loss should fall across the 3 epochs. If it collapses to
  near zero in the first epoch, the data is being memorised — stop; that
  means more data or fewer epochs are needed.
- Outputs land in Google Drive under
  `MyDrive/credon-training/pilot-50/`:
  - `adapter/` — the LoRA adapter + tokenizer (~100–200 MB)
  - `eval_results.json` — the fine-tuned model's answers to all 20
    held-out eval questions, next to the reference answers
  - `train_summary.json` — examples trained, final loss, paths
- The last cell prints a short summary. That summary is the confirmation
  the run worked.

### If something goes wrong

- **"NO GPU" in Cell 1:** the runtime has no GPU attached. Runtime →
  Change runtime type → T4 GPU, then Run all again. Free Colab does not
  guarantee a GPU — if T4 is unavailable, wait and retry later, or use
  Kaggle (30 free GPU-hours/week, more reliable).
- **Session disconnects:** free Colab sessions can drop. Reconnect and
  Run all again from the top — training restarts from scratch. **This
  pilot has no checkpoint-resume wired in**, by design (50 examples
  retrain in minutes). For the 500-example run, add checkpoint saving
  before relying on long sessions.
- **Install (Cell 2/3) fails:** usually a transient pip or version
  conflict. Re-run Cell 2 once; if it still fails, read the error text —
  the pinned install is `unsloth[colab-new]` from GitHub plus
  `xformers trl peft accelerate bitsandbytes` with `--no-deps`, which is
  Unsloth's current documented Colab install.
- **Dataset download (Cell 5) fails:** the notebook fetches
  `credon_distill_pilot.jsonl` straight from GitHub raw. Check the file
  is still on `main` at
  `backend/data/credon_distill_pilot.jsonl`.

### After the pilot

1. Compare `eval_results.json` against the reference answers — is the
   fine-tuned model clearer and more Credon-like than the base model?
2. Grow the data to 500 (batches of 50, same mix), re-run with the same
   notebook pointed at the bigger file.
3. Export the adapter to GGUF (`q4_k_m`) for Ollama — the plan's next
   step — and serve it through the backend's existing Ollama route
   (`OLLAMA_MODEL`, `MODEL_RUNTIME_MODE=local`).

### What is deliberately NOT in this pilot

- Response-only loss masking (`train_on_responses_only`): the pilot
  trains on the full sequence for simplicity and robustness. Add it for
  the 500-example run.
- Checkpoint-resume: see above.
- Hugging Face upload: the adapter lives in Drive for now. Pushing to a
  Hub repo needs a write token — add it when the model is worth keeping.

## Base-model bake-off — `credon_base_bakeoff.ipynb`

Decides **which base model v1 fine-tunes on**, and whether test-time
compute helps. Inference only — no training in this notebook. It runs a
zero-shot baseline of 4 candidate base models on the 50 held-out eval
questions (same ChatML formatting as the pilot), then tests test-time
compute on Qwen3-8B (standard greedy vs best-of-5 majority vote vs
longer 512-token generation).

Candidates (repo ids verified live against the Hugging Face API on
2026-12-01, all HTTP 200):

| Model | Repo | Notes |
|---|---|---|
| Qwen3-8B (current base) | `Qwen/Qwen3-8B` | Qwen3 ChatML via Unsloth — identical to the pilot |
| Qwen3.5-9B | `Qwen/Qwen3.5-9B` | Vision-language model, text-only here; own template |
| Gemma 4 12B | `google/gemma-4-12B` | Unified multimodal, text-only here; **no chat template ships with the base model** — the notebook supplies Gemma's turn format |
| IBM Granite 4.2 8B | `ibm-granite/granite-4.2-8b` | Causal LM; own template |

All four load in 4-bit (NF4, bf16 compute) through transformers +
bitsandbytes — Unsloth ships no pre-quantized 4-bit weights for the
three newer models, so one uniform loader keeps the comparison fair.
Models run one at a time and are unloaded between runs, so a free
Colab T4 (16 GB) is enough.

### How to run it

Same steps as the pilot: upload the notebook to
[colab.research.google.com](https://colab.research.google.com), pick
**Runtime → Change runtime type → T4 GPU**, Run all, approve the Drive
mount. Total time roughly **60–90 minutes** (install ~5–10 min,
4 baselines ~5–8 min each, best-of-5 ~15–25 min, long generation
~5–8 min). Results are saved per model as each finishes, so a dropped
session loses nothing — re-run and finished models are skipped.

### How to read the results

Outputs land in Google Drive under `MyDrive/credon-training/bakeoff/`:
`bakeoff_results.json` (all scores + every answer), one
`baseline_<model>.json` per model, `ttc_qwen3_8b.json`. Scores are
token-overlap F1 against the reference — a rough automatic proxy, not
the truth (a correct answer in different words scores low). The real
verdict is reading the saved answers by hand, as the pilot did. A model
wins if it scores clearly higher **and** its answers read better. If
best-of-5 clearly helps (delta > ~0.05), consider adding it to serving
later — it costs 5× the inference compute.

### Kaggle variant — `credon_base_bakeoff_kaggle.ipynb`

Same notebook, adapted for Kaggle's free GPU (30 hrs/week, T4 x2, 12-hour
sessions) after Colab's free GPU quota refused a T4 twice on 2 Dec 2026.
The Colab version is untouched. Differences: `unsloth[kaggle-new]`
install, results to `/kaggle/working/credon-bakeoff/` (download from the
notebook Output tab), and — the important one — model weights download to
**scratch disk** (`/tmp/hf-cache`) and are **purged after each model**,
because Kaggle saves only 20 GB in `/kaggle/working` while one
full-precision download is 17–25 GB. A disk guard skips (explicitly, with
the reason recorded) any model that cannot fit. Kaggle settings before
running: Accelerator **GPU T4 x2**, Internet **ON** (needs a
phone-verified account); run with **Save & Run All**. Gemma 4 12B is a
gated repo — if its download fails with 401/403, add an `HF_TOKEN` Kaggle
Secret after accepting the Gemma licence on Hugging Face.

- Fine-tuning: the winner is chosen first, then v1 trains on 500
  examples with the pilot notebook's recipe.
- GPU-dependent steps are unverified: the notebook was dry-run validated
  only (nbformat valid, eval file loads, formatting/scoring helpers
  tested against the real eval file, all repo ids and URLs return 200).
  Model loading and generation run only on a Colab GPU.

## v1 training run — `credon_qlora_v1.ipynb`

Trains the real v1 model: the bake-off winner (default Qwen3-8B) on the
full 500-example distillation set, same QLoRA recipe as the pilot. Run
this **after the bake-off run finishes** — not at the same time on the
same free account — or run it on Kaggle instead (30 free GPU-hours/week,
more reliable than Colab's free tier).

### How to run it

Same steps as the pilot: upload the notebook to
[colab.research.google.com](https://colab.research.google.com), pick
**Runtime → Change runtime type → T4 GPU**, Run all, approve the Drive
mount. If the bake-off picked a different base model, set `BASE_MODEL`
in Cell 1 first (alternatives are listed there). Total time roughly
**45–90 minutes** (install ~5–10 min, model load ~3–5 min, training
~20–45 min, eval ~10–20 min).

### What changed vs the pilot

- 500 training examples (was 50); eval runs all 50 held-out questions
  (was 20).
- `BASE_MODEL` is a variable (default `Qwen/Qwen3-8B`). The two
  multimodal bake-off alternatives (Qwen3.5-9B, Gemma 4 12B) need a
  vision-model loader this notebook does not wire in — Cell 7 stops with
  a clear error if you pick one. Granite 4.2 8B is a causal LM but its
  Unsloth load is untested.
- Eval generation cap 512 tokens (was 200 — the pilot truncated long
  study plans); `<think>...</think>` blocks are stripped from eval
  outputs (the pilot leaked empty ones).
- Checkpoints every 50 steps (last 3 kept) in `credon-training/v1/
  checkpoint-*`; resume by setting `RESUME_FROM_CHECKPOINT` in Cell 1
  to a checkpoint path. The pilot had no checkpoint-resume.
- Recipe unchanged: 4-bit + LoRA r=16 alpha=32, 3 epochs, lr 2e-4,
  effective batch 8.

### Outputs

Google Drive under `MyDrive/credon-training/v1/`:

- `adapter/` — the LoRA adapter + tokenizer (~100–200 MB)
- `checkpoint-*/` — training checkpoints (last 3 kept)
- `eval_results.json` — the fine-tuned model's answers to all 50
  held-out questions, next to the references (plus a
  `had_think_block` flag per answer)
- `train_summary.json` — examples, epochs, final loss, base model,
  adapter path

### How to read the results

Compare `eval_results.json` against the references by hand, as the
pilot did (13/20 manual) — that reading is the real verdict, not any
automatic score. Then export the adapter to GGUF (`q4_k_m`) for
Ollama and serve it through the backend's existing Ollama route
(`OLLAMA_MODEL`, `MODEL_RUNTIME_MODE=local`).

### If something goes wrong

- **Session disconnects:** reconnect and Run all again — but set
  `RESUME_FROM_CHECKPOINT` in Cell 1 to the latest
  `checkpoint-*` path first, so training resumes instead of
  restarting.
- **Cell 7 stops with the multimodal error:** the bake-off picked
  Qwen3.5-9B or Gemma 4 12B. Either switch `BASE_MODEL` back to
  `Qwen/Qwen3-8B` (or Granite, untested) or wait for a v1.1 with a
  vision-model loader.
- **"NO GPU" / install / dataset failures:** same as the pilot — see
  above.

### What is deliberately NOT in v1

- Response-only loss masking: the recipe is kept identical to the
  pilot's proven run. It is a candidate for v1.1, not a v1 change.
- Hugging Face upload: the adapter lives in Drive for now.
- GPU-dependent steps are unverified: the notebook was dry-run
  validated only (nbformat valid, dataset loads 500 lines, formatting
  matches the pilot, all URLs return 200). Model loading, training,
  and eval run only on a Colab GPU.

### Kaggle variant — `credon_qlora_v1_kaggle.ipynb`

Same v1 run, adapted for Kaggle's free GPU (30 hrs/week, T4 x2,
12-hour sessions) after Colab's free GPU quota refused a T4 twice on
2 Dec 2026. The Colab version is untouched. Base model is the
bake-off winner, **Granite 4.2 8B** (`ibm-granite/granite-4.2-8b`,
mean F1 0.353) — Granite only, with a clear error for anything else.
Loader is plain transformers + PEFT, no Unsloth: Unsloth's Granite
path is disabled and its patcher assumes tied weights, which is
false for Granite 4.2. Differences from the Colab version: outputs
to `/kaggle/working/credon-v1/` (download from the notebook Output
tab), model weights download to scratch disk (`/tmp/hf-cache`, with
a hard stop if under 20 GB free — training cannot proceed without
the model), per-device batch 1 × grad-accum 8 (safer on the 15 GB
T4), and re-run guards so a finished adapter is re-used for eval
and a finished eval is re-used instead of regenerating. Kaggle
settings before running: Accelerator **GPU T4 x2**, Internet **ON**
(phone-verified account — Shinde090907); run with **Save & Run
All**. Total time roughly **60–120 minutes** (~2 hrs of the 30
hrs/week quota). A plain `.py` script version
(`credon_qlora_v1_kaggle.py`, same cells in order) ships alongside
as a fallback if the GitHub-raw import ever fails. GPU steps are
untested until this run — dry-run validated only, as for the Colab
version.

**Version 2 failed (4 Dec 2026, 01:18 IST, 3m 40s in):** Cell 8 died
creating the SFTTrainer — `ValueError: SFTTrainer does not support
nn.DataParallel` — because Kaggle's T4 x2 exposes 2 GPUs. Fixed in
the notebook: Cell 1 sets `CUDA_VISIBLE_DEVICES=0` before torch is
imported (training sees exactly one GPU), Cell 8 asserts one visible
GPU before creating the trainer, and Cell 3 asserts the pinned
`trl==1.19.0` / `transformers==5.25.1` actually installed — Version 2
had silently run on Kaggle's pre-installed trl 0.27.1 +
transformers 4.57.3 because the install cell hid its failure behind
`%%capture`. Same single-GPU guard was added to the Colab notebook,
whose train cell was also migrated to the TRL 1.x API.

**Version 3 failed (4 Dec 2026, 18:49 IST, 3m 53s in):** the single-GPU fix worked (no DataParallel error, 500 examples loaded, model loaded 4-bit NF4 bf16, 189 steps planned) — but Cell 8 died on the first training step: `NotImplementedError: '_amp_foreach_non_finite_check_and_unscale_cuda' not implemented for 'BFloat16'`. Root cause: the model is bf16 (Cell 6: BNB compute dtype bf16 + `torch_dtype` bf16) while the training flags were fp16 (the old capability check picked fp16 on the T4) — fp16 builds a GradScaler, and GradScaler cannot unscale bf16 gradients. Fixed in the notebook: Cell 8 now trains pure bf16 (bf16=True, fp16=False) with the flags derived from the BNB compute dtype in Cell 6, printed and asserted before training starts, so model dtype and AMP flags can never drift apart again. Same guard added to the Colab notebook (its flags were already consistent with Unsloth's auto dtype, so only the print was added there).

**Version 4 failed (4 Dec 2026, 20:47 IST, 3m 46s in):** the pure-bf16 fix was correct for the GradScaler crash — no GradScaler error this time — but Cell 8 died on the first training step anyway: `RuntimeError: gemm input type at::BFloat16 and output type float is only supported for CUDA devices with compute capability 8.0 or higher`. The T4 is compute capability 7.5: it can run bf16 inference (the bake-off did), but the bf16→float GEMM in training needs Ampere (8.0+). Fixed in the notebook: Cell 6 now loads the model in fp16 (`bnb_4bit_compute_dtype=torch.float16`, `torch_dtype=torch.float16`) — the pilot-proven T4 recipe — and the AMP guard derives fp16=True/bf16=False from that dtype, so GradScaler is back and correct for fp16. The Colab notebook needs no dtype change: Unsloth's `dtype=None` auto-select already picks fp16 on a T4 (verified against Unsloth's source — the check is compute capability ≥ 8), so it was already training fp16 there; only a comment recording the Version 4 lesson was added.

**Version 5 failed (4 Dec 2026, 23:47 IST, 3m 49s in):** the pure-fp16 fix was verified in the editor before running (fp16 model load, AMP guard deriving fp16=True/bf16=False, pinned trl 1.19.0 + transformers 5.25.1 confirmed by Cell 3, 500 examples, 189 steps planned) — but Cell 8 died on the first training step anyway with the SAME error as Version 3: `NotImplementedError: '_amp_foreach_non_finite_check_and_unscale_cuda' not implemented for 'BFloat16'`. Root cause (certain, reproduced on CPU with the pinned stack): TRL 1.19's `SFTTrainer` unconditionally casts every trainable adapter param to bf16 for quantized models (`trl/trainer/sft_trainer.py`: "When using QLoRA, the PEFT adapter weights are converted to bf16"), ignoring both the fp16 flags and the fp16 model load. With fp16=True, Accelerate creates a GradScaler, which cannot unscale bf16 gradients. The AMP guard only checked the REQUESTED compute dtype (the BNB config), not the result — that was the hole. The "dataset formatted (2 rows)" flag from the watch was a misread: Cell 5 asserts 500 examples and the 189 planned steps are ceil(500/8)x3, so the training set was the full 500. Fixed in the notebook: Cell 8 now re-casts the trainable params to the AMP target dtype (fp16 on a T4) immediately after creating the trainer — the optimizer is built inside `trainer.train()`, so it sees the corrected dtypes — and asserts the real trainable dtypes instead of trusting the config. Same fix added to the Colab notebook, which also trains through TRL's `SFTTrainer` on a 4-bit Unsloth model. The 50-example pilot trained fine in fp16 because its older TRL (installed via Unsloth on 1 Dec) predates this cast.
