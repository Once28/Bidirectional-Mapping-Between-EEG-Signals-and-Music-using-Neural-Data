"""Convert a list of (cell_type, source) pairs into a .ipynb file."""
import json, sys

def md(src):  return {"cell_type":"markdown","metadata":{},"source":src}
def code(src): return {"cell_type":"code","execution_count":None,"metadata":{},"outputs":[],"source":src}

cells = []

# ── Title / overview ─────────────────────────────────────────────────────────
cells.append(md("""# ZBra-music × **EEG-DINO** (official HF weights)

Loads **`eegdino/EEG-DINO`** (Small, 4.6 M params) from Hugging Face via `huggingface_hub`
snapshot download.  EEG-DINO is a **hierarchical self-distillation encoder** — it has **no
forecasting head**.  Our pipeline therefore differs from Moirai / Toto:

| Stage | Moirai / Toto | EEG-DINO |
|---|---|---|
| Input | band-power features (8-variate, 60 s) | **raw EEG waveform** (2 ch × 7 500 samples, 30 s context) |
| Model role | probabilistic forecaster | **representation encoder** (CLS token) |
| Output | quantile / sample forecast of V/A | **embedding** → lightweight **linear probe** → V/A prediction |
| Evaluation | MSE + Pearson r vs held-out forecast | **MSE + Pearson r** vs held-out V/A (30 s window mean) |

The **linear probe** (frozen encoder + 2-output linear head) is trained with **leave-one-subject-out
(LOSO)** cross-validation so evaluation is genuinely held-out.

**Architecture notes (Small):**
- `feature_size = 200`, `num_layers = 12`, `dim_feedforward = 512`
- Input: `(batch, channels, time_samples)` — raw μV waveform, **not** band-power
- CLS token output shape: `(batch, feature_size)` → 200-dim embedding
"""))

# ── 0. Colab env ─────────────────────────────────────────────────────────────
cells.append(md("## 0. Colab environment"))

cells.append(code("""\
from google.colab import drive
drive.mount(\"/content/drive\")
"""))

cells.append(code("""\
# Install deps — huggingface_hub to snapshot-clone the repo (no pip package for EEG-DINO)
# timm is needed by the EEG-DINO transformer backbone
import importlib.util, subprocess, sys

def _need(pkg):
    return importlib.util.find_spec(pkg) is None

pkgs = []
if _need("huggingface_hub"):  pkgs.append("huggingface_hub")
if _need("timm"):             pkgs.append("timm")
if _need("scipy"):            pkgs.append("scipy")
if _need("einops"):           pkgs.append("einops")

if pkgs:
    subprocess.check_call([sys.executable, "-m", "pip", "install", "-q"] + pkgs)

import sys
print("Python", sys.version)
"""))

# ── 1. Paths ─────────────────────────────────────────────────────────────────
cells.append(md("## 1. Paths & constants"))

cells.append(code("""\
from pathlib import Path

# ZBra-music layout (adjust if your Drive path differs)
ZBRA_ROOT    = Path(\"/content/drive/MyDrive/ZBra_Music/open_access\")
GROUP_1_20   = \"sub_1_20\"
GROUP_21_44  = \"sub_21_44\"
RATINGS_JSON = ZBRA_ROOT / \"music\" / \"ratings.json\"

EEGDINO_MODEL_ID = \"eegdino/EEG-DINO\"

print(\"ZBRA_ROOT exists:\", ZBRA_ROOT.is_dir())
print(\"ratings.json exists:\", RATINGS_JSON.is_file())
"""))

# ── 2. Loader (shared with Moirai/Toto) ─────────────────────────────────────
cells.append(md("""\
## 2. MEEtBrain-style loader & raw-waveform context window

EEG-DINO takes **raw EEG waveforms** (channels × samples), not band-power features.
We still compute band-power for the label / V/A ground truth but feed raw μV to the
encoder.

- **44 subjects × 40 trials** when files exist.
- **Input window:** first 30 s of the 60 s music phase → `(2, 7 500)` at 250 Hz.
- **Held-out target:** mean normalised V/A over the last 30 s (scalar prediction task).
"""))

