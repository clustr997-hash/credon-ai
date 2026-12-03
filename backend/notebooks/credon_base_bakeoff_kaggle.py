# Credon base-model bake-off (Kaggle version)
# Converted from credon_base_bakeoff_kaggle.ipynb — same code cells, in order.
# Paste into Kaggle: New Notebook > File > Import Notebook > Code tab.

# --- cell 0 (markdown) ---
# # Credon base-model bake-off — which base for v1? (Kaggle version)
#
# Zero-shot baseline of 4 candidate base models on Credon's 50 held-out eval questions, plus a test-time-compute check on Qwen3-8B. **Inference only — no training in this notebook.** The winner becomes the base for the v1 fine-tune on 500 examples.
#
# This is the **Kaggle** variant of `credon_base_bakeoff.ipynb` (the Colab version). Same 4 models, same 50 questions, same scoring — only the environment changes:
#
# | | Colab version | This version (Kaggle) |
# |---|---|---|
# | GPU | T4 (15 GB) | T4 x2 — the notebook uses `cuda:0`, one 16 GB T4 |
# | Results saved to | Google Drive `MyDrive/credon-training/bakeoff/` | `/kaggle/working/credon-bakeoff/` — download from the notebook's **Output** tab |
# | Install | `unsloth[colab-new]` | `unsloth[kaggle-new]` |
# | Model downloads | Google Drive / Colab disk (~100 GB) | **scratch disk only** (`/tmp/hf-cache`), purged after each model |
#
# **Kaggle settings (set before running):** Settings panel → Accelerator **GPU T4 x2**, Internet **ON** (needs a phone-verified Kaggle account — Kaggle asks for phone verification before enabling internet/GPU). Run with **Save & Run All** (runs as its own session, no idle timeout) rather than running cells by hand.
#
# **Disk — read this:** Kaggle saves only `/kaggle/working` (20 GB cap). A full-precision download is ~17 GB (Qwen3-8B, Granite 4.2), ~20 GB (Qwen3.5-9B), ~25 GB (Gemma 4 12B) — one model alone can nearly fill the saved disk. So this notebook downloads to **scratch** (`/tmp/hf-cache`, wiped when the session ends) and **deletes each model's weights right after its run**. Only one model is ever on disk at a time. Before each download it checks free disk: if a model cannot fit, it is recorded as **SKIPPED (disk)** with the reason, and the run continues with the next model — a skip is reported, never silent.
#
# **Candidates — repo ids verified live against the Hugging Face API on 2026-12-01 (all return HTTP 200):**
#
# | Model | Hugging Face repo | Loader | Chat template |
# |---|---|---|---|
# | Qwen3-8B (current base) | `Qwen/Qwen3-8B` | causal LM | Qwen3 ChatML via Unsloth — identical to the pilot notebook |
# | Qwen3.5-9B | `Qwen/Qwen3.5-9B` | vision-language, text-only here | its own shipped template |
# | Gemma 4 12B | `google/gemma-4-12B` | unified multimodal, text-only here | **none ships with the base model** — this notebook supplies Gemma's format |
# | IBM Granite 4.2 8B | `ibm-granite/granite-4.2-8b` | causal LM | its own shipped template |
#
# All four load in 4-bit (NF4, bf16 compute) and run one at a time — each model is unloaded before the next loads, so one 16 GB T4 is enough.
#
# **Gemma 4 12B is a gated repo.** If its download fails with a 401/403, add your Hugging Face token as a Kaggle Secret named `HF_TOKEN` (Add-ons → Secrets) after accepting the Gemma licence on huggingface.co — the notebook logs in automatically when the secret exists. The other three models are public and need no token.
#
# **How to read the result:** every answer is scored with token-overlap F1 against the reference — a rough, automatic proxy. The pilot graded answers by hand (13/20 fully correct) because correct answers can be worded differently. The real verdict is you reading the saved answers. A model wins if it scores clearly higher **and** its answers read better.
#
# **Time:** roughly 60–90 minutes total (install ~5–10 min, 4 baselines ~5–8 min each, best-of-5 ~15–25 min, long generation ~5–8 min) — inside Kaggle's 12-hour session limit and the 30 hrs/week free GPU quota. Results are saved per model as it finishes, so a dropped session loses nothing already done — re-run and finished models are skipped.
#
# **Outputs:** `/kaggle/working/credon-bakeoff/` — `bakeoff_results.json` (all scores + every answer), one `baseline_<model>.json` per model, `ttc_qwen3_8b.json` (test-time-compute comparison). Download them from the notebook Output tab when the run finishes.
#
# **Fixes (2026-12-02, Colab version):** the first Colab run (2 Dec 2026 ~00:29 IST) failed on all 4 models before a single eval question — no scores, no results file. What was fixed: (1) `generate_one` now passes explicit `input_ids`/`attention_mask` (the pilot's proven pattern) and normalises the transformers 5.x `generate()` return (tensor / `GenerateOutput.sequences`); (2) all loads use `device_map={"": "cuda:0"}` — `device_map="auto"` sizes from bf16 weights and offloads modules to CPU, which the 4-bit loader refuses (this killed Qwen3.5-9B); (3) both multimodal models now use `AutoTokenizer` — the `AutoProcessor`'s `apply_chat_template` reads the processor's own template, not the tokenizer's, so the supplied Gemma template never reached it; (4) per-model failure files are written on failure (re-runs retry failed models only) and `bakeoff_results.json` is always written, even when models fail. Qwen3-8B stays the default base for v1; the failure was a notebook bug, not a model failure.

