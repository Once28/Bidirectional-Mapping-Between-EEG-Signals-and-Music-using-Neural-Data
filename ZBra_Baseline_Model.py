import os
import json
import torch
import torch.nn as nn
import torch.optim as optim
import numpy as np
import pandas as pd
import librosa
from pathlib import Path
from scipy.signal import iirnotch, sosfilt, butter, sosfiltfilt
from torch.utils.data import Dataset, DataLoader

# ==============================================================================
# LOSS WEIGHTS — single source of truth (FIX: was duplicated with different
# values in train_step() vs the training loop)
# ==============================================================================
W_CLF   = 0.5   # Weight on emotion classification loss
W_ALIGN = 0.1   # Weight on latent-space alignment loss

# ==============================================================================
# 1. FEATURE EXTRACTION
# ==============================================================================

def hz_to_bin(hz, n_samples, fs):
    """Convert a frequency in Hz to the nearest rfft bin index."""
    return int(hz * n_samples / fs)


def preprocess_eeg(eeg_signal, fs=250):
    """
    Apply a 50 Hz notch filter to remove powerline noise.

    The ZBra dataset was released WITHOUT a notch filter applied (only
    bandpass 0.1-45 Hz and resampling to 250 Hz were done by the authors).
    Powerline interference at 50 Hz sits inside the gamma band (30-45 Hz)
    and will inflate gamma power features if left untreated.

    Uses a 2nd-order IIR notch (Q=30) applied with zero-phase forward-
    backward filtering (sosfiltfilt) so there is no phase distortion.

    Parameters
    ----------
    eeg_signal : np.ndarray, shape (2, 15000)
    fs         : int, sampling frequency in Hz (250 for ZBra)

    Returns
    -------
    np.ndarray, shape (2, 15000), filtered signal
    """
    # Quality factor Q=30 gives a narrow notch (~1.7 Hz wide at -3 dB)
    # centred on 50 Hz — aggressive enough to kill powerline noise without
    # eating into the surrounding gamma band.
    b, a = iirnotch(w0=50.0, Q=30.0, fs=fs)
    from scipy.signal import tf2sos
    sos = tf2sos(b, a)
    return sosfiltfilt(sos, eeg_signal, axis=1).astype(np.float32)


def extract_eeg_features(eeg_signal, fs=250):
    """
    Applies notch filtering then transforms (2, 15000) EEG into a 20-dim
    feature vector.
    5 band-power features per channel (2 ch = 10) + per-channel variance (2)
    + alpha asymmetry (1) + theta/alpha ratio per channel (2) + zeros pad to 20.

    Band indices are derived from Hz values (not raw bin numbers).
    With fs=250 and n=15000 each bin = 250/15000 ≈ 0.0167 Hz.

    Channel order (ZBra): ch0 = Fp1 (left), ch1 = Fp2 (right), ref = A1.
    """
    # Remove 50 Hz powerline noise before computing any spectral features
    eeg_signal = preprocess_eeg(eeg_signal, fs=fs)

    n = eeg_signal.shape[1]
    features = []

    for ch in range(eeg_signal.shape[0]):
        fft_vals = np.abs(np.fft.rfft(eeg_signal[ch]))

        # Canonical EEG frequency bands (Hz)
        delta = fft_vals[hz_to_bin(0.5, n, fs) : hz_to_bin(4,  n, fs)]
        theta = fft_vals[hz_to_bin(4,   n, fs) : hz_to_bin(8,  n, fs)]
        alpha = fft_vals[hz_to_bin(8,   n, fs) : hz_to_bin(13, n, fs)]
        beta  = fft_vals[hz_to_bin(13,  n, fs) : hz_to_bin(30, n, fs)]
        gamma = fft_vals[hz_to_bin(30,  n, fs) : hz_to_bin(45, n, fs)]

        features.extend([
            np.mean(delta) if len(delta) else 0.0,
            np.mean(theta) if len(theta) else 0.0,
            np.mean(alpha) if len(alpha) else 0.0,
            np.mean(beta)  if len(beta)  else 0.0,
            np.mean(gamma) if len(gamma) else 0.0,
        ])

    # Per-channel variance (2 values)
    features.extend(np.var(eeg_signal, axis=1).tolist())

    # Alpha asymmetry: ln(alpha_right) - ln(alpha_left)  (1 value)
    alpha_l = np.mean(np.abs(np.fft.rfft(eeg_signal[0]))[hz_to_bin(8, n, fs):hz_to_bin(13, n, fs)])
    alpha_r = np.mean(np.abs(np.fft.rfft(eeg_signal[1]))[hz_to_bin(8, n, fs):hz_to_bin(13, n, fs)])
    features.append(np.log(alpha_r + 1e-8) - np.log(alpha_l + 1e-8))

    # Theta/alpha ratio per channel (2 values)  — useful arousal proxy
    for ch in range(eeg_signal.shape[0]):
        fft_ch = np.abs(np.fft.rfft(eeg_signal[ch]))
        t = np.mean(fft_ch[hz_to_bin(4, n, fs):hz_to_bin(8,  n, fs)])
        a = np.mean(fft_ch[hz_to_bin(8, n, fs):hz_to_bin(13, n, fs)])
        features.append(t / (a + 1e-8))

    # Pad to exactly 20 dims
    features = features[:20]
    features.extend([0.0] * (20 - len(features)))
    return np.array(features, dtype=np.float32)