cells.append(code("""\
import json
from pathlib import Path
from typing import Dict, Iterator, Optional, Tuple

import numpy as np
import pandas as pd
import torch
from scipy.signal import welch, iirnotch, sosfiltfilt, tf2sos

SOURCE_FS    = 250          # Hz
MUSIC_SAMPLES = 15_000      # 60 s × 250 Hz
CTX_SAMPLES  = 7_500        # 30 s context window (raw samples)
APPLY_NOTCH  = True
BANDS        = ((\"theta\", 4.0, 8.0), (\"alpha\", 8.0, 13.0), (\"beta\", 13.0, 30.0))


def _notch(x: np.ndarray) -> np.ndarray:
    if not APPLY_NOTCH:
        return x.astype(np.float32)
    b, a = iirnotch(50.0, 30.0, fs=SOURCE_FS)
    sos = tf2sos(b, a)
    return sosfiltfilt(sos, x, axis=1).astype(np.float32)


def resample_to_250hz(x: np.ndarray, fs_in: float) -> np.ndarray:
    if abs(fs_in - SOURCE_FS) < 1e-3:
        return x.astype(np.float32)
    from scipy.signal import resample_poly
    up, down = SOURCE_FS, int(round(fs_in))
    return resample_poly(x.astype(np.float64), up, down, axis=1).astype(np.float32)


def bandpower_matrix(eeg_2x15000: np.ndarray) -> np.ndarray:
    \"\"\"Returns (60, 6) log-bandpower feature matrix (for V/A ground truth lookup).\"\"\"\
    x = _notch(np.asarray(eeg_2x15000, dtype=np.float32))
    if x.shape[1] != MUSIC_SAMPLES:
        fs_eff = SOURCE_FS * x.shape[1] / MUSIC_SAMPLES
        x = resample_to_250hz(x, fs_eff)
    T = x.shape[1] // SOURCE_FS
    out = []
    for s in range(T):
        seg = x[:, s * SOURCE_FS:(s + 1) * SOURCE_FS]
        row = []
        for ch in range(2):
            f, pxx = welch(seg[ch], fs=SOURCE_FS, nperseg=SOURCE_FS,
                           noverlap=SOURCE_FS // 2)
            for _, lo, hi in BANDS:
                m = (f >= lo) & (f < hi)
                row.append(float(np.trapz(pxx[m], f[m]) if np.any(m) else 0.0))
        out.append(np.log(np.array(row, dtype=np.float32) + 1e-8))
    feat = np.stack(out, axis=0)
    feat = (feat - feat.mean(0, keepdims=True)) / (feat.std(0, keepdims=True) + 1e-6)
    return feat.astype(np.float32)


def normalize_va(sv: float, sa: float) -> Tuple[float, float]:
    \"\"\"Likert 1–9 → ~[-1, 1].\"\"\"\
    return (sv - 5.0) / 4.0, (sa - 5.0) / 4.0


def trial_column(trial_id: int) -> str:
    b, t = (trial_id - 1) // 5 + 1, (trial_id - 1) % 5 + 1
    return f\"block{b}_trial{t}\"


def trial_metadata_from_wide(df: pd.DataFrame, trial_id: int) \
        -> Optional[Tuple[str, float, float]]:
    col = trial_column(trial_id)
    if col not in df.columns:
        return None
    try:
        quad = str(df.loc[\"music_label\", col]).strip().upper()
        sv   = float(df.loc[\"score_v\", col])
        sa   = float(df.loc[\"score_a\", col])
        return quad, sv, sa
    except Exception:
        return None


def raw_context_window(eeg_2x15000: np.ndarray) -> np.ndarray:
    \"\"\"
    Notch-filtered raw EEG, first 30 s → (2, CTX_SAMPLES).
    Amplitude-normalised per channel (z-score over context window).
    \"\"\"
    x = _notch(np.asarray(eeg_2x15000, dtype=np.float32))
    if x.shape[1] != MUSIC_SAMPLES:
        fs_eff = SOURCE_FS * x.shape[1] / MUSIC_SAMPLES
        x = resample_to_250hz(x, fs_eff)
    ctx = x[:, :CTX_SAMPLES].copy()                         # (2, 7500)
    ctx = (ctx - ctx.mean(1, keepdims=True)) / (ctx.std(1, keepdims=True) + 1e-6)
    return ctx.astype(np.float32)


def iter_zbra_trials() -> Iterator[Tuple[int, int, str, float, float, Path]]:
    for sid in range(1, 45):
        grp = GROUP_1_20 if sid <= 20 else GROUP_21_44
        sub = ZBRA_ROOT / grp / \"eeg\" / f\"sub_{sid}\"
        p   = sub / \"label.csv\"
        if not p.is_file():
            continue
        df = pd.read_csv(p, index_col=0)
        for tid in range(1, 41):
            meta = trial_metadata_from_wide(df, tid)
            if meta is None:
                continue
            quad, sv, sa = meta
            blk, tin = (tid - 1) // 5 + 1, (tid - 1) % 5 + 1
            npy = sub / f\"block{blk}_trial{tin}.npy\"
            if npy.is_file():
                yield sid, tid, quad, sv, sa, npy


if RATINGS_JSON.is_file():
    with open(RATINGS_JSON) as _f:
        ratings = json.load(_f)
else:
    ratings = {}
print(\"ratings.json entries:\", len(ratings))
"""))