# --- cell 1 (code) ---
import os, shutil, subprocess, sys
# Kaggle: point the Hugging Face cache at SCRATCH disk (/tmp), not /kaggle/working.
# /kaggle/working is the 20 GB saved-output area — a single model download
# (17-25 GB) would nearly fill it. /tmp is wiped when the session ends, which
# is fine: only the small results files in /kaggle/working need to survive.
# Must be set BEFORE any huggingface_hub import (Cell 3 imports unsloth).
os.environ["HF_HOME"] = "/tmp/hf-cache"
os.makedirs("/tmp/hf-cache", exist_ok=True)
print("=== Cell 1: environment check (Kaggle) ===")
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
assert torch.cuda.is_available(), "NO GPU — in Kaggle, open Settings (right panel) > Accelerator > GPU T4 x2, then run again."
print("OK: GPU present.")


# --- cell 2 (code) ---
%%capture
!pip install "unsloth[kaggle-new] @ git+https://github.com/unslothai/unsloth.git"
!pip install --no-deps xformers trl peft accelerate bitsandbytes

# --- cell 3 (code) ---
print("=== Cell 3: import check ===")
import unsloth, trl, peft, accelerate, bitsandbytes, datasets, transformers
print("unsloth:", unsloth.__version__)
print("trl:", trl.__version__)
print("peft:", peft.__version__)
print("accelerate:", accelerate.__version__)
print("bitsandbytes:", bitsandbytes.__version__)
print("datasets:", datasets.__version__)
print("transformers:", transformers.__version__)
print("OK: all imports work. If this cell failed, the install in Cell 2 did not complete — re-run Cell 2 and read its error.")

# --- cell 4 (code) ---
print("=== Cell 4: Kaggle paths + optional Hugging Face login ===")
import os
# Saved outputs live in /kaggle/working (20 GB cap, auto-saved with the notebook).
# Result files are a few MB — they fit easily. Model weights NEVER go here.
OUT_DIR = "/kaggle/working/credon-bakeoff"
os.makedirs(OUT_DIR, exist_ok=True)
print("Output dir:", OUT_DIR)
print("HF cache dir (scratch, purged per model):", os.environ.get("HF_HOME"))
# Gemma 4 12B is a gated repo: if it needs a login, add a Kaggle Secret named
# HF_TOKEN (Add-ons -> Secrets) after accepting the Gemma licence on HF.
# Public models work without it; this block just logs in when the secret exists.
try:
    from kaggle_secrets import UserSecretsClient
    _tok = UserSecretsClient().get_secret("HF_TOKEN")
    if _tok:
        import huggingface_hub
        huggingface_hub.login(token=_tok)
        print("Logged in to Hugging Face with the HF_TOKEN secret (gated repos can download).")
    else:
        print("No HF_TOKEN secret set — public models only. If Gemma fails with 401/403, add the secret and re-run.")
except Exception as e:
    print(f"No HF_TOKEN secret usable ({type(e).__name__}: {e}) — public models only.")
print("OK: Kaggle paths ready. Results are saved here so they survive as notebook output.")


# --- cell 5 (code) ---
print("=== Cell 5: fetch + validate eval set (never trained on) ===")
import json, urllib.request
EVAL_URL = "https://raw.githubusercontent.com/clustr997-hash/credon-ai/main/backend/data/credon_distill_eval.jsonl"
EVAL_LOCAL = "/kaggle/working/credon_distill_eval.jsonl"
try:
    urllib.request.urlretrieve(EVAL_URL, EVAL_LOCAL)
except Exception as e:
    raise RuntimeError(f"FAILED to download eval set from GitHub raw: {e}. Check the URL and internet access.")