def extract_music_features(wav_path):
    """
    Transforms a .wav file into a 32-dim feature vector.
    20 MFCCs (timbre/arousal) + 12 chroma (valence/harmony) = 32.
    Tempo is excluded to keep dims exact at 32 without truncation.
    """
    y, sr = librosa.load(wav_path, duration=60.0)
    mfcc   = librosa.feature.mfcc(y=y, sr=sr, n_mfcc=20)    # (20, T)
    chroma = librosa.feature.chroma_stft(y=y, sr=sr)         # (12, T)

    feats = np.concatenate([
        np.mean(mfcc,   axis=1),   # 20
        np.mean(chroma, axis=1),   # 12
    ])  # exactly 32
    return feats.astype(np.float32)


# ==============================================================================
# 2. DATASET LOADER (ZBra — open_access layout)
# ==============================================================================

class ZBraDataset(Dataset):
    """
    Loads ZBra EEG trials and matching audio features.

    Actual directory layout (ZBra_Music/open_access/):
        music/
            HAHV/   ← .wav files (label 0)
            HALV/   ← .wav files (label 1)
            LAHV/   ← .wav files (label 2)
            LALV/   ← .wav files (label 3)
        ratings.json
        sub_1_20/
            eeg/
                sub_1/   … sub_20/   ← block1_trial1.npy …
        sub_21_44/
            eeg/
                sub_21/  … sub_44/   ← block1_trial1.npy …
        sub_info.csv

    The music label is derived from the emotion folder the .wav lives in, so
    each (subject, trial) sample is paired with a random .wav drawn from the
    matching emotion class (consistent label, varied acoustic stimulus).

    Parameters
    ----------
    root_dir     : path to ZBra_Music/open_access/
    subject_ids  : list of ints, e.g. list(range(1, 21)) for subjects 1-20
    ratings_json : path to ratings.json relative to root_dir; used to map
                   trial_id → emotion quadrant when available.
    """

    LABEL_MAP    = {"HAHV": 0, "HALV": 1, "LAHV": 2, "LALV": 3}
    LABEL_NAMES  = {0: "HAHV", 1: "HALV", 2: "LAHV", 3: "LALV"}

    # Which group folder each subject number lives in
    GROUP_1_20  = "sub_1_20"
    GROUP_21_44 = "sub_21_44"

    def __init__(self, root_dir, subject_ids, ratings_json="ratings.json"):
        self.root_dir    = Path(root_dir)
        self.subject_ids = subject_ids
        self.samples     = []          # list of (subject_id, trial_id, label)

        # ── Load emotion labels from ratings.json ──────────────────────────────
        # ratings.json is expected to map trial_id (str) → emotion string, e.g.:
        #   {"1": "HAHV", "2": "HALV", ...}
        # Adjust the parsing below if your JSON has a different schema.
        ratings_path = self.root_dir / ratings_json
        if ratings_path.exists():
            with open(ratings_path) as f:
                raw = json.load(f)
            # Normalise: keys may be ints or strings, values may be ints or names
            self._trial_label = {}
            for k, v in raw.items():
                tid = int(k)
                lbl = self.LABEL_MAP[v] if isinstance(v, str) else int(v)
                self._trial_label[tid] = lbl
        else:
            print(
                f"[WARNING] {ratings_path} not found. "
                "Labels will default to 0 (HAHV) for all trials. "
                "Provide ratings.json for meaningful classification."
            )
            self._trial_label = {}

        # ── Pre-index all .wav files by emotion class ──────────────────────────
        # music/HAHV/*.wav, music/HALV/*.wav, etc.
        self._music_pool: dict[int, list[Path]] = {i: [] for i in range(4)}
        music_root = self.root_dir / "music"
        for emotion, label_idx in self.LABEL_MAP.items():
            folder = music_root / emotion
            if folder.exists():
                wavs = sorted(folder.glob("*.wav"))
                self._music_pool[label_idx] = wavs
                print(f"  [music] {emotion}: {len(wavs)} .wav files found")
            else:
                print(f"  [WARNING] Music folder not found: {folder}")

        self._prepare_data()

    # ── Helper: resolve which group folder a subject lives in ──────────────────
    def _subject_path(self, subject_id: int) -> Path:
        """Return  root/sub_1_20/eeg/sub_N  or  root/sub_21_44/eeg/sub_N."""
        group = self.GROUP_1_20 if subject_id <= 20 else self.GROUP_21_44
        return self.root_dir / group / "eeg" / f"sub_{subject_id}"

    def _prepare_data(self):
        """
        Build the flat samples list.  Only add a (subject, trial) pair when
        the EEG file actually exists, so __len__ is always accurate.
        """
        for sid in self.subject_ids:
            sub_eeg_dir = self._subject_path(sid)
            if not sub_eeg_dir.exists():
                print(f"[WARNING] EEG directory not found: {sub_eeg_dir} — skipping subject {sid}")
                continue
            for trial_id in range(1, 41):    # ZBra has 40 trials per subject
                block          = (trial_id - 1) // 5 + 1
                trial_in_block = (trial_id - 1) % 5 + 1
                npy_path = sub_eeg_dir / f"block{block}_trial{trial_in_block}.npy"
                if npy_path.exists():
                    label = self._trial_label.get(trial_id, 0)
                    self.samples.append((sid, trial_id, label, npy_path))
                # Missing .npy files are silently skipped here (logged at scan time)

        print(f"[dataset] {len(self.samples)} valid (subject, trial) pairs loaded.")

    def __len__(self):
        return len(self.samples)

    def __getitem__(self, idx):
        sid, trial_id, label, npy_path = self.samples[idx]

        # ── EEG ────────────────────────────────────────────────────────────────
        try:
            eeg_raw = np.load(npy_path).astype(np.float32)   # expected (2, 15000)
        except Exception as e:
            print(f"[WARNING] Could not load {npy_path}: {e}. Using zeros.")
            eeg_raw = np.zeros((2, 15000), dtype=np.float32)

        eeg_feats = torch.from_numpy(extract_eeg_features(eeg_raw))  # (20,)

        # ── Music ──────────────────────────────────────────────────────────────
        # Pick a .wav from the pool that matches this trial's emotion label.
        # Using trial_id as a deterministic seed gives consistent pairing across
        # epochs while still covering the full audio pool over a dataset pass.
        wav_pool = self._music_pool.get(label, [])
        if wav_pool:
            wav_path = wav_pool[trial_id % len(wav_pool)]
            try:
                music_feats = torch.from_numpy(extract_music_features(wav_path))
            except Exception as e:
                print(f"[WARNING] Could not load {wav_path}: {e}. Using zeros.")
                music_feats = torch.zeros(32)
        else:
            print(f"[WARNING] No .wav files for label {self.LABEL_NAMES[label]}. Using zeros.")
            music_feats = torch.zeros(32)

        return eeg_feats, music_feats, torch.tensor(label, dtype=torch.long)