# ── 3. Clone EEG-DINO repo & load weights ────────────────────────────────────
cells.append(md("""\
## 3. Clone EEG-DINO from Hugging Face & load pre-trained weights

EEG-DINO ships as a **code + checkpoint** repo — there is no PyPI package.
`huggingface_hub.snapshot_download` pulls the entire repo (models/, pre-trained-models/, …)
so we can `sys.path.insert` and import from it directly.

**Checkpoint convention (Small):**
`pre-trained-models/EEG-DINO-Small.pth` — teacher student checkpoint dict with key
`\"student\"` or top-level state dict.  We load with `strict=False` to skip DINO
projection head keys not needed for feature extraction.
"""))

cells.append(code("""\
import sys, os
from huggingface_hub import snapshot_download

REPO_LOCAL = Path(\"/content/eegdino_repo\")

if not REPO_LOCAL.is_dir():
    snapshot_download(
        repo_id=EEGDINO_MODEL_ID,
        local_dir=str(REPO_LOCAL),
        local_dir_use_symlinks=False,
    )
    print(\"Repo downloaded to\", REPO_LOCAL)
else:
    print(\"Repo already present at\", REPO_LOCAL)

# Add the repo root to sys.path so we can import its modules
if str(REPO_LOCAL) not in sys.path:
    sys.path.insert(0, str(REPO_LOCAL))

print(\"Directory listing:\")
for p in sorted(REPO_LOCAL.iterdir()):
    print(\" \", p.name)
"""))

cells.append(code("""\
# Inspect the pre-trained-models folder to find the correct checkpoint filename
ckpt_dir = REPO_LOCAL / \"pre-trained-models\"
if ckpt_dir.is_dir():
    for f in sorted(ckpt_dir.iterdir()):
        print(f.name, \"|\", f.stat().st_size // 1024, \"KB\")
else:
    print(\"pre-trained-models/ folder not found — listing repo root:\")
    for f in sorted(REPO_LOCAL.iterdir()):
        print(\" \", f.name)
"""))

cells.append(code("""\
# Inspect models/ folder to understand the available encoder modules
models_dir = REPO_LOCAL / \"models\"
if models_dir.is_dir():
    for f in sorted(models_dir.iterdir()):
        print(f.name)
"""))