eval_rows = [json.loads(l) for l in open(EVAL_LOCAL, encoding="utf-8") if l.strip()]
print(f"Loaded {len(eval_rows)} held-out eval questions.")
assert len(eval_rows) == 50, f"Expected 50 eval questions, got {len(eval_rows)} — the eval file changed, stop and check."
for i, r in enumerate(eval_rows):
    for field in ("instruction", "input", "output", "system"):
        assert field in r, f"line {i+1}: missing field '{field}'"
    assert r["instruction"].strip() and r["output"].strip(), f"line {i+1}: empty instruction/output"
    assert "[Response style instructions" not in r["output"], f"line {i+1}: leaked style marker"
print("Schema OK: every question has instruction/input/output/system, no leaked markers.")
print("OK: eval set ready. This file is READ-ONLY for this notebook — nothing here trains on it.")

# --- cell 6 (markdown) ---
# ## How scoring works
#
# **Token-overlap F1 (automatic proxy).** Each model answer is compared with the reference answer as bags of lowercase words: F1 = 2·precision·recall / (precision + recall). A perfect restatement scores 1.0; a correct answer in different words scores lower. That is why this number is a *proxy*, not the truth — the pilot's real score came from reading the answers by hand. Use F1 to rank the models, then read the saved answers before deciding.
#
# **Thinking blocks are stripped before scoring.** Qwen3, Qwen3.5 and Granite 4.2 are hybrid "thinking" models and may emit `<think>...</think>` reasoning. The scorer removes it (and records that it happened) so reasoning text is never scored as the answer. Generation runs with thinking disabled where the template allows it.
#
# **Best-of-5 majority vote.** Five sampled answers are grouped by their normalised text; the largest group wins, ties go to the earliest sample. The voted answer is scored the same way — if voting helps, the F1 rises without any training.

# --- cell 7 (code) ---
print("=== Cell 7: helpers (scoring, prompting, loading) ===")
import gc, re, time
import torch
from transformers import (AutoModelForCausalLM, AutoModelForImageTextToText,
                          AutoTokenizer, BitsAndBytesConfig)

BNB = BitsAndBytesConfig(
    load_in_4bit=True,
    bnb_4bit_quant_type="nf4",
    bnb_4bit_compute_dtype=torch.bfloat16,
    bnb_4bit_use_double_quant=True,
)

# NOTE (2026-12-02 fix): AutoProcessor is deliberately NOT used for the two
# multimodal models. Processors return a bare input_ids tensor from
# apply_chat_template (return_dict defaults to False) and their own
# apply_chat_template reads self.chat_template, not the tokenizer's — so a
# template set on tok.tokenizer never reaches it (this killed Gemma 4 in the
# first run). AutoTokenizer works for text-only eval of both VL models; the
# model itself still loads as AutoModelForImageTextToText.

def strip_think(text):
    """Remove <think>...</think> reasoning (incl. an unclosed block) from a raw generation."""
    had_think = "<think>" in text.lower()
    text = re.sub(r"<think>.*?</think>", "", text, flags=re.DOTALL | re.IGNORECASE)
    text = re.sub(r"<think>.*$", "", text, flags=re.DOTALL | re.IGNORECASE)
    return text.strip(), had_think

def norm_words(text):
    return re.findall(r"[a-z0-9]+", text.lower())

def token_f1(pred, ref):
    """Word-overlap F1 between prediction and reference. 0.0-1.0. PROXY, not truth."""
    p, r = set(norm_words(pred)), set(norm_words(ref))
    if not p and not r:
        return 1.0
    if not p or not r:
        return 0.0
    overlap = len(p & r)
    precision = overlap / len(p)
    recall = overlap / len(r)
    return 2 * precision * recall / (precision + recall) if (precision + recall) else 0.0

def norm_text(text):
    return " ".join(norm_words(text))

def majority_vote(samples):
    """Largest group of identical normalised answers wins; ties go to the earliest sample."""
    groups = {}
    for s in samples:
        groups.setdefault(norm_text(s), []).append(s)
    best = max(groups.values(), key=len)
    return best[0]

def build_messages(ex):
    """Same message shape as the pilot notebook: system + user (input appended if present)."""
    user = ex["instruction"].strip()
    if ex.get("input", "").strip():
        user += "\n\n" + ex["input"].strip()
    return [
        {"role": "system", "content": ex["system"]},
        {"role": "user", "content": user},
    ]