# ==============================================================================
# 3. BIDIRECTIONAL MODEL
# ==============================================================================

class BidirectionalResearchModel(nn.Module):
    """
    Shared latent-space model for bidirectional EEG ↔ Music translation.

    FIX: Encoders and decoders now include a hidden layer with ReLU activation.
    Single Linear layers meant the latent space was a pure linear projection,
    giving the model no capacity to learn nonlinear EEG–music relationships.
    """

    def __init__(self, eeg_dim=20, music_dim=32, latent_dim=64):
        super().__init__()

        hidden = latent_dim * 2  # 128

        # Encoders: input → hidden → latent
        self.eeg_encoder = nn.Sequential(
            nn.Linear(eeg_dim,  hidden), nn.ReLU(),
            nn.Linear(hidden,   latent_dim),
        )
        self.music_encoder = nn.Sequential(
            nn.Linear(music_dim, hidden), nn.ReLU(),
            nn.Linear(hidden,    latent_dim),
        )

        # Decoders: latent → hidden → output
        self.eeg_decoder = nn.Sequential(
            nn.Linear(latent_dim, hidden), nn.ReLU(),
            nn.Linear(hidden,     eeg_dim),
        )
        self.music_decoder = nn.Sequential(
            nn.Linear(latent_dim, hidden), nn.ReLU(),
            nn.Linear(hidden,     music_dim),
        )

        # Emotion classifier head
        self.classifier = nn.Sequential(
            nn.Linear(latent_dim, 32),
            nn.ReLU(),
            nn.Linear(32, 4),   # 4 ZBra quadrants
        )

    def forward(self, eeg=None, music=None, mode="eeg2music"):
        if mode == "eeg2music":
            z = self.eeg_encoder(eeg)
            return self.music_decoder(z), z
        elif mode == "music2eeg":
            z = self.music_encoder(music)
            return self.eeg_decoder(z), z
        elif mode == "classify":
            z = self.eeg_encoder(eeg) if eeg is not None else self.music_encoder(music)
            return self.classifier(z), z
        else:
            raise ValueError(f"Unknown mode: {mode!r}")