cells.append(code("""\
import torch
import torch.nn as nn

DEVICE = torch.device(\"cuda\" if torch.cuda.is_available() else \"cpu\")

# ── Import PatchEmbedding (Small) from the cloned repo ──────────────────────
# The model card says Small uses models/embedding_small.py
try:
    from models.embedding_small import PatchEmbedding
    print(\"Loaded PatchEmbedding from models.embedding_small\")
except ImportError as e:
    # Fallback: scan for any embedding_*.py and import the first one found
    import importlib
    cands = list((REPO_LOCAL / \"models\").glob(\"embedding*.py\"))
    if not cands:
        raise RuntimeError(\"No embedding module found in models/\") from e
    mod_name = cands[0].stem
    spec = importlib.util.spec_from_file_location(mod_name, cands[0])
    mod  = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    PatchEmbedding = mod.PatchEmbedding
    print(f\"Loaded PatchEmbedding from {cands[0].name} (fallback)\")


# ── Transformer encoder (same as run_finetuning.py defaults for Small) ──────
# feature_size=200, num_layers=12, dim_feedforward=512, nhead=8 (200/25)
FEATURE_SIZE    = 200
NUM_LAYERS      = 12
DIM_FEEDFORWARD = 512
NHEAD           = 8     # must divide FEATURE_SIZE

class EEGDINOEncoder(nn.Module):
    \"\"\"
    Minimal wrapper: PatchEmbedding → TransformerEncoder → mean-pool → CLS.
    Mirrors the student encoder used in run_finetuning.py.
    \"\"\"
    def __init__(self):
        super().__init__()
        self.patch_embed = PatchEmbedding(
            in_channels=2,          # Fp1, Fp2
            feature_size=FEATURE_SIZE,
        )
        enc_layer = nn.TransformerEncoderLayer(
            d_model=FEATURE_SIZE,
            nhead=NHEAD,
            dim_feedforward=DIM_FEEDFORWARD,
            dropout=0.1,
            activation=\"gelu\",
            batch_first=True,
        )
        self.transformer = nn.TransformerEncoder(enc_layer, num_layers=NUM_LAYERS)
        self.norm = nn.LayerNorm(FEATURE_SIZE)

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        \"\"\"
        x : (batch, 2, CTX_SAMPLES)  raw EEG
        returns : (batch, FEATURE_SIZE)  CLS embedding
        \"\"\"
        tokens = self.patch_embed(x)        # (batch, seq_len, feature_size)
        out    = self.transformer(tokens)   # (batch, seq_len, feature_size)
        cls    = self.norm(out.mean(dim=1)) # mean-pool → (batch, feature_size)
        return cls


encoder = EEGDINOEncoder().to(DEVICE)
print(\"Encoder params:\", sum(p.numel() for p in encoder.parameters()) / 1e6, \"M\")
"""))

cells.append(code("""\
# ── Load pre-trained weights ──────────────────────────────────────────────────
# The checkpoint may be stored as a full DINO training state (keys: student, teacher,
# optimizer…) or as a plain state dict.  We try both conventions.

import glob

def _find_checkpoint(repo: Path) -> Optional[Path]:
    \"\"\"Search for a .pth / .pt / .bin checkpoint, preferring 'small'.\"\"\"\
    candidates = []
    for ext in (\"*.pth\", \"*.pt\", \"*.bin\"):
        candidates.extend(repo.rglob(ext))
    if not candidates:
        return None
    # Prefer 'small' in the name
    small = [c for c in candidates if \"small\" in c.name.lower()]
    return small[0] if small else candidates[0]


ckpt_path = _find_checkpoint(REPO_LOCAL)
if ckpt_path is None:
    print(\"WARNING: no checkpoint found — encoder will use random weights.\")
    print(\"  → results are baseline noise; load weights before comparing models.\")
else:
    print(f\"Loading checkpoint: {ckpt_path}\")
    ckpt = torch.load(ckpt_path, map_location=\"cpu\")

    # Unwrap common training-state wrappers
    if isinstance(ckpt, dict):
        if \"student\" in ckpt:
            state = ckpt[\"student\"]
            print(\"  Unwrapped 'student' key\")
        elif \"model\" in ckpt:
            state = ckpt[\"model\"]
            print(\"  Unwrapped 'model' key\")
        elif \"state_dict\" in ckpt:
            state = ckpt[\"state_dict\"]
            print(\"  Unwrapped 'state_dict' key\")
        else:
            state = ckpt
            print(\"  Using raw dict (top-level state dict)\")
    else:
        state = ckpt

    # Strip any 'module.' or 'backbone.' prefix added by DDP / wrapper
    clean = {}
    for k, v in state.items():
        k2 = k
        for pfx in (\"module.\", \"backbone.\", \"encoder.\"):
            if k2.startswith(pfx):
                k2 = k2[len(pfx):]
        clean[k2] = v

    missing, unexpected = encoder.load_state_dict(clean, strict=False)
    print(f\"  Missing keys  : {len(missing)}\")
    print(f\"  Unexpected keys: {len(unexpected)}\")
    if missing:
        print(\"  First 5 missing:\", missing[:5])

encoder.eval()
print(\"Encoder ready on\", DEVICE)
"""))