def gemma_prompt(messages):
    """Gemma's own turn format, as plain string building (no Jinja).

    Mirrors GEMMA_TEMPLATE in Cell 8 exactly. Used only if the tokenizer's
    apply_chat_template fails, so a template problem can never block Gemma.
    System content is sent as a user turn, as Gemma's own instruct template does.
    """
    parts = []
    for m in messages:
        if m["role"] in ("user", "system"):
            parts.append(f"<start_of_turn>user\n{m['content']}<end_of_turn>\n")
        elif m["role"] == "model":
            parts.append(f"<start_of_turn>model\n{m['content']}<end_of_turn>\n")
    parts.append("<start_of_turn>model\n")
    return "".join(parts)

def render_inputs(tok, messages, text_fallback=None):
    """Apply the model's chat template with thinking disabled.

    Returns {"input_ids": 2D tensor, "attention_mask": 2D tensor} on CPU.
    Handles both return shapes of transformers 5.x apply_chat_template:
    tokenizers return a BatchEncoding (dict-like); processors return a bare
    input_ids tensor (return_dict defaults to False there). If template
    application fails and a text_fallback is given, the prompt is built as a
    plain string and tokenized directly.
    """
    try:
        out = tok.apply_chat_template(messages, tokenize=True, add_generation_prompt=True,
                                      enable_thinking=False, return_tensors="pt")
    except Exception:
        try:
            out = tok.apply_chat_template(messages, tokenize=True, add_generation_prompt=True,
                                          return_tensors="pt")
        except Exception:
            if text_fallback is None:
                raise
            print("  (chat template failed — using manual prompt format)")
            out = tok(text_fallback(messages), return_tensors="pt", add_special_tokens=False)
    if isinstance(out, dict):
        ids = out["input_ids"]
        mask = out.get("attention_mask")
    else:
        ids, mask = out, None
    if ids.dim() == 1:
        ids = ids.unsqueeze(0)
    if mask is None:
        mask = torch.ones_like(ids)
    elif mask.dim() == 1:
        mask = mask.unsqueeze(0)
    return {"input_ids": ids, "attention_mask": mask}

def generate_one(model, tok, messages, max_new_tokens=200, sampling=False, num_samples=1,
                 seed=None, text_fallback=None):
    """Generate answer(s) for one question. Returns a list of cleaned answer strings.

    Mirrors the pilot notebook's proven generate pattern (explicit input_ids /
    attention_mask kwargs, decode only the tokens after the prompt) and
    normalises the transformers 5.x generate() return: a 2D tensor by default,
    a 1D tensor for a single sequence, or a GenerateOutput (.sequences) when
    the model config sets return_dict_in_generate. The first call prints the
    return type/shape once, so a future failure is diagnosable from the log.
    """
    inputs = render_inputs(tok, messages, text_fallback=text_fallback)
    input_ids = inputs["input_ids"].to("cuda")
    attention_mask = inputs["attention_mask"].to("cuda")
    prompt_len = input_ids.shape[1]
    gen_kwargs = dict(max_new_tokens=max_new_tokens, pad_token_id=tok.eos_token_id)
    if sampling:
        gen_kwargs.update(do_sample=True, temperature=0.8, top_p=0.95,
                          num_return_sequences=num_samples)
        if seed is not None:
            torch.manual_seed(seed)
    else:
        gen_kwargs.update(do_sample=False)
    with torch.no_grad():
        out = model.generate(input_ids=input_ids, attention_mask=attention_mask, **gen_kwargs)
    # --- normalise the generate() return (transformers 5.x) ---
    seqs = getattr(out, "sequences", out)  # GenerateOutput -> .sequences; tensor -> itself
    if isinstance(seqs, dict):
        seqs = seqs["sequences"]
    if seqs.dim() == 1:
        seqs = seqs.unsqueeze(0)
    if seqs.dim() != 2:
        raise RuntimeError(f"generate() returned shape {tuple(seqs.shape)} "
                           f"(type {type(out).__name__}); expected 2D (batch, seq)")
    if not getattr(generate_one, "_shape_logged", False):
        print(f"  (generate() returns {type(out).__name__} shape {tuple(seqs.shape)} "
              f"for {seqs.shape[0]} sequence(s); prompt_len={prompt_len})")
        generate_one._shape_logged = True
    answers = []
    for row in seqs:
        raw = tok.decode(row[prompt_len:], skip_special_tokens=True)
        clean, _ = strip_think(raw)
        answers.append(clean)
    return answers

def free_model(model, tok):
    """Unload a model fully so the next one fits on the same T4."""
    del model, tok
    gc.collect()
    torch.cuda.empty_cache()
    print("  (model unloaded, GPU memory freed)")


