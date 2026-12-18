# ZBra Comparative Analysis: Many-to-One Temporal Forecasting

---

## 1. Comparison Logic: How to Interpret Δ(MA → DINO)

### The measurement framework

All three models share an identical evaluation surface: **MSE and Pearson ρ per EEG feature**, computed on the same held-out test subjects (sub_40–44), over the same 20-dim EEG target vector. This makes Δ values directly interpretable without normalisation or conversion.

The reference point is the **MA Baseline MSE (floor)**. Every Δ is signed:
- Negative Δ means the model *beats* the floor (better)
- Positive Δ means the model *fails to beat* the floor (worse)

```
Δ(MAE)  = MAE_MSE  − MA_MSE
Δ(DINO) = DINO_MSE − MA_MSE
```

### Decision tree for interpreting results

**Case A — DINO ≪ MA and MAE ≪ MA (both beat the floor)**  
Both temporal ordering (MAE's Conv1d) and the DINO context add signal.  
The brain's EEG response to music is non-linear and informed by its current state.  
*Next step:* combine MAE's window encoder with DINO context in a single model.

**Case B — DINO ≪ MA but MAE ≈ MA**  
The DINO context (current brain state) is informative, but the *sequence order* within the window is not: the music mean is sufficient as an acoustic summary.  
*Implication:* migraine models should incorporate an EEG state estimator, not a more complex music encoder.

**Case C — MAE ≪ MA but DINO ≈ MA**  
Sequential order within the music window matters (Conv1d captures patterns that mean-collapse destroys), but the DINO domain transfer from clinical to frontal music-listening EEG fails.  
*Implication:* fine-tune the last DINO layers on ZBra data.

**Case D — MA ≤ MAE and MA ≤ DINO (MA wins)**  
This is the most informative outcome (see Section 3).

---

### Pearson ρ supplement to MSE

MSE is dominated by large-magnitude features (band powers are order-of-magnitude larger than asymmetry ratios). Pearson ρ is scale-invariant and directly measures whether the model's *ranking* of EEG states is correct. For migraine monitoring, ρ for **alpha_asymmetry** and **theta_alpha_Fp1** are the most clinically meaningful metrics, as lateralised alpha suppression before a migraine episode is well-documented.

**Target thresholds for clinical utility:**

| Metric | Useful | Strong |
|---|---|---|
| Agg MSE (z-score space) | < 0.80 | < 0.50 |
| Mean ρ (active features) | > 0.25 | > 0.45 |
| ρ for alpha_asymmetry | > 0.20 | > 0.35 |

---

## 2. The "Context" Justification: Why Many-to-One

### 2a. Biological realism

The brain does not process music instantaneously. The primary auditory cortex (A1) begins responding within ~10 ms, but higher-order processes (emotional valence attribution, expectation violation, rhythmic entrainment) unfold over 2–8 seconds. A point-to-point model (one music vector → one EEG vector) assumes the EEG at second *t* is caused solely by the music at second *t*. This is neurophysiologically false.

The specific mechanisms relevant to migraine:

**Cortical spreading depression (CSD) threshold:** CSD (the putative migraine aura generator) requires sustained glutamate accumulation over tens of seconds to reach the threshold for wave initiation. A single second of high-beta music cannot trigger CSD; sustained exposure may. The 5-second window captures the *dose* leading to the relevant cortical threshold.

**Auditory adaptation / N1 habituation:** The N1 auditory evoked potential amplitude decreases by ~30–50% after the first presentation of a stimulus due to synaptic depression in A1. A temporal model can learn that MFCC_3 at t-1 is less salient than MFCC_3 at t-5 (novel occurrence), which a point-to-point model cannot distinguish.

**Alpha entrainment (10 Hz rhythm):** Posterior alpha power (8–13 Hz) entrains to the amplitude envelope of music. This entrainment effect has a time constant of ~3 seconds, matching the range of the W=5 window.

### 2b. Noise dampening

Per-second EEG features have high signal variance at the 1-second scale. Fp1/Fp2 at 250 Hz with a 1-second FFT gives a frequency resolution of 1 Hz: delta (0.5–4 Hz) has only 3–4 frequency bins, making band power estimates noisy. The moving average over W seconds of music effectively creates a *smoothed input* that is less sensitive to transient electrode pop artefacts (which previously caused the +44M variance anomaly in raw features).

Formally: if σ²_noise is the per-second music feature variance due to artefacts, the variance of the W-second mean is σ²_noise / W. For W=5, this is a 5× noise reduction on the input side. The EEG target retains its per-second resolution (not smoothed), so the model must learn to *predict noisy targets from smooth inputs*, which is a fundamentally easier regression problem.

### 2c. Enabling causal modelling

The lead time (default L=1) makes the task explicitly causal: we predict the *future* EEG from the *past* music. This is the correct formulation for any real-time monitoring device: a headset predicting the upcoming brain state 1 second ahead of the music input currently being processed.

Setting L=5 (the "slow accumulation" ablation) tests whether there is a 5-second delayed cortical response to acoustic features, a signature of the migraine accumulation phase. If the L=5 model achieves lower MSE than L=1 for **delta_Fp1** and **alpha_asymmetry**, this is evidence of a slow cortical response relevant to pre-migraine prodrome identification.

---

## 3. Result Interpretation: What MA Winning Implies

### The linearity hypothesis

If the MA baseline (mean-collapse MLP) outperforms both the 1D-Conv MAE and the DINO-context head, the data are consistent with the following hypothesis:

> **The EEG response to music features in Fp1/Fp2, when averaged over 5-second windows, is approximately linear and exchangeable with respect to temporal ordering.**

This is a strong claim with three specific sub-implications:

**Implication 1: The sufficient statistic is the W-second mean**  
The *order* in which music features appear within the window does not matter, only their aggregate. If MFCC_3 is high for 5 seconds, the EEG response is the same whether it was high in seconds 1–5 or 3–7. This is the classical definition of a **stationary ergodic process** in the music→EEG mapping.

**Implication 2: Non-linear feature interactions are not exploited**  
The 1D-Conv encoder in MAE can detect cross-feature interactions across time (e.g. "Chroma_C following high MFCC_1 → alpha suppression"). If MAE doesn't outperform MA, these interactions either don't exist in the data or are too noisy to learn from 44 subjects × 40 trials.

**Implication 3: Clinical monitoring simplification**  
For a real-time migraine headset, MA winning is *good news*. It means the prediction algorithm can be:
```python
# Entire inference at device time:
eeg_pred = W @ music_window.mean(axis=0) + b
```
A single matrix multiply. No transformer, no convolutional pass, no DINO inference. 
Battery life, latency, and interpretability all improve dramatically.

### What to do if MA wins

1. **Fit a Ridge regression** (L2-regularised linear model) on the same data. If it matches the MLP, the function is genuinely linear and the MLP's hidden layers add no value.

2. **Examine the ρ per feature:** even if aggregate MSE is dominated by MA, specific EEG features (especially alpha_asymmetry) may still show higher ρ for MAE or DINO. Report feature-level results, not just aggregate.

3. **Test longer windows:** try W=10, W=20. If at some window length MAE begins to outperform MA, you've found the *temporal scale* at which sequential order becomes informative. This timescale is itself a scientific finding about auditory cortical dynamics.

4. **Increase subject count:** With 44 subjects × 40 trials × ~54 windows/trial ≈ 95,000 training samples, complex models may be data-starved. The MA MLP has ~5K parameters; the MAE has ~50K. A 10:1 samples-to-parameters ratio is marginal for the MAE. Larger datasets (or data augmentation via window jitter) are the correct remedy, rather than architectural changes.

---

## Cross-Notebook Quick Reference

| Notebook | Cache files | Output pkl | Ablation knob |
|---|---|---|---|
| `ZBra_MA_Baseline` | `temporal_train_W5_L1.pt` | `ma_W5_L1.pkl` | `WINDOW`, `LEAD` |
| `ZBra_Multihead_AE` | same temporal cache | `mae_W5_L1.pkl` | `WINDOW`, `LEAD`, `W_ASYM` |
| `ZBra_EEG_DINO_Temporal` | `dino_temporal_train_W5_L1.pt` | `dino_W5_L1.pkl` | `WINDOW`, `LEAD`, `CHECKPOINT` |

All three notebooks write their result dicts to `/content/drive/MyDrive/ZBra_results/`.  
Run `print_comparison_table(results)` in any notebook to load and compare all three simultaneously.
