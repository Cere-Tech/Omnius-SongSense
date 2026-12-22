#!/usr/bin/env python3
"""Affect / vibe layer for Omnius SongSense.

Chris's requirement: no smol detail missed, because human ears capture vibe
and emotion -- angry music feels cathartic when you are angry.  This layer
does not claim the song *feels* anything, and it does not claim an AI feels
it either.  It measures the musical signals humans reliably read emotion
from -- energy, tempo, brightness, percussiveness, mode, tension, dynamic
swell and release -- and renders them as an interpretable timeline:
arousal (calm<->activated), valence proxy (dark<->bright/major), tension,
and catharsis potential (built-up activation that discharges).

Interpretation is labelled as interpretation, with the measurements beside
it, so any consumer can disagree with the label and keep the data.
"""
from __future__ import annotations

import numpy as np


def _norm(x, lo, hi):
    return np.clip((np.asarray(x, dtype=float) - lo) / max(hi - lo, 1e-9), 0, 1)


def quadrant(arousal: float, valence: float) -> str:
    if arousal >= 0.55 and valence < 0.45:
        return "angry / aggressive energy"
    if arousal >= 0.55 and valence >= 0.55:
        return "euphoric / triumphant energy"
    if arousal >= 0.55:
        return "intense / driven energy"
    if arousal < 0.4 and valence < 0.45:
        return "melancholy / heavy calm"
    if arousal < 0.4 and valence >= 0.55:
        return "calm / content"
    return "reflective / mid-energy"


def affect_timeline(times, rms_db, centroid, flatness, onset, chroma,
                    tempo_bpm, key_candidates) -> list[dict]:
    """Half-second affect proxies from measured features."""
    energy = _norm(rms_db, -32, -7)
    brightness = _norm(np.log(np.maximum(centroid, 1)), np.log(350), np.log(5200))
    percussive = _norm(flatness, 0.02, 0.45)
    attack = _norm(onset, 0.05, 1.0)
    tempo_factor = float(_norm([tempo_bpm or 100], 55, 165)[0])
    chroma = np.asarray(chroma, dtype=float)
    concentration = np.max(chroma, axis=1) / (np.mean(chroma, axis=1) + 1e-9)
    consonance = _norm(concentration, 1.1, 2.4)
    mode = 0.5
    if key_candidates:
        mode = 0.72 if "major" in key_candidates[0]["key"] else 0.30
    arousal = np.clip(0.42 * energy + 0.20 * attack + 0.14 * brightness
                      + 0.12 * percussive + 0.12 * tempo_factor, 0, 1)
    valence = np.clip(0.38 * mode + 0.30 * brightness + 0.32 * consonance, 0, 1)
    tension = np.clip(0.45 * (1 - consonance) + 0.30 * percussive
                      + 0.25 * np.abs(np.gradient(energy)), 0, 1)
    # Catharsis potential: activation that has built and then releases.
    catharsis = np.zeros_like(arousal)
    window = 12  # ~6 seconds at half-second steps
    for i in range(len(arousal)):
        build = np.mean(arousal[max(0, i - window):i + 1])
        release = max(0.0, build - arousal[i]) if i else 0.0
        catharsis[i] = np.clip(0.65 * arousal[i] * tension[i] + 1.4 * release, 0, 1)
    rows = []
    for i, t in enumerate(times):
        rows.append({
            "time": round(float(t), 3),
            "arousal_0_1": round(float(arousal[i]), 4),
            "valence_proxy_0_1": round(float(valence[i]), 4),
            "tension_0_1": round(float(tension[i]), 4),
            "catharsis_potential_0_1": round(float(catharsis[i]), 4),
            "energy_0_1": round(float(energy[i]), 4),
            "brightness_0_1": round(float(brightness[i]), 4),
            "interpretation": quadrant(float(arousal[i]), float(valence[i])),
        })
    return rows


def summarize_affect(rows: list[dict], sections: list[dict]) -> dict:
    if not rows:
        return {"method": "measured_proxy_v1", "sections": []}
    arousal = np.array([r["arousal_0_1"] for r in rows])
    valence = np.array([r["valence_proxy_0_1"] for r in rows])
    tension = np.array([r["tension_0_1"] for r in rows])
    catharsis = np.array([r["catharsis_potential_0_1"] for r in rows])
    times = np.array([r["time"] for r in rows])
    section_rows = []
    for s in sections:
        idx = (times >= s["start"]) & (times < s["end"])
        if not idx.any():
            continue
        a, v = float(np.mean(arousal[idx])), float(np.mean(valence[idx]))
        section_rows.append({
            "section": s["index"], "start": s["start"], "end": s["end"],
            "arousal": round(a, 3), "valence_proxy": round(v, 3),
            "tension": round(float(np.mean(tension[idx])), 3),
            "catharsis_potential": round(float(np.max(catharsis[idx])), 3),
            "interpretation": quadrant(a, v),
        })
    usable = max(1, len(catharsis) - 4)  # ignore fade-out edge artifact
    peak = int(np.argmax(catharsis[:usable]))
    return {
        "method": "measured_proxy_v1",
        "description": ("Arousal/valence/tension/catharsis proxies from energy, attack, "
                        "brightness, percussiveness, tempo, mode, and harmonic "
                        "concentration. Interpretation, not felt emotion."),
        "mean_arousal": round(float(np.mean(arousal)), 3),
        "mean_valence_proxy": round(float(np.mean(valence)), 3),
        "mean_tension": round(float(np.mean(tension)), 3),
        "overall_interpretation": quadrant(float(np.mean(arousal)), float(np.mean(valence))),
        "peak_catharsis_at": round(float(times[peak]), 2),
        "peak_catharsis_potential": round(float(catharsis[peak]), 3),
        "sections": section_rows,
        "limitations": [
            "Proxies from measurable signals; lyrics, memory, culture, and the listener's own state change felt emotion.",
            "Valence is the weakest proxy: major/bright does not guarantee happy, minor/dark does not guarantee sad.",
            "Catharsis potential marks build-and-release shape, not a promise any listener feels release.",
        ],
    }