# --- Kaggle disk helpers (added for the Kaggle variant) ---
# Full-precision downloads: Qwen3-8B ~17 GB, Qwen3.5-9B ~20 GB,
# Gemma 4 12B ~25 GB, Granite 4.2 8B ~17 GB. Only one model is on disk
# at a time: purge_hf_cache() deletes a model's weights right after its
# run, and the disk guard in Cell 9 skips (explicitly) any model that
# cannot fit in the free scratch space.
ESTIMATED_DOWNLOAD_GB = {"qwen3-8b": 17, "qwen3.5-9b": 20,
                         "gemma-4-12b": 25, "granite-4.2-8b": 17}

def disk_free_gb(path="/tmp"):
    return shutil.disk_usage(path).free / 1e9

def purge_hf_cache(repo):
    """Delete one repo's downloaded weights from the HF cache (scratch disk)."""
    hub = os.path.join(os.environ.get("HF_HOME", os.path.expanduser("~/.cache/huggingface")), "hub")
    target = os.path.join(hub, "models--" + repo.replace("/", "--"))
    if os.path.isdir(target):
        shutil.rmtree(target)
        print(f"  (cache purged: {repo} removed from disk; free now {disk_free_gb():.1f} GB)")
    else:
        print(f"  (nothing to purge for {repo})")

print("OK: helpers ready.")

# --- cell 8 (code) ---
print("=== Cell 8: the 4 candidates (ids verified on Hugging Face, 2026-12-01) ===")
# Gemma 4 12B ships NO chat template with the base model, so the notebook supplies
# Gemma's own turn format below. System content is sent as a user turn, as Gemma's
# own instruct template does.
GEMMA_TEMPLATE = (
    "{% for message in messages %}"
    "{% if message['role'] == 'user' %}{{ '<start_of_turn>user\n' + message['content'] + '<end_of_turn>\n' }}"
    "{% elif message['role'] == 'model' %}{{ '<start_of_turn>model\n' + message['content'] + '<end_of_turn>\n' }}"
    "{% elif message['role'] == 'system' %}{{ '<start_of_turn>user\n' + message['content'] + '<end_of_turn>\n' }}"
    "{% endif %}{% endfor %}"
    "{% if add_generation_prompt %}{{ '<start_of_turn>model\n' }}{% endif %}"
)

# FIXES (2026-12-02, after the first run failed on all 4 models):
# 1. device_map="auto" is replaced by {"": "cuda:0"} for every load. accelerate
#    sizes the placement from the bf16 weights (~18 GB for a 9B model), decides
#    the 15 GB T4 cannot hold it, and offloads modules to CPU/disk — then the
#    4-bit loader refuses ("Some modules are dispatched on the CPU or the
#    disk"). Forcing everything onto the single GPU is the standard pattern
#    for single-GPU 4-bit inference; the quantized weights are ~5-7 GB and fit.
# 2. Both multimodal models now load their tokenizer with AutoTokenizer (the
#    model itself still loads as AutoModelForImageTextToText — text-only eval
#    needs no image processor). The first run used AutoProcessor for them,
#    whose apply_chat_template reads the PROCESSOR's own chat_template (None
#    for Gemma) instead of the tokenizer's, so the supplied Gemma template
#    never reached it. On a plain tokenizer, tok.chat_template =
#    GEMMA_TEMPLATE is the documented path.
# 3. TEXT_FALLBACKS: if a chat template ever fails, the prompt is built as a
#    plain string (Gemma's turn format) and tokenized directly, so a template
#    problem can never block a model again.

MODEL_SPECS = [
    {"name": "qwen3-8b",       "repo": "Qwen/Qwen3-8B",               "loader": "causal",
     "template": "qwen3 (Unsloth — identical to the pilot notebook)"},
    {"name": "qwen3.5-9b",     "repo": "Qwen/Qwen3.5-9B",             "loader": "multimodal",
     "template": "native (ships in the repo)"},
    {"name": "gemma-4-12b",    "repo": "google/gemma-4-12B",          "loader": "multimodal",
     "template": "supplied Gemma format (none ships with the base model)"},
    {"name": "granite-4.2-8b", "repo": "ibm-granite/granite-4.2-8b",  "loader": "causal",
     "template": "native (ships in the repo)"},
]

TEXT_FALLBACKS = {"gemma-4-12b": gemma_prompt}

for s in MODEL_SPECS:
    print(f"  {s['name']:16s} {s['repo']:28s} {s['loader']:11s} {s['template']}")
print("OK: 4 candidates. All load in 4-bit, one at a time.")

