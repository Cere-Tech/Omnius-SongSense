#!/usr/bin/env python3
"""Polyphonic note estimation for Omnius SongSense.

This is a transparent, dependency-light estimator (NumPy/SciPy only), not a
neural transcription model.  For each ~46 ms frame it:

1. builds a harmonic-enhanced spectrogram (sustained energy favoured over
   broadband percussive energy),
2. scores every candidate pitch by a weighted harmonic series,
3. greedily accepts the strongest pitch, subtracts its harmonic template
   from the residual spectrum, and repeats -- so harmonics of an accepted
   note must earn their own residual evidence before becoming notes, and
4. tracks accepted pitches through time with hysteresis, minimum duration,
   and short-gap merging.

Every event carries velocity and confidence estimates.  In a dense mix with
vocals and drums these are estimates, not ground truth: octave/harmonic
errors, merged repeated notes, and missed quiet inner voices remain possible.
"""
from __future__ import annotations

import numpy as np
from scipy import signal
from scipy.ndimage import median_filter

NOTE_NAMES = ["C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B"]
HARMONIC_DECAY = np.array([1.0, 0.72, 0.52, 0.38, 0.27, 0.19, 0.13, 0.09])


def midi_name(midi: int) -> str:
    return f"{NOTE_NAMES[midi % 12]}{midi // 12 - 1}"


def register_for(midi: int) -> str:
    if midi < 48:
        return "bass"
    if midi < 68:
        return "harmony"
    return "lead"


def _templates(freqs: np.ndarray, midis: np.ndarray):
    """Salience template (bins x pitches) and subtraction template."""
    salience = np.zeros((len(freqs), len(midis)))
    subtract = np.zeros((len(freqs), len(midis)))
    fund_idx = []
    weights = 1.0 / np.arange(1, len(HARMONIC_DECAY) + 1) ** 0.65
    for i, midi in enumerate(midis):
        f0 = 440.0 * 2 ** ((midi - 69) / 12)
        used_weight = 0.0
        for h, decay in enumerate(HARMONIC_DECAY, start=1):
            if f0 * h >= freqs[-1]:
                break
            idx = int(np.argmin(np.abs(freqs - f0 * h)))
            if h == 1:
                fund_idx.append(idx)
            used_weight += weights[h - 1]
            for off, frac in ((-1, 0.35), (0, 1.0), (1, 0.35)):
                j = idx + off
                if 0 <= j < len(freqs):
                    salience[j, i] += weights[h - 1] * frac
                    subtract[j, i] += decay * frac
        if used_weight:
            salience[:, i] /= used_weight
    return salience, subtract, np.asarray(fund_idx)


def estimate_activation(mono: np.ndarray, sr: int = 22050,
                        lo_midi: int = 28, hi_midi: int = 86,
                        max_notes: int = 8, relative_threshold: float = 0.38):
    """Return (frame_times, midis, activation, frame_reference).

    activation[frame, pitch] is the accepted pitch's salience score, or 0.
    frame_reference is the strongest pitch score in each frame, used to
    normalise confidence/velocity.
    """
    nperseg, hop = 4096, 1024
    freqs, times, z = signal.stft(
        mono, fs=sr, window="hann", nperseg=nperseg,
        noverlap=nperseg - hop, boundary=None, padded=False,
    )
    mag = np.abs(z).T
    # Sustained (harmonic) energy: median across time suppresses drums.
    harmonic = np.minimum(mag, median_filter(mag, size=(9, 1), mode="nearest"))
    midis = np.arange(lo_midi, hi_midi + 1)
    salience_t, subtract_t, fund_idx = _templates(freqs, midis)

    residual = harmonic.copy()
    activation = np.zeros((len(mag), len(midis)))
    masked = np.zeros_like(activation, dtype=bool)
    frame_reference = None
    # Quiet-frame gate from waveform energy in each frame window.
    centers = np.clip((times * sr).astype(int), 0, max(len(mono) - 1, 0))
    half = nperseg // 2
    frame_rms = np.array([
        np.sqrt(np.mean(mono[max(0, c - half):min(len(mono), c + half)] ** 2) + 1e-12)
        for c in centers
    ])
    audible = frame_rms > 10 ** (-55 / 20)

    for _ in range(max_notes):
        salience = np.sqrt(residual) @ salience_t
        fundamental = np.sqrt(residual[:, fund_idx])
        # A candidate whose fundamental is absent is probably somebody
        # else's harmonic; discount it rather than forbidding it outright.
        score = salience * (0.55 + 0.45 * np.clip(fundamental / (salience + 1e-9), 0, 1.5))
        # Sub-bass candidates compete with kick drums; demand a little more.
        score[:, midis < 36] *= 0.88
        score[masked] = -1.0
        best = np.argmax(score, axis=1)
        best_score = score[np.arange(len(mag)), best]
        if frame_reference is None:
            frame_reference = np.maximum(best_score.copy(), 1e-12)
        accept = (
            audible
            & (best_score > relative_threshold * frame_reference)
            & (fundamental[np.arange(len(mag)), best] > 0.5 * best_score)
        )
        rows = np.where(accept)[0]
        if len(rows) == 0:
            break
        activation[rows, best[rows]] = best_score[rows]
        amp = 1.35 * residual[rows, fund_idx[best[rows]]]
        residual[rows] = np.maximum(
            residual[rows] - amp[:, None] * subtract_t[:, best[rows]].T, 0.0)
        # Mask the accepted pitch and its semitone neighbours this frame:
        # spectral leakage should not become a cluster chord.
        for d in (-1, 0, 1):
            masked[rows, np.clip(best[rows] + d, 0, len(midis) - 1)] = True
    return times, midis, activation, frame_reference


