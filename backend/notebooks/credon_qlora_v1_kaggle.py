# Credon QLoRA v1 — 500 examples, Granite 4.2 8B (Kaggle version)
# Converted from credon_qlora_v1_kaggle.ipynb — same cells, in order.
# Paste into Kaggle: New Notebook > File > Import Notebook > Code tab.

# --- cell 0 (markdown) ---
# # Credon QLoRA v1 — 500 examples (Kaggle version)
#
# Fine-tune the bake-off winner, **Granite 4.2 8B** (`ibm-granite/granite-4.2-8b`, mean F1 0.353 — the best of the four bake-off candidates), on Credon's full 500-example distillation set with plain transformers + PEFT QLoRA, on a free Kaggle T4 GPU. This is the real v1 model — the pilot (50 examples) proved the pipeline; this run trains on all 500.
#
# This is the **Kaggle** variant of `credon_qlora_v1.ipynb` (the Colab version). Same 500 examples, same 50 eval questions, same recipe (4-bit + LoRA r=16 alpha=32, 3 epochs, lr 2e-4, effective batch 8) — only the environment changes: results go to `/kaggle/working/credon-v1/` (download from the notebook's **Output** tab), model weights download to scratch disk (`/tmp/hf-cache`), and there is no mounted cloud folder — everything lives in `/kaggle/working`.
#
# **Loader decision — plain transformers + PEFT, NO Unsloth for Granite.** Unsloth's optimised Granite path is disabled in current main (its loader dispatches only llama/mistral/gemma/gemma2/qwen2/qwen3), and its patcher assumes tied weights (`lm_head == embed_tokens`), which is FALSE for Granite 4.2 (`tie_word_embeddings: false`, separate `lm_head`) — forcing it would silently discard the real `lm_head`. Granite 4.2 8B is a plain dense transformer (native `GraniteForCausalLM` in transformers >= 4.57, no remote code needed), so the standard bitsandbytes + PEFT path below is the correct one. LoRA targets are the same list as the Colab v1 notebook: `q_proj, k_proj, v_proj, o_proj, gate_proj, up_proj, down_proj`.
#
# **Kaggle settings (set before running):** Settings panel → Accelerator **GPU T4 x2**, Internet **ON** (needs a phone-verified Kaggle account — Kaggle asks for phone verification before enabling internet/GPU). Run with **Save & Run All** (runs as its own session, no idle timeout) rather than running cells by hand. Tested account: **Shinde090907** (phone-verified). The notebook itself hides the second T4 (Cell 1 sets `CUDA_VISIBLE_DEVICES=0`) — TRL's SFTTrainer refuses DataParallel, so training must see exactly one GPU (Version 2 died on this, 4 Dec 2026).
#
# **Time:** roughly **60–120 minutes** total (install ~5–10 min, model load ~3–5 min, training ~30–60 min, eval ~10–20 min) — inside Kaggle's 12-hour session limit. That is ~2 hours of the 30 hrs/week free GPU quota.
#
# **Outputs:** `/kaggle/working/credon-v1/` — `adapter/` (LoRA adapter + tokenizer), `checkpoint-*/` (last 3 kept), `eval_results.json` (all 50 eval answers), `train_summary.json`. Download them from the notebook Output tab when the run finishes.
#
# **Honest note:** the GPU steps in this notebook (model load, training, eval) are **untested until this run** — they were dry-run validated only (nbformat valid, dataset loads 500 lines, formatting matches the Colab notebook, all URLs return 200, token lengths over all 500 examples max 722, well under the 2048 limit). If a cell fails, read its last printed line — it says what went wrong.
#
# **Re-run safety:** if a session drops, just Run All again — a finished adapter is re-used for eval instead of retraining, a finished eval is re-used instead of regenerating, and training can resume from a checkpoint via `RESUME_FROM_CHECKPOINT` in Cell 1. Finished work is never lost.