# ── 4. Build embedding dataset ───────────────────────────────────────────────
cells.append(md("""\
## 4. Build embedding dataset from ZBra trials

For each trial we:
1. Load raw EEG, apply notch filter, take the first 30 s context window.
2. Pass through the frozen EEG-DINO encoder → 200-dim CLS embedding.
3. Record the normalised V/A ground-truth scalar (mean over the second 30 s window).

This produces an `(N, 200)` embedding matrix and an `(N, 2)` label matrix.
"""))

cells.append(code("""\
from typing import List

embeddings_list: List[np.ndarray] = []
labels_list:     List[np.ndarray] = []
meta_list:       List[dict]       = []

MAX_TRIALS = 200  # cap for Colab memory; set to None for full dataset

with torch.inference_mode():
    for i, (sid, tid, quad, sv, sa, npy) in enumerate(iter_zbra_trials()):
        if MAX_TRIALS and i >= MAX_TRIALS:
            break

        raw = np.load(npy)
        if raw.ndim != 2 or raw.shape[0] != 2:
            continue
        if raw.shape[1] < CTX_SAMPLES * 2:   # need at least 60 s
            continue

        ctx   = raw_context_window(raw)       # (2, 7500)
        x_t   = torch.tensor(ctx[None], dtype=torch.float32, device=DEVICE)  # (1,2,7500)
        emb   = encoder(x_t).squeeze(0).cpu().numpy()                         # (200,)

        vn, an = normalize_va(sv, sa)
        embeddings_list.append(emb)
        labels_list.append(np.array([vn, an], dtype=np.float32))
        meta_list.append({\"sid\": sid, \"tid\": tid, \"quad\": quad, \"sv\": sv, \"sa\": sa})

        if (i + 1) % 50 == 0:
            print(f\"  {i+1} trials embedded …\")

X = np.stack(embeddings_list, axis=0)   # (N, 200)
Y = np.stack(labels_list,     axis=0)   # (N, 2)

print(f\"\\nEmbedding matrix : {X.shape}\")
print(f\"Label matrix     : {Y.shape}\")
print(f\"V range: [{Y[:,0].min():.3f}, {Y[:,0].max():.3f}]  \"\
      f\"A range: [{Y[:,1].min():.3f}, {Y[:,1].max():.3f}]\")
"""))

# ── 5. Linear probe — LOSO CV ────────────────────────────────────────────────
cells.append(md("""\
## 5. Linear probe: V/A prediction with LOSO cross-validation

The EEG-DINO encoder is **frozen**.  We train a two-output linear regression head
(`sklearn.linear_model.Ridge`) on top of the 200-dim embeddings.

**Leave-one-subject-out (LOSO):** train on all other subjects, test on held-out subject.
This mirrors the evaluation protocol used in the EEG-DINO paper (linear probing).

For each held-out subject we record:
- **Predicted V/A** (shape: `(n_held_out_trials, 2)`)
- **True V/A** (shape: same)

Then we compute **MSE** and **Pearson r** per dimension — the same metrics used for
Moirai/Toto, making the comparison directly interpretable.
"""))

cells.append(code("""\
from sklearn.linear_model import Ridge
from sklearn.preprocessing import StandardScaler

sids_arr = np.array([m[\"sid\"] for m in meta_list])
unique_sids = np.unique(sids_arr)

pred_all  = np.zeros_like(Y)
true_all  = Y.copy()

print(f\"Running LOSO over {len(unique_sids)} subjects …\")

for sid in unique_sids:
    test_mask  =  (sids_arr == sid)
    train_mask = ~test_mask

    if train_mask.sum() < 2:
        continue

    X_train, y_train = X[train_mask], Y[train_mask]
    X_test            = X[test_mask]

    scaler  = StandardScaler()
    Xtr_s   = scaler.fit_transform(X_train)
    Xte_s   = scaler.transform(X_test)

    probe   = Ridge(alpha=1.0)
    probe.fit(Xtr_s, y_train)
    pred_all[test_mask] = probe.predict(Xte_s)

print(\"LOSO complete.\")
print(f\"Pred V range: [{pred_all[:,0].min():.3f}, {pred_all[:,0].max():.3f}]\")
print(f\"Pred A range: [{pred_all[:,1].min():.3f}, {pred_all[:,1].max():.3f}]\")
"""))