def load_model(spec):
    """Load one candidate in 4-bit. Returns (model, tokenizer)."""
    repo = spec["repo"]
    print(f"  Loading {repo} (4-bit NF4, bf16 compute)...")
    if spec["loader"] == "multimodal":
        tok = AutoTokenizer.from_pretrained(repo, trust_remote_code=True)
        model = AutoModelForImageTextToText.from_pretrained(
            repo, quantization_config=BNB, device_map={"": "cuda:0"},
            torch_dtype=torch.bfloat16, trust_remote_code=True)
    else:
        tok = AutoTokenizer.from_pretrained(repo, trust_remote_code=True)
        model = AutoModelForCausalLM.from_pretrained(
            repo, quantization_config=BNB, device_map={"": "cuda:0"},
            torch_dtype=torch.bfloat16, trust_remote_code=True)
    if spec["name"] == "qwen3-8b":
        # Pilot-identical formatting: Unsloth's Qwen3 ChatML template.
        from unsloth.chat_templates import get_chat_template
        tok = get_chat_template(tok, chat_template="qwen3")
    elif spec["name"] == "gemma-4-12b":
        # Base Gemma 4 ships no template; use Gemma's own turn format.
        tok.chat_template = GEMMA_TEMPLATE
    model.eval()
    print(f"  Loaded: {repo}")
    return model, tok