# --- cell 1 (code) ---
# === Cell 1: v1 config (Kaggle) — change these, then Run all ===
import os, shutil, subprocess, sys
# SINGLE GPU ONLY — Kaggle T4 x2 exposes 2 GPUs, and TRL's SFTTrainer REFUSES
# nn.DataParallel (ValueError at trainer creation — Version 2 died on this,
# 4 Dec 2026 ~01:18 IST, before any training step). Hiding the second GPU here,
# BEFORE torch is imported in the env check below, makes torch see exactly 1
# device, so Trainer never wraps the model in DataParallel. nvidia-smi still
# shows 2 GPUs (it ignores this variable); only torch honours it.
# Never remove this line.
os.environ["CUDA_VISIBLE_DEVICES"] = "0"
# Kaggle: point the Hugging Face cache at SCRATCH disk (/tmp), not /kaggle/working.
# /kaggle/working is the 20 GB saved-output area — a single full-precision model
# download (~17 GB for Granite 4.2 8B) would nearly fill it. /tmp is wiped when
# the session ends, which is fine: only the small outputs in /kaggle/working
# (adapter, checkpoints, eval results) need to survive.
# Must be set BEFORE any huggingface_hub import (Cell 3 imports transformers).
os.environ["HF_HOME"] = "/tmp/hf-cache"
os.makedirs("/tmp/hf-cache", exist_ok=True)

# BASE_MODEL: the bake-off winner (3 Dec 2026, mean F1 0.353). Granite only —
# this notebook has no loader for any other model; change it and Cell 6 stops
# with a clear error instead of failing halfway.
BASE_MODEL = "ibm-granite/granite-4.2-8b"
NUM_EPOCHS = 3
LEARNING_RATE = 2e-4
LORA_R = 16
LORA_ALPHA = 32
EVAL_MAX_NEW_TOKENS = 512  # pilot used 200 and truncated long study plans — v1 uses 512
RESUME_FROM_CHECKPOINT = None  # e.g. "/kaggle/working/credon-v1/checkpoint-100" to resume
SAVE_STEPS = 50
SAVE_TOTAL_LIMIT = 3
OUT_DIR = "/kaggle/working/credon-v1"
EXPECTED_EXAMPLES = 500
EXPECTED_EVAL = 50
MAX_SEQ_LENGTH = 2048
# Disk guard threshold: the ~17 GB Granite download needs this much free scratch.
MIN_SCRATCH_GB = 20
print("v1 config (Kaggle):")
print("  BASE_MODEL:", BASE_MODEL)
print("  epochs:", NUM_EPOCHS, "| lr:", LEARNING_RATE, "| LoRA r/alpha:", LORA_R, "/", LORA_ALPHA)
print("  eval cap:", EVAL_MAX_NEW_TOKENS, "tokens | checkpoints every", SAVE_STEPS, "steps (keep", SAVE_TOTAL_LIMIT, ")")
print("  output:", OUT_DIR)
print("  HF cache (scratch):", os.environ["HF_HOME"])

print("=== Cell 1: environment check ===")
try:
    print(subprocess.run(["nvidia-smi", "--query-gpu=name,memory.total", "--format=csv"], capture_output=True, text=True, timeout=30).stdout)
except Exception as e:
    print("nvidia-smi failed:", e)
print(subprocess.run(["df", "-h", "/tmp", "/kaggle/working"], capture_output=True, text=True, timeout=30).stdout)
print("Scratch disk free (GB):", round(shutil.disk_usage("/tmp").free / 1e9, 1))
print("Saved-output disk free (GB):", round(shutil.disk_usage("/kaggle/working").free / 1e9, 1))
import torch
print("Python:", sys.version.split()[0])
print("torch:", torch.__version__, "| CUDA:", torch.version.cuda)
print("CUDA available:", torch.cuda.is_available())
if torch.cuda.is_available():
    print("GPU:", torch.cuda.get_device_name(0))
    print("GPU memory (GB):", round(torch.cuda.get_device_properties(0).total_memory / 1e9, 1))
    print("Visible GPUs to torch:", torch.cuda.device_count(), "(CUDA_VISIBLE_DEVICES=0 hides the 2nd T4 — the trainer must see exactly 1)")
assert torch.cuda.is_available(), "NO GPU — in Kaggle, open Settings (right panel) > Accelerator > GPU T4 x2, then run again."
assert torch.cuda.device_count() == 1, f"Expected exactly 1 visible GPU, got {torch.cuda.device_count()} — SFTTrainer refuses DataParallel on 2 GPUs; check Cell 1 sets CUDA_VISIBLE_DEVICES=0 before torch is imported."
print("OK: GPU present.")