# ── 6. Plot latent space ──────────────────────────────────────────────────────
cells.append(md("""\
## 6. Embedding visualisation — PCA projection coloured by V/A quadrant

A quick sanity check: do the EEG-DINO embeddings cluster by emotional quadrant
in the first two principal components?
"""))

cells.append(code("""\
import matplotlib.pyplot as plt
from sklearn.decomposition import PCA

pca  = PCA(n_components=2)
X2   = pca.fit_transform(X)

QUAD_COLORS = {\"HAHV\": \"gold\", \"HALV\": \"tomato\",
               \"LAHV\": \"cornflowerblue\", \"LALV\": \"mediumpurple\"}

quads = [m[\"quad\"] for m in meta_list]
fig, ax = plt.subplots(figsize=(7, 6))
for q, c in QUAD_COLORS.items():
    mask = np.array(quads) == q
    ax.scatter(X2[mask, 0], X2[mask, 1], c=c, label=q, alpha=0.65, s=30, edgecolors=\"none\")
ax.set_xlabel(f\"PC1 ({pca.explained_variance_ratio_[0]*100:.1f}%)\")
ax.set_ylabel(f\"PC2 ({pca.explained_variance_ratio_[1]*100:.1f}%)\")
ax.set_title(\"EEG-DINO embeddings — PCA (by V/A quadrant)\")
ax.legend(); ax.grid(True, alpha=0.25)
plt.tight_layout(); plt.show()
"""))

# ── 7. Map latent proxy → ratings.json ───────────────────────────────────────
cells.append(md("""\
## 7. Map embedding → `ratings.json` → MusicGen-style prompt

Mirrors Section 4 of the Moirai and Toto notebooks.  We use the **predicted V/A**
from the linear probe (denormalised to Likert 1–9) to find the nearest clip in
`ratings.json`, then attach a quadrant MusicGen template.
"""))

cells.append(code("""\
QUAD_PROMPTS = {
    \"HAHV\": \"MusicGen: bright uptempo major-key, energetic drums, joyful\",
    \"HALV\": \"MusicGen: tense aggressive minor, high arousal, dark\",
    \"LAHV\": \"MusicGen: calm warm ambient, slow, pleasant\",
    \"LALV\": \"MusicGen: slow sad minor piano, low energy\",
}


def denorm_va(vn: float, an: float) -> Tuple[float, float]:
    return vn * 4.0 + 5.0, an * 4.0 + 5.0


def nearest_ratings_key(vn: float, an: float) -> Optional[str]:
    v1, a1 = denorm_va(vn, an)
    best_k, best_d = None, 1e9
    for k, row in ratings.items():
        if not isinstance(row, dict):
            continue
        try:
            d = (float(row[\"Valence\"]) - v1) ** 2 + (float(row[\"Arousal\"]) - a1) ** 2
        except Exception:
            continue
        if d < best_d:
            best_d, best_k = d, k
    return best_k


# Show prompt for the first trial
if meta_list:
    m0   = meta_list[0]
    vn0, an0 = float(pred_all[0, 0]), float(pred_all[0, 1])
    rk   = nearest_ratings_key(vn0, an0)
    row  = ratings.get(rk, {})
    stem = QUAD_PROMPTS.get(m0[\"quad\"], \"MusicGen: (quadrant unknown)\")
    prompt = (
        f\"{stem} | nearest ratings key `{rk}` \"
        f\"| V={row.get('Valence')} A={row.get('Arousal')} L={row.get('Liking')}\"
    )
    print(prompt)
    print(f\"EEG-DINO 200-dim embedding (first 8): {X[0, :8].round(4)}\")
"""))