# ==============================================================================
# 4. SETUP
# ==============================================================================

device = torch.device("cuda" if torch.cuda.is_available() else "cpu")

# FIX: Only one model instantiation, using the proper device fallback.
model = BidirectionalResearchModel(eeg_dim=20, music_dim=32, latent_dim=64).to(device)

# --- Datasets & loaders ---------------------------------------------------------
# Subjects 1-44 split across two group folders (handled inside ZBraDataset).
# Adjust the split below to match your desired train/test partition.
ROOT_DIR       = "ZBra_Music/open_access"   # path to the open_access folder
train_subjects = list(range(1,  40))        # subjects 1-39
test_subjects  = list(range(40, 45))        # subjects 40-44

train_dataset = ZBraDataset(root_dir=ROOT_DIR, subject_ids=train_subjects)
test_dataset  = ZBraDataset(root_dir=ROOT_DIR, subject_ids=test_subjects)

train_loader = DataLoader(train_dataset, batch_size=32, shuffle=True,  num_workers=0)
test_loader  = DataLoader(test_dataset,  batch_size=32, shuffle=False, num_workers=0)

# --- Optimizer & losses ---------------------------------------------------------
# Adam handles differing feature scales better than SGD via adaptive learning rates.
optimizer = optim.Adam(model.parameters(), lr=1e-3, weight_decay=1e-5)

criterion_recon = nn.MSELoss()         # Continuous feature reconstruction
criterion_clf   = nn.CrossEntropyLoss()  # 4-class emotion classification

# ==============================================================================
# 5. TRAINING LOOP
# ==============================================================================
# FIX: Removed the dead train_step() function that was never called and had
# different loss weights (0.2 align, 0.5× clf) vs the inline loop (0.1 align,
# 1.0× clf). All logic lives here now, weights are defined at the top of the file.

epochs = 50
best_val_err = float("inf")

print(f"Starting training on {device}...")
print(f"  Train samples : {len(train_dataset)}")
print(f"  Test  samples : {len(test_dataset)}")
print(f"  Loss weights  : W_CLF={W_CLF}, W_ALIGN={W_ALIGN}")
print("-" * 50)