# --- cell 2 (code) ---
# No %%capture on this cell, on purpose: if this install fails, its error must
# be VISIBLE in the log. Version 2 (4 Dec 2026) ran on Kaggle's pre-installed
# trl 0.27.1 + transformers 4.57.3 because a failed install was hidden by
# %%capture (`!` never raises) — Cell 3 below asserts the pins and stops the
# run if they did not apply.
# NOTE: no Unsloth install here, on purpose. Unsloth's optimised Granite path is
# disabled in current main and its patcher assumes tied weights, which is false
# for Granite 4.2 (separate lm_head) — see the intro cell. Plain transformers +
# PEFT is the loader for this notebook, so only those packages are installed.
# jinja2 is required: apply_chat_template renders the shipped chat template.
# trl + transformers are PINNED: the unpinned install pulled TRL 1.x + transformers 5.x,
# whose SFTConfig/SFTTrainer APIs dropped warmup_ratio, tokenizer=, max_seq_length —
# the Cell 8 call below is written for exactly this combo (verified 3 Dec 2026).
!pip install trl==1.19.0 transformers==5.25.1 peft accelerate bitsandbytes datasets jinja2
!pip show trl transformers datasets | grep -E "^(Name|Version):"

# --- cell 3 (code) ---
print("=== Cell 3: import check ===")
import trl, peft, accelerate, bitsandbytes, datasets, transformers, jinja2
print("trl:", trl.__version__)
print("peft:", peft.__version__)
print("accelerate:", accelerate.__version__)
print("bitsandbytes:", bitsandbytes.__version__)
print("datasets:", datasets.__version__)
print("transformers:", transformers.__version__)
print("jinja2:", jinja2.__version__)
print("OK: all imports work. If this cell failed, the install in Cell 2 did not complete — re-run Cell 2 and read its error.")
# FAIL FAST on the pins: the pinned versions must be what actually runs. If
# Cell 2's install failed (e.g. a package-mirror lag), Kaggle's pre-installed
# trl 0.27.1 + transformers 4.57.3 would silently take over — stop here instead
# of breaking halfway through training. Re-run Cell 2 and read its error.
assert trl.__version__ == "1.19.0", f"trl is {trl.__version__}, expected 1.19.0 — Cell 2's install did not apply; re-run Cell 2 and read its error."
assert transformers.__version__ == "5.25.1", f"transformers is {transformers.__version__}, expected 5.25.1 — Cell 2's install did not apply; re-run Cell 2 and read its error."
print("OK: pinned versions confirmed (trl 1.19.0, transformers 5.25.1).")

# --- cell 4 (code) ---
print("=== Cell 4: Kaggle paths ===")
import os
# Saved outputs live in /kaggle/working (20 GB cap, auto-saved with the notebook).
# Adapter + checkpoints + eval results are small (a few hundred MB) — they fit easily.
# Model weights NEVER go here; they download to the /tmp scratch cache (Cell 1).
os.makedirs(OUT_DIR, exist_ok=True)
ADAPTER_DIR = os.path.join(OUT_DIR, "adapter")
print("Output dir:", OUT_DIR)
print("Adapter dir:", ADAPTER_DIR)
print("HF cache dir (scratch):", os.environ.get("HF_HOME"))
print("OK: Kaggle paths ready. Outputs are saved here so they survive as notebook output.")

# --- cell 5 (code) ---
print("=== Cell 5: fetch + validate dataset (500 examples) ===")
import json, urllib.request
PILOT_URL = "https://raw.githubusercontent.com/clustr997-hash/credon-ai/main/backend/data/credon_distill_pilot.jsonl"
META_URL = "https://raw.githubusercontent.com/clustr997-hash/credon-ai/main/backend/data/credon_distill_pilot.meta.json"
LOCAL = "/kaggle/working/credon_distill_pilot.jsonl"
try:
    urllib.request.urlretrieve(PILOT_URL, LOCAL)
except Exception as e:
    raise RuntimeError(f"FAILED to download dataset from GitHub raw: {e}. Check the URL and internet access.")