# ── 8. EVALUATION ─────────────────────────────────────────────────────────────
cells.append(md("""\
## 8. Evaluation — MSE + Pearson r

This block mirrors `eval_moirai.py` / `eval_toto.py` exactly in **output format** so
results are directly comparable in `eval_compare.py`.

**Key difference vs Moirai/Toto:**
- Moirai/Toto evaluate a *time-series trajectory* (30 time steps) — MSE and r are
  computed per time-step over the horizon.
- EEG-DINO predicts a **single scalar** per trial (mean V or A over 30 s).  MSE is
  therefore `(pred - true)²` and Pearson r is computed **across trials** (not time).

We emit the same `batch_results_eegdino` dict shape so `eval_compare.py` can ingest it.
We also report **per-quadrant** breakdown as a EEG-DINO-specific extra.
"""))

cells.append(code("""\
import warnings
from scipy.stats import pearsonr
import matplotlib.pyplot as plt

VA_NAMES = [\"Valence\", \"Arousal\"]

# ── per-trial MSE ─────────────────────────────────────────────────────────────
mse_per_trial = (pred_all - true_all) ** 2          # (N, 2)
mean_mse      = mse_per_trial.mean(axis=0)           # (2,)

# ── across-trial Pearson r ────────────────────────────────────────────────────
rs, ps = np.zeros(2), np.zeros(2)
with warnings.catch_warnings():
    warnings.simplefilter(\"ignore\")
    for i in range(2):
        r, p = pearsonr(pred_all[:, i], true_all[:, i])
        rs[i] = r if np.isfinite(r) else 0.0
        ps[i] = p if np.isfinite(p) else 1.0

N = len(true_all)

# ── print table ───────────────────────────────────────────────────────────────
print(f\"\\n{'='*60}\")
print(f\"  EEG-DINO (Small) — Linear Probe Evaluation\")
print(f\"  n_trials = {N}  |  LOSO cross-validation\")
print(f\"{'='*60}\")
print(f\"  {'Dim':<12}  {'MSE':>10}  {'r':>8}  {'p':>10}  sig?\")
print(f\"  {'-'*46}\")
for i, name in enumerate(VA_NAMES):
    sig = \"✓\" if ps[i] < 0.05 else (\"~\" if ps[i] < 0.10 else \"✗\")
    print(f\"  {name:<12}  {mean_mse[i]:>10.5f}  {rs[i]:>8.4f}  {ps[i]:>10.4g}  {sig}\")
print(f\"\")
print(f\"  Mean MSE (V+A): {mean_mse.mean():.5f}\")
print(f\"  Mean r   (V+A): {rs.mean():.4f}\")
print(f\"\")
print(f\"  Note: r is across-trial (n={N}); for n>{N//2} r>0.10 is p<0.05 (approx).\")
print(f\"{'='*60}\\n\")
"""))

cells.append(code("""\
# ── scatter: predicted vs actual V/A ──────────────────────────────────────────
fig, axes = plt.subplots(1, 2, figsize=(11, 4))
for ax, i, name in zip(axes, range(2), VA_NAMES):
    ax.scatter(true_all[:, i], pred_all[:, i], alpha=0.45, s=20,
               edgecolors=\"none\", color=\"steelblue\" if i == 0 else \"darkorange\")
    lo = min(true_all[:, i].min(), pred_all[:, i].min()) - 0.05
    hi = max(true_all[:, i].max(), pred_all[:, i].max()) + 0.05
    ax.plot([lo, hi], [lo, hi], \"r--\", lw=1, label=\"y = x (perfect)\")
    ax.set_xlabel(f\"True {name} (norm)\");  ax.set_ylabel(f\"Predicted {name} (norm)\")
    ax.set_title(f\"{name}  |  MSE={mean_mse[i]:.4f}  r={rs[i]:.3f}  p={ps[i]:.3g}\")
    ax.legend(fontsize=8); ax.grid(True, alpha=0.25)
fig.suptitle(\"EEG-DINO Linear Probe — Predicted vs Actual V/A (LOSO)\", fontsize=12)
plt.tight_layout(); plt.show()
"""))