# --- cell 9 (code) ---
print("=== Cell 9: zero-shot baseline — all 4 models, same 50 questions ===")
import json as _json
baselines = {}
for spec in MODEL_SPECS:
    name = spec["name"]
    out_file = os.path.join(OUT_DIR, f"baseline_{name}.json")
    if os.path.exists(out_file):
        _prev = _json.load(open(out_file, encoding="utf-8"))
        if "error" not in _prev and not _prev.get("skipped"):
            print(f"\nSkipping {name}: {out_file} already exists (delete it to re-run this model).")
            baselines[name] = _prev
            continue
        print(f"\nRetrying {name}: previous run failed ({str(_prev.get('error', ''))[:80]}).")
    print(f"\n--- {name} ({spec['repo']}) ---")
    # Kaggle disk guard: never start a download that cannot fit. A skip is
    # recorded explicitly (with the reason) so it is visible, never silent.
    _est = ESTIMATED_DOWNLOAD_GB.get(name, 20)
    _free = disk_free_gb()
    print(f"  Disk free: {_free:.1f} GB (need ~{_est} GB to download {name})")
    if _free < _est + 3:
        _reason = (f"SKIPPED: only {_free:.1f} GB free on scratch disk, "
                   f"need ~{_est} GB to download {spec['repo']}")
        print(f"  {_reason}")
        _skip = {"model": name, "repo": spec["repo"], "skipped": True, "reason": _reason}
        with open(out_file, "w", encoding="utf-8") as f:
            _json.dump(_skip, f, ensure_ascii=False, indent=2)
        print(f"  Skip recorded in: {out_file} (a re-run retries this model)")
        baselines[name] = _skip
        continue
    try:
        model, tok = load_model(spec)
        # Sanity check first: one fixed question, so a template error shows up immediately.
        sanity = generate_one(model, tok, build_messages(
            {"instruction": "What is the capital of France?", "input": "",
             "output": "", "system": "You are Credon AI, an intelligent assistant that explains clearly and accurately."}),
            max_new_tokens=60, text_fallback=TEXT_FALLBACKS.get(name))
        print("  Sanity (capital of France):", sanity[0][:200])
        torch.cuda.reset_peak_memory_stats()
        t0 = time.time()
        answers, think_count, empty_count = [], 0, 0
        for idx, ex in enumerate(eval_rows):
            pred = generate_one(model, tok, build_messages(ex), max_new_tokens=200,
                                text_fallback=TEXT_FALLBACKS.get(name))[0]
            if "<think>" in pred.lower():
                think_count += 1
            if not pred.strip():
                empty_count += 1
            f1 = token_f1(pred, ex["output"])
            answers.append({"question": ex["instruction"], "reference": ex["output"],
                            "prediction": pred, "f1": round(f1, 3)})
            if idx < 3:
                print(f"  Q{idx+1}: {pred[:160]}")
        secs = time.time() - t0
        f1s = [a["f1"] for a in answers]
        rec = {"model": name, "repo": spec["repo"], "loader": spec["loader"],
               "template": spec["template"], "n": len(answers),
               "mean_f1": round(sum(f1s) / len(f1s), 3),
               "median_f1": round(sorted(f1s)[len(f1s) // 2], 3),
               "empty_answers": empty_count, "think_blocks_seen": think_count,
               "mean_answer_chars": round(sum(len(a["prediction"]) for a in answers) / len(answers)),
               "vram_peak_gb": round(torch.cuda.max_memory_allocated() / 1e9, 1),
               "seconds": round(secs), "answers": answers}
        with open(out_file, "w", encoding="utf-8") as f:
            _json.dump(rec, f, ensure_ascii=False, indent=2)
        print(f"  DONE {name}: mean F1 {rec['mean_f1']} | median {rec['median_f1']} | "
              f"empty {empty_count} | VRAM peak {rec['vram_peak_gb']} GB | {rec['seconds']}s")
        print(f"  Saved: {out_file}")
        baselines[name] = rec
    except Exception as e:
        print(f"  FAILED {name}: {type(e).__name__}: {e}")
        print("  (continuing to the next model — check the error above; a load failure usually means")
        print("   the model needs a newer transformers, or the T4 ran out of memory.)")
        _fail = {"model": name, "repo": spec["repo"], "error": f"{type(e).__name__}: {e}"}
        with open(out_file, "w", encoding="utf-8") as f:
            _json.dump(_fail, f, ensure_ascii=False, indent=2)
        print(f"  Failure recorded in: {out_file} (a re-run retries this model)")
        baselines[name] = _fail
    finally:
        try:
            free_model(model, tok)
        except Exception:
            pass
        # Purge this model's weights from scratch disk so the next model fits.
        try:
            purge_hf_cache(spec["repo"])
        except Exception as e:
            print(f"  (cache purge failed for {spec['repo']}: {e})")
print("\nOK: baseline loop done.")

# --- cell 10 (code) ---
print("=== Cell 10: test-time compute on Qwen3-8B (same 50 questions) ===")
import json as _json
ttc_file = os.path.join(OUT_DIR, "ttc_qwen3_8b.json")
ttc = None
if os.path.exists(ttc_file):
    _prev = _json.load(open(ttc_file, encoding="utf-8"))
    if "error" not in _prev and _prev.get("best_of_5_majority_vote") is not None:
        ttc = _prev
        print("Already done — loaded from", ttc_file)
    else:
        print("Previous TTC run failed or incomplete — re-running.")
if ttc is None:
    _free10 = disk_free_gb()
    print(f"  Disk free before TTC reload: {_free10:.1f} GB (need ~17 GB for Qwen3-8B)")
    if _free10 < 20:
        raise RuntimeError(f"not enough scratch disk for the TTC reload: {_free10:.1f} GB free, need ~17 GB")
    try:
        spec = [s for s in MODEL_SPECS if s["name"] == "qwen3-8b"][0]
        model, tok = load_model(spec)
        # A — standard greedy, 200 tokens: reuse the Cell 9 baseline for this model.
        std = baselines.get("qwen3-8b", {})
        std_f1 = std.get("mean_f1")
        print(f"A — standard greedy (200 tokens): mean F1 {std_f1} (from Cell 9 baseline)")
        # B — best-of-5 with majority vote.
        print("B — best-of-5 majority vote (temperature 0.8, top_p 0.95)...")
        torch.cuda.reset_peak_memory_stats()
        t0 = time.time()
        b_answers, b_f1s = [], []
        for idx, ex in enumerate(eval_rows):
            samples = generate_one(model, tok, build_messages(ex), max_new_tokens=200,
                                   sampling=True, num_samples=5, seed=3407 + idx)
            voted = majority_vote(samples)
            f1 = token_f1(voted, ex["output"])
            b_f1s.append(f1)
            b_answers.append({"question": ex["instruction"], "reference": ex["output"],
                              "samples": samples, "voted": voted, "f1": round(f1, 3)})
            if idx < 3:
                print(f"  Q{idx+1} voted: {voted[:160]}")
        b_mean = round(sum(b_f1s) / len(b_f1s), 3)
        print(f"  DONE B: mean F1 {b_mean} | {round(time.time() - t0)}s | "
              f"VRAM peak {round(torch.cuda.max_memory_allocated() / 1e9, 1)} GB")
        # C — longer generation: greedy, 512 tokens (the pilot truncated long plans at 200).
        print("C — greedy, 512 tokens (longer answers)...")
        torch.cuda.reset_peak_memory_stats()
        t0 = time.time()
        c_answers, c_f1s = [], []
        for idx, ex in enumerate(eval_rows):
            pred = generate_one(model, tok, build_messages(ex), max_new_tokens=512)[0]
            f1 = token_f1(pred, ex["output"])
            c_f1s.append(f1)
            c_answers.append({"question": ex["instruction"], "reference": ex["output"],
                              "prediction": pred, "f1": round(f1, 3)})
        c_mean = round(sum(c_f1s) / len(c_f1s), 3)
        print(f"  DONE C: mean F1 {c_mean} | {round(time.time() - t0)}s | "
              f"VRAM peak {round(torch.cuda.max_memory_allocated() / 1e9, 1)} GB")
        free_model(model, tok)
        purge_hf_cache(spec["repo"])
        ttc = {"model": "qwen3-8b",
               "standard_greedy_200": std_f1,
               "best_of_5_majority_vote": b_mean,
               "greedy_512": c_mean,
               "delta_vote_vs_standard": (round(b_mean - std_f1, 3) if std_f1 is not None else None),
               "delta_long_vs_standard": (round(c_mean - std_f1, 3) if std_f1 is not None else None),
               "best_of_5_answers": b_answers, "long_answers": c_answers}
        with open(ttc_file, "w", encoding="utf-8") as f:
            _json.dump(ttc, f, ensure_ascii=False, indent=2)
        print("Saved:", ttc_file)
    except Exception as e:
        print(f"  FAILED test-time compute: {type(e).__name__}: {e}")
        ttc = {"model": "qwen3-8b", "error": f"{type(e).__name__}: {e}",
               "standard_greedy_200": baselines.get("qwen3-8b", {}).get("mean_f1")}
        with open(ttc_file, "w", encoding="utf-8") as f:
            _json.dump(ttc, f, ensure_ascii=False, indent=2)
        print(f"  Failure recorded in: {ttc_file} (a re-run retries TTC)")
        try:
            free_model(model, tok)
        except Exception:
            pass
print("\nOK: test-time compute done.")

# --- cell 11 (code) ---
print("=== Cell 11: comparison table + save everything ===")
import json as _json
# Guard: Cell 10 always defines ttc now, but if this cell is run standalone
# (or Cell 10 was skipped), fall back to a failure record instead of NameError.
try:
    ttc
except NameError:
    ttc = {"model": "qwen3-8b", "error": "Cell 10 did not run"}

def _num(v):
    return f"{v:.3f}" if isinstance(v, (int, float)) else "-"

def _gb(v):
    return f"{v} GB" if isinstance(v, (int, float)) else "-"

def _sec(v):
    return f"{v}s" if isinstance(v, (int, float)) else "-"

rows = []
for s in MODEL_SPECS:
    r = baselines.get(s["name"], {})
    if "error" in r:
        rows.append((s["name"], "FAILED", "-", "-", "-", "-", str(r.get("error", ""))[:60]))
    elif r.get("skipped"):
        rows.append((s["name"], "SKIPPED", "-", "-", "-", "-", str(r.get("reason", ""))[:60]))
    else:
        rows.append((s["name"], _num(r.get("mean_f1")), _num(r.get("median_f1")),
                     str(r.get("empty_answers", "-")), str(r.get("mean_answer_chars", "-")),
                     _gb(r.get("vram_peak_gb")), _sec(r.get("seconds"))))
print("\nBASELINE — zero-shot, greedy, 200 tokens, 50 held-out questions (F1 is a proxy, not truth)")
print(f"{'model':16s} {'mean F1':>8s} {'median':>7s} {'empty':>6s} {'avg chars':>9s} {'VRAM':>7s} {'time':>6s}")
for row in rows:
    print(f"{row[0]:16s} {row[1]:>8s} {row[2]:>7s} {row[3]:>6s} {row[4]:>9s} {row[5]:>7s} {row[6]:>6s}")
print("\nTEST-TIME COMPUTE — Qwen3-8B, same 50 questions")
if "error" in ttc:
    print(f"  FAILED: {ttc['error']}")
else:
    print(f"  standard greedy (200 tok): {ttc.get('standard_greedy_200')}")
    print(f"  best-of-5 majority vote:   {ttc.get('best_of_5_majority_vote')}  (delta {ttc.get('delta_vote_vs_standard')})")
    print(f"  greedy, 512 tokens:        {ttc.get('greedy_512')}  (delta {ttc.get('delta_long_vs_standard')})")
results = {"baselines": baselines, "test_time_compute_qwen3_8b": ttc,
           "scoring_note": "mean F1 is token-overlap vs the reference — a rough proxy. "
                           "The real verdict is reading the saved answers by hand, as the pilot did."}
# Always write the results file, even if some models failed — a run must
# never end with no results file again (the first run wrote nothing).
with open(os.path.join(OUT_DIR, "bakeoff_results.json"), "w", encoding="utf-8") as f:
    _json.dump(results, f, ensure_ascii=False, indent=2)
print("\nSaved full results to:", os.path.join(OUT_DIR, "bakeoff_results.json"))
print("\nBAKE-OFF COMPLETE.")
print("Next: download bakeoff_results.json from this notebook's Output tab")
print("(files in /kaggle/working/credon-bakeoff/) and pick the winner by F1 AND by")
print("how the answers read. If best-of-5 clearly helps (delta > ~0.05), consider")
print("adding it to serving later — it costs 5x the inference compute. The winner")
print("becomes the base for the v1 fine-tune.")