rows = [json.loads(l) for l in open(LOCAL, encoding="utf-8") if l.strip()]
print(f"Loaded {len(rows)} examples from {PILOT_URL}")
assert len(rows) == EXPECTED_EXAMPLES, f"Expected {EXPECTED_EXAMPLES} examples, got {len(rows)} — the dataset file on GitHub changed; check backend/data/credon_distill_pilot.jsonl before training."
for i, r in enumerate(rows):
    for field in ("instruction", "input", "output", "system"):
        assert field in r, f"line {i+1}: missing field '{field}'"
    assert r["instruction"].strip() and r["output"].strip(), f"line {i+1}: empty instruction/output"
    assert "[Response style instructions" not in r["output"], f"line {i+1}: leaked style marker"
print("Schema OK: every example has instruction/input/output/system, no leaked markers.")
try:
    meta = json.loads(urllib.request.urlopen(META_URL, timeout=30).read().decode("utf-8"))
    print("Meta:", meta)
except Exception as e:
    print("Meta file not fetched (non-fatal):", e)
from datasets import load_dataset
ds = load_dataset("json", data_files=LOCAL, split="train")
print(ds)
print("OK: dataset ready.")

# --- cell 6 (code) ---
print("=== Cell 6: load base model (4-bit, plain transformers + PEFT) ===")
import torch
from transformers import AutoModelForCausalLM, AutoTokenizer, BitsAndBytesConfig
from peft import LoraConfig, prepare_model_for_kbit_training
# Granite only. The multimodal bake-off checkpoints need a vision-model loader
# this text-only notebook does not wire in, and no other causal-LM loader is
# validated here — anything else stops with a clear error, not a halfway failure.
assert BASE_MODEL == "ibm-granite/granite-4.2-8b", (
    f"BASE_MODEL {BASE_MODEL!r} is not supported by this notebook — it trains "
    "Granite 4.2 8B only (the bake-off winner). Do not change BASE_MODEL without "
    "adapting the loader first."
)
# Disk guard: the ~17 GB full-precision Granite download cannot proceed without
# room on scratch disk. Training cannot happen without the model, so this is a
# hard stop with a clear error — never a silent skip.
_free_gb = shutil.disk_usage("/tmp").free / 1e9
print(f"Scratch disk free: {_free_gb:.1f} GB (need >= {MIN_SCRATCH_GB} GB for the ~17 GB Granite download)")
if _free_gb < MIN_SCRATCH_GB:
    raise RuntimeError(
        f"NOT ENOUGH SCRATCH DISK: only {_free_gb:.1f} GB free on /tmp, need >= {MIN_SCRATCH_GB} GB "
        "to download ibm-granite/granite-4.2-8b (~17 GB). Free space or restart the session, then re-run."
    )
BNB = BitsAndBytesConfig(
    load_in_4bit=True,
    bnb_4bit_quant_type="nf4",
    bnb_4bit_compute_dtype=torch.float16,
    bnb_4bit_use_double_quant=True,
)
tokenizer = AutoTokenizer.from_pretrained(BASE_MODEL)
# Granite ships its own chat template (chat_template.jinja in the repo);
# AutoTokenizer picks it up. Pad == eos == 100257 for this tokenizer.
assert tokenizer.chat_template is not None, f"{BASE_MODEL} ships no chat template — add one before training."
if tokenizer.pad_token is None:
    tokenizer.pad_token = tokenizer.eos_token
print("Chat template: the tokenizer's own shipped template (left as-is).")
print("Pad token:", tokenizer.pad_token, "| eos token:", tokenizer.eos_token)
# device_map={"": "cuda:0"} is REQUIRED — never "auto". "auto" sizes placement
# from the full-precision weights (~17 GB), decides the 15 GB T4 cannot hold the model,
# and offloads modules to CPU — which the 4-bit loader then refuses.
# The quantized weights are ~5-7 GB and fit on the single GPU.
model = AutoModelForCausalLM.from_pretrained(
    BASE_MODEL,
    quantization_config=BNB,
    device_map={"": "cuda:0"},
    torch_dtype=torch.float16,
    attn_implementation="sdpa",
)
model.config.use_cache = False
model = prepare_model_for_kbit_training(
    model, use_gradient_checkpointing=True,
    gradient_checkpointing_kwargs={"use_reentrant": False},
)
print(f"Model loaded: {BASE_MODEL}, 4-bit NF4, fp16 compute, max_seq_length={MAX_SEQ_LENGTH}")
print("OK: base model ready. The LoRA adapter is attached in Cell 8 (fresh train) or loaded from disk there (re-run).")