for epoch in range(epochs):
    # ── Training ──────────────────────────────────────────────────────────────
    model.train()
    running_loss  = 0.0
    correct_preds = 0
    total_samples = 0

    for eeg_batch, music_batch, label_batch in train_loader:
        eeg_batch   = eeg_batch.to(device)
        music_batch = music_batch.to(device)
        label_batch = label_batch.to(device)

        optimizer.zero_grad()

        # Path A: EEG → latent → Music prediction
        music_pred, z_eeg   = model(eeg=eeg_batch,   mode="eeg2music")
        # Path B: Music → latent → EEG prediction
        eeg_pred,   z_music = model(music=music_batch, mode="music2eeg")
        # Path C: EEG latent → emotion logits
        emotion_logits, _   = model(eeg=eeg_batch,   mode="classify")

        # Individual losses
        loss_recon_music = criterion_recon(music_pred,    music_batch)
        loss_recon_eeg   = criterion_recon(eeg_pred,      eeg_batch)
        loss_clf         = criterion_clf(emotion_logits,  label_batch)
        # Alignment: push z_eeg and z_music toward the same point in latent space
        loss_align       = criterion_recon(z_eeg,         z_music)

        total_loss = (
            loss_recon_music
            + loss_recon_eeg
            + W_CLF   * loss_clf
            + W_ALIGN * loss_align
        )

        total_loss.backward()

        # FIX: Gradient clipping prevents exploding gradients from the combined
        # multi-objective loss, especially during early training epochs.
        torch.nn.utils.clip_grad_norm_(model.parameters(), max_norm=1.0)

        optimizer.step()

        running_loss += total_loss.item()
        _, predicted  = torch.max(emotion_logits.data, 1)
        total_samples += label_batch.size(0)
        correct_preds += (predicted == label_batch).sum().item()

    # ── Validation ────────────────────────────────────────────────────────────
    model.eval()
    val_recon_eeg  = 0.0
    val_correct    = 0
    val_total      = 0

    with torch.no_grad():
        for veeg, vmus, vlab in test_loader:
            veeg = veeg.to(device)
            vmus = vmus.to(device)
            vlab = vlab.to(device)

            # Reconstruction: can we predict EEG from unseen music?
            pred_eeg, _ = model(music=vmus, mode="music2eeg")
            val_recon_eeg += criterion_recon(pred_eeg, veeg).item()

            # FIX: Also evaluate classification accuracy on the test set —
            # the original loop only checked reconstruction, never classification.
            val_logits, _ = model(eeg=veeg, mode="classify")
            _, val_preds  = torch.max(val_logits, 1)
            val_correct  += (val_preds == vlab).sum().item()
            val_total    += vlab.size(0)

    epoch_train_acc = 100.0 * correct_preds / total_samples
    avg_val_recon   = val_recon_eeg / len(test_loader)
    epoch_val_acc   = 100.0 * val_correct / val_total if val_total > 0 else 0.0

    # FIX: Save checkpoint whenever val reconstruction improves — the original
    # code had no checkpointing, so any crash or overfitting lost all weights.
    if avg_val_recon < best_val_err:
        best_val_err = avg_val_recon
        torch.save(model.state_dict(), "best_model.pt")

    if (epoch + 1) % 5 == 0:
        print(f"Epoch [{epoch+1:02d}/{epochs}]")
        print(f"  Train  — Loss: {running_loss/len(train_loader):.4f} | Acc: {epoch_train_acc:.2f}%")
        print(f"  Val    — EEG Recon Err: {avg_val_recon:.4f} | Clf Acc: {epoch_val_acc:.2f}%")
        print(f"  Best val recon so far : {best_val_err:.4f}  (saved to best_model.pt)")
        print("-" * 50)

print("Training complete.")
print(f"Best Music-to-EEG mapping error: {best_val_err:.4f}")

# Reload best weights for inference
model.load_state_dict(torch.load("best_model.pt", map_location=device))
print("Best checkpoint reloaded.")

# --- How to interpret the losses ------------------------------------------------
# loss_recon_music high  → model doesn't yet understand the music features
# loss_recon_eeg high    → model doesn't yet understand the EEG features
# loss_clf high          → 20-dim EEG features don't carry enough emotion signal
# loss_align high        → latent spaces haven't converged; the "bridge" is broken


# ==============================================================================
# 6. INFERENCE HELPERS
# ==============================================================================

def predict_brain_response(music_features_32dim):
    """Given a 32-dim music feature vector, return the predicted 20-dim EEG features."""
    model.eval()
    with torch.no_grad():
        m_input = torch.tensor(music_features_32dim, dtype=torch.float32).unsqueeze(0).to(device)
        predicted_eeg, _ = model(music=m_input, mode="music2eeg")
    return predicted_eeg.cpu().numpy()


def run_prediction_cycle(music_wav_path):
    """End-to-end: load a .wav file and print the predicted alpha power."""
    music_feats   = extract_music_features(music_wav_path)
    predicted_eeg = predict_brain_response(music_feats)
    print(f"Predicted Alpha Power (Fp1): {predicted_eeg[0, 2]:.4f}")
    return predicted_eeg
