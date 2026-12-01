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