# --- cell 7 (code) ---
print("=== Cell 7: format examples with the chat template ===")
# This is the SAME format the backend uses at inference: system/user/assistant
# messages with the model's chat template, so training on this exact format
# means train-time and serve-time inputs match.
# NOTE: the native Granite template emits an empty <think></think> block in every
# assistant turn even with enable_thinking=False — train and eval are consistent,
# and eval's strip_think handles it; do not try to remove it.
def to_conversation(ex):
    user = ex["instruction"].strip()
    if ex.get("input", "").strip():
        user += "\n\n" + ex["input"].strip()
    return [
        {"role": "system", "content": ex["system"]},
        {"role": "user", "content": user},
        {"role": "assistant", "content": ex["output"].strip()},
    ]

def formatting_prompts_func(examples):
    convos = [to_conversation({"instruction": i, "input": inp, "output": o, "system": s})
              for i, inp, o, s in zip(examples["instruction"], examples["input"], examples["output"], examples["system"])]
    texts = [tokenizer.apply_chat_template(c, tokenize=False, add_generation_prompt=False, enable_thinking=False) for c in convos]
    return {"text": texts}

train_ds = ds.map(formatting_prompts_func, batched=True, remove_columns=ds.column_names)
print("Example 0, formatted exactly as the model sees it:")
print(train_ds[0]["text"])
lens = [len(tokenizer(t)["input_ids"]) for t in train_ds["text"]]
print(f"Token lengths: min {min(lens)}, max {max(lens)}, mean {sum(lens)/len(lens):.0f} (max_seq_length={MAX_SEQ_LENGTH})")
assert max(lens) <= MAX_SEQ_LENGTH, "An example exceeds max_seq_length — it would be truncated."
print("OK: dataset formatted.")

# --- cell 8 (code) ---
print("=== Cell 8: train (SFTTrainer) ===")
import json, os, torch
from peft import LoraConfig, PeftModel, get_peft_model
from trl import SFTTrainer, SFTConfig
# Re-run guard (bake-off pattern): if a finished adapter is already on disk,
# skip training and load it for eval — a dropped session must not lose finished work.
ADAPTER_CONFIG = os.path.join(ADAPTER_DIR, "adapter_config.json")
TRAINING_SKIPPED = os.path.exists(ADAPTER_CONFIG)
final_loss = None
if TRAINING_SKIPPED:
    print(f"Adapter already exists at {ADAPTER_DIR} — SKIPPING training, loading the adapter for eval.")
    print("(Delete the adapter dir to retrain from scratch.)")
    model = PeftModel.from_pretrained(model, ADAPTER_DIR)
    model.print_trainable_parameters()
    try:
        _prev_summary = json.load(open(os.path.join(OUT_DIR, "train_summary.json"), encoding="utf-8"))
        final_loss = _prev_summary.get("final_loss")
        print("Previous run's final loss:", final_loss)
    except Exception as e:
        print("No previous train_summary.json to read final loss from (non-fatal):", e)