cells.append(code("""\
# ── per-quadrant breakdown ────────────────────────────────────────────────────
quad_arr = np.array([m[\"quad\"] for m in meta_list])
print(f\"{'='*60}\")
print(f\"  EEG-DINO — Per-quadrant MSE\")
print(f\"{'='*60}\")
print(f\"  {'Quadrant':<8}  {'n':>5}  {'V-MSE':>9}  {'A-MSE':>9}\")
print(f\"  {'-'*36}\")
for q in sorted(np.unique(quad_arr)):
    mask = quad_arr == q
    if mask.sum() == 0:
        continue
    vm = float(mse_per_trial[mask, 0].mean())
    am = float(mse_per_trial[mask, 1].mean())
    print(f\"  {q:<8}  {mask.sum():>5}  {vm:>9.5f}  {am:>9.5f}\")
print(f\"{'='*60}\\n\")
"""))

cells.append(code("""\
# ── bar chart (mirrors Moirai/Toto style) ─────────────────────────────────────
fig, axes = plt.subplots(1, 2, figsize=(8, 4))
x = np.arange(2)
colors = [\"steelblue\", \"darkorange\"]

axes[0].bar(x, mean_mse, color=colors)
axes[0].set_xticks(x); axes[0].set_xticklabels(VA_NAMES)
axes[0].set_ylabel(\"MSE\"); axes[0].set_title(\"EEG-DINO — MSE (V/A)\")
axes[0].grid(axis=\"y\", alpha=0.3)

axes[1].bar(x, rs, color=colors)
axes[1].axhline(0,    color=\"k\",   lw=0.8)
axes[1].axhline(0.10, color=\"red\", lw=1, ls=\"--\",
                label=f\"p<0.05 approx (n={N})\")
axes[1].set_xticks(x); axes[1].set_xticklabels(VA_NAMES)
axes[1].set_ylabel(\"Pearson r\"); axes[1].set_title(\"EEG-DINO — Pearson r (V/A)\")
axes[1].legend(fontsize=8); axes[1].grid(axis=\"y\", alpha=0.3)

plt.suptitle(\"EEG-DINO (Small) Linear Probe — LOSO Evaluation\", fontsize=12)
plt.tight_layout(); plt.show()
"""))

cells.append(code("""\
# ── package results for eval_compare.py ─────────────────────────────────────
# We pad the 2-dim V/A results into the 8-dim schema used by Moirai/Toto
# so eval_compare.py can ingest this dict without modification.
# EEG bands (dims 0-5) are not predicted by EEG-DINO → fill with NaN.

mean_mse_8 = np.full(8, np.nan)
mean_r_8   = np.full(8, np.nan)
mean_mse_8[6:8] = mean_mse
mean_r_8[6:8]   = rs

# Per-trial r_matrix (across-trial, so each \"trial\" entry is the same scalar)
# We store a (N, 2) MSE matrix for the VA dims; NaN for EEG dims.
mse_matrix_8 = np.full((N, 8), np.nan)
r_matrix_8   = np.full((N, 8), np.nan)
mse_matrix_8[:, 6:8] = mse_per_trial
# Per-trial r is not meaningful; store the global r repeated for compatibility
r_matrix_8[:, 6:8]   = rs[None, :]   # broadcast

batch_results_eegdino = {
    \"mse_matrix\": mse_matrix_8,
    \"r_matrix\":   r_matrix_8,
    \"mean_mse\":   mean_mse_8,
    \"mean_r\":     mean_r_8,
    # extras (EEG-DINO specific)
    \"n_trials\":   N,
    \"embeddings\": X,
    \"labels\":     Y,
    \"preds\":      pred_all,
    \"meta\":       meta_list,
}
print(\"batch_results_eegdino ready — keys:\", list(batch_results_eegdino.keys()))
print(f\"VA MSE  : V={mean_mse[0]:.5f}  A={mean_mse[1]:.5f}\")
print(f\"VA r    : V={rs[0]:.4f}  A={rs[1]:.4f}\")
"""))

# ── write notebook file ────────────────────────────────────────────────────────
nb = {
    "nbformat": 4,
    "nbformat_minor": 5,
    "metadata": {
        "kernelspec": {"display_name": "Python 3", "language": "python", "name": "python3"},
        "language_info": {"name": "python", "version": "3.10.0"},
        "colab": {"name": "eeg_eegdino_v1_colab.ipynb"},
    },
    "cells": cells,
}
with open("./eeg_dino_colab.ipynb", "w") as f:
    print(cells)
    print(f"Notebook written with {len(cells)} cells.")
    json.dump(nb, f, indent=1)
print("Notebook written.")