def track_events(times: np.ndarray, midis: np.ndarray, activation: np.ndarray,
                 frame_reference: np.ndarray, min_duration: float = 0.11,
                 max_gap: float = 0.10) -> list[dict]:
    """Turn per-frame activation into note events with hysteresis."""
    if len(times) < 2:
        return []
    hop = float(np.median(np.diff(times)))
    strength = activation / np.maximum(frame_reference[:, None], 1e-12)
    # Light temporal smoothing: one-frame flicker should not start a note.
    smoothed = strength.copy()
    smoothed[1:-1] = (strength[:-2] + 2 * strength[1:-1] + strength[2:]) / 4
    on_threshold, off_threshold = 0.34, 0.20

    events = []
    for col, midi in enumerate(midis):
        s = smoothed[:, col]
        active = activation[:, col] > 0
        i = 0
        while i < len(times):
            if not (active[i] and s[i] >= on_threshold):
                i += 1
                continue
            start = i
            last_on = i
            gap = 0
            j = i + 1
            while j < len(times):
                if active[j] and s[j] >= off_threshold:
                    last_on = j
                    gap = 0
                else:
                    gap += 1
                    if gap * hop > max_gap:
                        break
                j += 1
            end_idx = last_on
            duration = float(times[end_idx] - times[start] + hop)
            segment = s[start:end_idx + 1]
            present = active[start:end_idx + 1]
            if duration >= min_duration and present.mean() >= 0.45:
                mean_strength = float(np.mean(segment[present])) if present.any() else 0.0
                peak_strength = float(np.max(segment)) if len(segment) else 0.0
                confidence = float(np.clip(
                    0.25 + 0.55 * mean_strength + 0.20 * present.mean(), 0.05, 0.97))
                velocity = int(np.clip(round(30 + 90 * peak_strength), 1, 127))
                events.append({
                    "start": round(float(times[start]), 3),
                    "end": round(float(times[end_idx] + hop), 3),
                    "duration": round(duration, 3),
                    "midi": int(midi),
                    "note": midi_name(int(midi)),
                    "register": register_for(int(midi)),
                    "velocity": velocity,
                    "confidence": round(confidence, 3),
                    "mean_salience_ratio": round(mean_strength, 3),
                    "source": "harmonic_salience_v1",
                })
            i = max(j, end_idx + 1)
    events.sort(key=lambda e: (e["start"], e["midi"]))
    return events


def summarize(events: list[dict], duration: float, hop: float) -> dict:
    if not events:
        return {"method": "harmonic_salience_v1", "note_count": 0,
                "mean_simultaneous_notes": 0.0, "max_simultaneous_notes": 0,
                "notes_per_second": 0.0, "register_counts": {},
                "most_common_notes": [], "frame_hop_seconds": round(hop, 4),
                "pitch_range_midi": [28, 86]}
    # Simultaneity sampled every frame hop.
    sample_times = np.arange(0, max(duration, hop), hop)
    counts = np.zeros(len(sample_times), dtype=int)
    for e in events:
        a = int(e["start"] / hop)
        b = max(a + 1, int(np.ceil(e["end"] / hop)))
        counts[a:min(b, len(counts))] += 1
    from collections import Counter
    note_counts = Counter(e["note"] for e in events)
    register_counts = Counter(e["register"] for e in events)
    active = counts[counts > 0]
    return {
        "method": "harmonic_salience_v1",
        "description": ("Iterative harmonic-template subtraction per frame, "
                        "then hysteresis note tracking. Transparent estimator, "
                        "not neural transcription."),
        "note_count": len(events),
        "mean_simultaneous_notes": round(float(np.mean(active)) if len(active) else 0.0, 3),
        "median_simultaneous_notes": float(np.median(active)) if len(active) else 0.0,
        "max_simultaneous_notes": int(np.max(counts)) if len(counts) else 0,
        "notes_per_second": round(len(events) / max(duration, 1e-9), 3),
        "register_counts": dict(sorted(register_counts.items())),
        "most_common_notes": [{"note": n, "count": c}
                              for n, c in note_counts.most_common(12)],
        "mean_confidence": round(float(np.mean([e["confidence"] for e in events])), 3),
        "frame_hop_seconds": round(hop, 4),
        "pitch_range_midi": [28, 86],
        "limitations": [
            "Dense vocals/drums can create octave or harmonic false notes and hide quiet inner voices.",
            "Repeated attacks on the same pitch may merge into one longer note.",
            "Velocity and confidence are relative estimates, not performance ground truth.",
            "Register (bass/harmony/lead) is by pitch range only, not instrument or singer identity.",
        ],
    }


def analyze_polyphony(mono: np.ndarray, sr: int = 22050) -> tuple[list[dict], dict]:
    times, midis, activation, reference = estimate_activation(mono, sr)
    events = track_events(times, midis, activation, reference)
    hop = float(np.median(np.diff(times))) if len(times) > 1 else 1024 / sr
    summary = summarize(events, len(mono) / sr, hop)
    return events, summary