else:
    model = get_peft_model(
        model,
        LoraConfig(
            r=LORA_R,
            lora_alpha=LORA_ALPHA,
            lora_dropout=0,
            bias="none",
            task_type="CAUSAL_LM",
            target_modules=["q_proj", "k_proj", "v_proj", "o_proj", "gate_proj", "up_proj", "down_proj"],
        ),
    )
    model.print_trainable_parameters()
    # TRL 1.x API (trl 1.19.0 + transformers 5.25.1, pinned in Cell 2): the trainer takes
    # processing_class (not tokenizer), and dataset_text_field / max_length / packing live
    # in SFTConfig (max_seq_length was renamed max_length). transformers 5.x also dropped
    # warmup_ratio — warmup_steps is used instead.
    # SINGLE-GPU GUARD: SFTTrainer refuses nn.DataParallel, which Trainer builds
    # when it sees 2 GPUs (Kaggle T4 x2). Cell 1 hides the second GPU via
    # CUDA_VISIBLE_DEVICES=0; if that ever stops working, stop here with a clear
    # error instead of dying inside SFTTrainer.__init__.
    assert torch.cuda.device_count() == 1, (
        f"Expected 1 visible GPU, got {torch.cuda.device_count()} — SFTTrainer refuses "
        "DataParallel. Check that Cell 1 sets CUDA_VISIBLE_DEVICES=0 before torch is imported."
    )
    # Planned steps, printed so the log is unambiguous: ceil(500 / 8) = 63 optimizer
    # steps per epoch x 3 epochs = 189. (A "187" in Version 2's log was reported as
    # the dataset size — the dataset is 500 examples, asserted in Cell 5; this print
    # makes the step count explicit so the two can't be confused.)
    import math
    _planned_steps = math.ceil(len(rows) / 8) * NUM_EPOCHS
    print(f"Planned training steps: {_planned_steps} ({len(rows)} examples x {NUM_EPOCHS} epochs, effective batch 8)")
    # AMP GUARD (Version 3 + 4 lessons): the mixed-precision flags MUST match
    # the model dtype. Cell 6 loads the model in fp16 (BNB compute dtype fp16
    # + torch_dtype fp16), so fp16=True here is CORRECT — GradScaler is the
    # right scaler for fp16, and the 50-example pilot trained fine this way
    # on a T4. Do NOT switch the model back to bf16: Version 3 died because
    # fp16 flags (GradScaler) cannot unscale bf16 gradients, and Version 4
    # died the other way — pure bf16 hits "gemm input type BFloat16 and
    # output type float is only supported for CUDA devices with compute
    # capability 8.0 or higher" on the T4 (sm75). Derive the flags from the
    # BNB config so they can never drift from the model dtype again; print
    # them so the log shows them.
    # NOTE (Version 5): this guard checks the REQUESTED dtype only. TRL 1.19
    # re-casts the adapters to bf16 inside SFTTrainer.__init__ (see the V6
    # fix below) -- the flags alone do not guarantee the grads' dtype. The
    # post-trainer assert is what actually protects the run.
    _COMPUTE_DTYPE = BNB.bnb_4bit_compute_dtype
    _USE_BF16 = _COMPUTE_DTYPE == torch.bfloat16
    _USE_FP16 = _COMPUTE_DTYPE == torch.float16
    assert _USE_BF16 != _USE_FP16, (
        f"Model compute dtype is {_COMPUTE_DTYPE} — expected bf16 or fp16. "
        "Set bnb_4bit_compute_dtype in Cell 6, then re-run."
    )
    print(f"AMP: model compute dtype={_COMPUTE_DTYPE}, bf16={_USE_BF16}, fp16={_USE_FP16}")
    trainer = SFTTrainer(
        model=model,
        processing_class=tokenizer,
        train_dataset=train_ds,
        args=SFTConfig(
            dataset_text_field="text",
            max_length=MAX_SEQ_LENGTH,
            packing=False,
            per_device_train_batch_size=1,
            gradient_accumulation_steps=8,
            # 10 steps is ~5% of the 189 total steps — the same warmup as before.
            warmup_steps=10,
            num_train_epochs=NUM_EPOCHS,
            learning_rate=LEARNING_RATE,
            logging_steps=1,
            optim="adamw_8bit",
            weight_decay=0.01,
            lr_scheduler_type="cosine",
            seed=3407,
            output_dir=OUT_DIR,
            save_strategy="steps",
            save_steps=SAVE_STEPS,
            save_total_limit=SAVE_TOTAL_LIMIT,
            report_to="none",
            # Pure fp16 with GradScaler — flags come from the AMP guard above
            # (derived from the model's fp16 compute dtype). GradScaler is
            # correct for fp16; it is only wrong for bf16 (Version 3, first
            # step). bf16 was tried in Version 4 and failed on the T4 anyway:
            # the bf16->float GEMM needs compute capability 8.0+, the T4 is
            # 7.5. So fp16 is the T4 recipe — the same one the 50-example
            # pilot trained fine with. (bf16 inference worked in the
            # bake-off, but training's GEMM step is what breaks.)
            bf16=_USE_BF16,
            fp16=_USE_FP16,
            gradient_checkpointing=True,
            gradient_checkpointing_kwargs={"use_reentrant": False},
        ),
    )
    # V6 FIX (Version 5 lesson -- root cause found, reproduced on CPU with the
    # pinned stack): TRL 1.19's SFTTrainer SILENTLY casts every trainable
    # adapter param to bf16 for quantized models (trl/trainer/sft_trainer.py:
    # "When using QLoRA, the PEFT adapter weights are converted to bf16"),
    # IGNORING the fp16 flags above and the fp16 model load. With fp16=True,
    # Accelerate creates a GradScaler -- and GradScaler cannot unscale bf16
    # gradients, so Version 5 died on the first step with the same error as
    # Version 3 even though every marker in the editor was correct. The AMP
    # guard above only checked the REQUESTED compute dtype (the BNB config),
    # not the RESULT -- that is the hole. Fix: re-cast the trainable params
    # back to the AMP target dtype AFTER the trainer is created (the optimizer
    # is built inside trainer.train(), so it sees the corrected dtypes), then
    # VERIFY the real dtypes instead of trusting the config. On a T4 the
    # target is fp16; on Ampere+ it is bf16, where the cast is a no-op and
    # no scaler exists anyway.
    _ADAPTER_DTYPE = torch.float16 if _USE_FP16 else torch.bfloat16
    _pre_cast_dtypes = sorted({str(p.dtype) for p in trainer.model.parameters() if p.requires_grad})
    for _name, _param in trainer.model.named_parameters():
        if _param.requires_grad:
            _param.data = _param.data.to(_ADAPTER_DTYPE)
    _trainable_dtypes = sorted({str(p.dtype) for p in trainer.model.parameters() if p.requires_grad})
    print(f"Adapter dtype: TRL cast trainable params to {_pre_cast_dtypes}; re-cast to {_trainable_dtypes} (target {_ADAPTER_DTYPE})")
    assert _trainable_dtypes == [str(_ADAPTER_DTYPE)], (
        f"Trainable params are {_trainable_dtypes}, expected [{_ADAPTER_DTYPE}] -- "
        "GradScaler would fail on bf16 grads. Check TRL's adapter cast."
    )
    print(f"Training: {len(rows)} examples, {NUM_EPOCHS} epochs, effective batch 8 (1 x 8), lr {LEARNING_RATE} cosine, warmup 10 steps")
    print(f"Checkpoints: every {SAVE_STEPS} steps into {OUT_DIR}/checkpoint-* (keep last {SAVE_TOTAL_LIMIT}); resume with RESUME_FROM_CHECKPOINT.")
    print("Note: per-device batch is 1 (not 2 as in the Colab version) — training VRAM on the 15 GB T4")
    print("exceeds the 9.7 GB inference peak from the bake-off, so the smaller batch is the safer choice.")
    trainer_stats = trainer.train(resume_from_checkpoint=RESUME_FROM_CHECKPOINT)
    for entry in reversed(trainer.state.log_history):
        if "loss" in entry:
            final_loss = entry["loss"]
            break
    print("Final training loss:", final_loss)
    print("OK: training done.")

# --- cell 9 (code) ---
print("=== Cell 9: save adapter + tokenizer ===")
import os
model.save_pretrained(ADAPTER_DIR)
tokenizer.save_pretrained(ADAPTER_DIR)
total = 0
for root, _, files in os.walk(ADAPTER_DIR):
    for f in files:
        p = os.path.join(root, f)
        sz = os.path.getsize(p)
        total += sz
        print(f"  {os.path.relpath(p, OUT_DIR)}  {sz/1e6:.1f} MB")
print(f"Total adapter size: {total/1e6:.1f} MB")
print("Adapter saved to:", ADAPTER_DIR)
print("Checkpoints stay in:", OUT_DIR, "(checkpoint-*, adapter-only, small)")
print("OK: adapter saved — it survives the session ending.")

# --- cell 10 (code) ---
print("=== Cell 10: eval on ALL 50 held-out questions (NO training on these) ===")
import json, urllib.request, torch, re
EVAL_URL = "https://raw.githubusercontent.com/clustr997-hash/credon-ai/main/backend/data/credon_distill_eval.jsonl"
EVAL_LOCAL = "/kaggle/working/credon_distill_eval.jsonl"
urllib.request.urlretrieve(EVAL_URL, EVAL_LOCAL)
eval_rows = [json.loads(l) for l in open(EVAL_LOCAL, encoding="utf-8") if l.strip()]
print(f"Loaded {len(eval_rows)} held-out eval questions (never trained on).")
assert len(eval_rows) == EXPECTED_EVAL, f"Expected {EXPECTED_EVAL} eval questions, got {len(eval_rows)}."

def strip_think(text):
    """Remove <think>...</think> reasoning (incl. an unclosed block). Same helper as the bake-off notebook."""
    had_think = "<think>" in text.lower()
    text = re.sub(r"<think>.*?</think>", "", text, flags=re.DOTALL | re.IGNORECASE)
    text = re.sub(r"<think>.*$", "", text, flags=re.DOTALL | re.IGNORECASE)
    return text.strip(), had_think

EVAL_PATH = os.path.join(OUT_DIR, "eval_results.json")
think_count = 0
results = None
# Re-run guard: if eval already finished, re-use it instead of regenerating.
if os.path.exists(EVAL_PATH):
    print(f"Eval results already exist at {EVAL_PATH} — SKIPPING generation, loading the saved results.")
    print("(Delete eval_results.json to re-run eval.)")
    results = json.load(open(EVAL_PATH, encoding="utf-8"))
    think_count = sum(1 for r in results if r.get("had_think_block"))
else:
    model.config.use_cache = True
    model.eval()
    results = []
    for idx, ex in enumerate(eval_rows):
        messages = [
            {"role": "system", "content": ex["system"]},
            {"role": "user", "content": ex["instruction"].strip()},
        ]
        # BatchEncoding-safe: apply_chat_template returns a BatchEncoding
        # (dict-like, no .shape) in transformers 5.x, not a tensor. Take the
        # input_ids explicitly — the bake-off's proven pattern — so this works
        # on every transformers version instead of crashing on inputs.shape.
        try:
            _enc = tokenizer.apply_chat_template(messages, tokenize=True, add_generation_prompt=True, enable_thinking=False, return_tensors="pt")
        except Exception:
            _enc = tokenizer.apply_chat_template(messages, tokenize=True, add_generation_prompt=True, return_tensors="pt")
        _ids = _enc["input_ids"] if isinstance(_enc, dict) else _enc
        if _ids.dim() == 1:
            _ids = _ids.unsqueeze(0)
        inputs = _ids.to("cuda")
        prompt_len = inputs.shape[1]
        with torch.no_grad():
            out = model.generate(input_ids=inputs, max_new_tokens=EVAL_MAX_NEW_TOKENS, do_sample=False, pad_token_id=tokenizer.eos_token_id)
        raw = tokenizer.decode(out[0][prompt_len:], skip_special_tokens=True)
        gen, had_think = strip_think(raw)
        think_count += int(had_think)
        results.append({"question": ex["instruction"], "reference": ex["output"], "model_answer": gen, "had_think_block": had_think})
        if idx < 5:
            print(f"\n--- Eval {idx+1}/{len(eval_rows)} ---")
            print("Q:", ex["instruction"])
            print("MODEL:", gen)
            print("REFERENCE:", ex["output"][:300])
    with open(EVAL_PATH, "w", encoding="utf-8") as f:
        json.dump(results, f, ensure_ascii=False, indent=2)
    print(f"\nSaved full {len(results)}-question eval to: {EVAL_PATH}")
print(f"Answers that had a <think> block stripped: {think_count}/{len(results)}")
print("OK: eval done.")

# --- cell 11 (code) ---
print("=== Cell 11: run summary ===")
import json, os
summary = {
    "examples_trained": len(rows),
    "epochs": NUM_EPOCHS,
    "final_loss": final_loss,
    "base_model": BASE_MODEL,
    "loader": "transformers+PEFT, no Unsloth — see intro",
    "lora": f"r={LORA_R}, alpha={LORA_ALPHA}",
    "eval_max_new_tokens": EVAL_MAX_NEW_TOKENS,
    "think_blocks_stripped": think_count,
    "training_skipped_adapter_reused": TRAINING_SKIPPED,
    "adapter_dir": ADAPTER_DIR,
    "checkpoints_dir": OUT_DIR,
    "eval_file": os.path.join(OUT_DIR, "eval_results.json"),
    "eval_questions": len(eval_rows),
}
print(json.dumps(summary, indent=2))
with open(os.path.join(OUT_DIR, "train_summary.json"), "w", encoding="utf-8") as f:
    json.dump(summary, f, ensure_ascii=False, indent=2)
print("\nV1 RUN COMPLETE. Adapter + eval results are in /kaggle/working/credon-v1/ —")
print("download them from this notebook's Output tab.")
