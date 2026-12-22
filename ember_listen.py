#!/usr/bin/env python3
"""
Omnius SongSense analysis v0.6

Turns an audio file into a "listening packet" designed for an AI reader:
  - report.md       human/AI-readable musical narrative and tables
  - analysis.json   complete structured measurements
  - timeline.csv    half-second measurements
  - overview.png    waveform, spectrogram, chromagram, energy/brightness
  - note_events.csv dominant lead/bass pitch events (estimates, with confidence)
  - polyphonic_notes.csv simultaneous note events (estimates, with velocity/confidence)

It does not pretend to hear. It translates measurable musical structure into
forms a language/vision model can inspect: time, pitch, harmony, rhythm,
dynamics, timbre, stereo placement, repetition, and change.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import math
import re
import subprocess
import sys
from pathlib import Path

import numpy as np
from scipy import signal

from affect import affect_timeline, summarize_affect
from lyrics import (align_supplied, group_lines, parse_supplied_lyrics,
                    summarize as summarize_lyrics, transcribe_words)
from microdetail import analyze_microdetail
from singers import analyze_singers
from polyphony import analyze_polyphony
from stems import separate_stems

NOTE_NAMES = ["C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B"]
BANDS = [
    ("sub", 20, 60),
    ("bass", 60, 250),
    ("low_mid", 250, 500),
    ("mid", 500, 2000),
    ("presence", 2000, 6000),
    ("air", 6000, 11025),
]


def slugify(text: str) -> str:
    text = re.sub(r"[^A-Za-z0-9]+", "-", text).strip("-").lower()
    return text or "song"


def fmt_time(seconds: float) -> str:
    seconds = max(0.0, float(seconds))
    m = int(seconds // 60)
    s = seconds - 60 * m
    return f"{m}:{s:05.2f}"


def midi_name(midi: int | float | None) -> str | None:
    if midi is None or not np.isfinite(midi):
        return None
    midi = int(round(float(midi)))
    return f"{NOTE_NAMES[midi % 12]}{midi // 12 - 1}"


def dbfs(x: float) -> float:
    return float(20 * np.log10(max(float(x), 1e-12)))


def decode_audio(path: Path, sample_rate: int = 22050) -> np.ndarray:
    """Decode any ffmpeg-readable audio to stereo float32 via raw PCM pipe."""
    cmd = [
        "ffmpeg", "-v", "error", "-i", str(path),
        "-vn", "-ac", "2", "-ar", str(sample_rate),
        "-f", "f32le", "-acodec", "pcm_f32le", "-",
    ]
    proc = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    if proc.returncode != 0:
        raise RuntimeError(proc.stderr.decode("utf-8", "replace")[-2000:])
    audio = np.frombuffer(proc.stdout, dtype=np.float32)
    if audio.size < 4:
        raise RuntimeError("No audio samples decoded")
    audio = audio[: audio.size // 2 * 2].reshape(-1, 2).astype(np.float64)
    return np.clip(audio, -1.5, 1.5)


def probe(path: Path) -> dict:
    cmd = [
        "ffprobe", "-v", "error", "-show_entries",
        "format=duration,size,bit_rate:stream=codec_name,sample_rate,channels",
        "-of", "json", str(path),
    ]
    try:
        out = subprocess.check_output(cmd, text=True)
        return json.loads(out)
    except Exception:
        return {}


def aggregate(values: np.ndarray, starts: np.ndarray, ends: np.ndarray, fn=np.mean) -> np.ndarray:
    out = []
    for a, b in zip(starts, ends):
        a = max(0, int(a)); b = min(len(values), max(a + 1, int(b)))
        out.append(fn(values[a:b], axis=0))
    return np.asarray(out)


def estimate_tempo(onset: np.ndarray, hop_sec: float) -> dict:
    x = onset - np.median(onset)
    x = np.maximum(x, 0)
    if np.all(x == 0):
        return {"bpm": None, "confidence": 0.0, "candidates": []}
    corr = np.correlate(x, x, mode="full")[len(x) - 1:]
    corr = corr / max(corr[0], 1e-12)
    candidates = []
    for bpm in np.arange(40, 201, 0.5):
        lag = int(round(60.0 / bpm / hop_sec))
        if 1 <= lag < len(corr):
            # Harmonic support: true beat often also correlates at 2x lag.
            score = corr[lag] + 0.35 * (corr[2 * lag] if 2 * lag < len(corr) else 0)
            # Mild preference for common musical tempi, not a hard rule.
            score *= 1.0 + 0.08 * math.exp(-((bpm - 110) / 55) ** 2)
            candidates.append((float(score), float(bpm), float(corr[lag])))
    candidates.sort(reverse=True)
    chosen = []
    for score, bpm, raw in candidates:
        if all(abs(bpm - c["bpm"]) > 4 and abs(bpm / c["bpm"] - 0.5) > 0.04 and abs(bpm / c["bpm"] - 2) > 0.08 for c in chosen):
            chosen.append({"bpm": round(bpm, 1), "score": round(score, 4), "autocorrelation": round(raw, 4)})
        if len(chosen) >= 5:
            break
    best = chosen[0] if chosen else {"bpm": None, "score": 0}
    return {"bpm": best.get("bpm"), "confidence": round(float(best.get("score", 0)), 4), "candidates": chosen}


def beat_phase(onset: np.ndarray, hop_sec: float, bpm: float | None) -> float:
    if not bpm:
        return 0.0
    period = max(1, int(round(60.0 / bpm / hop_sec)))
    scores = [np.mean(onset[p::period]) if p < len(onset) else 0 for p in range(period)]
    return float(np.argmax(scores) * hop_sec)


def key_estimate(chroma_mean: np.ndarray) -> list[dict]:
    major = np.array([6.35, 2.23, 3.48, 2.33, 4.38, 4.09, 2.52, 5.19, 2.39, 3.66, 2.29, 2.88])
    minor = np.array([6.33, 2.68, 3.52, 5.38, 2.60, 3.53, 2.54, 4.75, 3.98, 2.69, 3.34, 3.17])
    results = []
    c = chroma_mean - np.mean(chroma_mean)
    for root in range(12):
        for mode, profile in [("major", major), ("minor", minor)]:
            p = np.roll(profile, root)
            p = p - np.mean(p)
            score = float(np.dot(c, p) / (np.linalg.norm(c) * np.linalg.norm(p) + 1e-12))
            results.append({"key": f"{NOTE_NAMES[root]} {mode}", "score": round(score, 4)})
    return sorted(results, key=lambda z: z["score"], reverse=True)[:5]


def chord_estimate(chroma: np.ndarray) -> dict:
    templates = {
        "": [0, 4, 7], "m": [0, 3, 7], "7": [0, 4, 7, 10],
        "maj7": [0, 4, 7, 11], "m7": [0, 3, 7, 10],
        "dim": [0, 3, 6], "aug": [0, 4, 8], "sus4": [0, 5, 7], "5": [0, 7],
    }
    c = chroma / (np.linalg.norm(chroma) + 1e-12)
    scored = []
    for root in range(12):
        for suffix, intervals in templates.items():
            t = np.zeros(12)
            for iv in intervals:
                t[(root + iv) % 12] = 1.0
            # Penalize notes outside template and reward root presence.
            score = float(np.dot(c, t / np.linalg.norm(t)) - 0.18 * np.sum(c[t == 0]) + 0.08 * c[root])
            if suffix in ("7", "maj7", "m7"):
                score -= 0.015
            scored.append((score, f"{NOTE_NAMES[root]}{suffix}"))
    scored.sort(reverse=True)
    return {"chord": scored[0][1], "score": round(float(scored[0][0]), 4),
            "alternatives": [{"chord": n, "score": round(float(s), 4)} for s, n in scored[1:4]]}


def pitch_candidates(spectrum: np.ndarray, freqs: np.ndarray, lo_midi: int, hi_midi: int):
    """Harmonic-sum pitch estimate for one averaged spectrum."""
    scores = []
    # Interpolate log magnitude for stable harmonic lookup.
    logmag = np.log1p(spectrum * 1000)
    for midi in range(lo_midi, hi_midi + 1):
        f0 = 440.0 * 2 ** ((midi - 69) / 12)
        score = 0.0
        weights = [1.0, 0.65, 0.45, 0.32, 0.22, 0.15]
        for h, w in enumerate(weights, start=1):
            f = f0 * h
            if f >= freqs[-1]:
                break
            score += w * float(np.interp(f, freqs, logmag))
        # Slight penalty when the supposed fundamental is absent.
        score += 0.35 * float(np.interp(f0, freqs, logmag))
        scores.append((score, midi))
    scores.sort(reverse=True)
    best_score, best_midi = scores[0]
    rivals = [s for s, m in scores[1:] if abs(m - best_midi) > 1 and abs(m - best_midi) != 12]
    rival = max(rivals) if rivals else best_score
    confidence = float(np.clip((best_score - rival) / max(abs(best_score), 1e-9) * 4, 0, 1))
    return best_midi, confidence


def note_events(times: np.ndarray, midis: np.ndarray, conf: np.ndarray, min_dur=0.25):
    events = []
    if len(times) == 0:
        return events
    start = 0
    for i in range(1, len(times) + 1):
        changed = i == len(times) or midis[i] != midis[start] or conf[i] < 0.16
        if changed:
            end = i - 1
            dur = float(times[end] - times[start] + (times[1] - times[0] if len(times) > 1 else 0))
            if dur >= min_dur and np.mean(conf[start:i]) >= 0.16:
                events.append({
                    "start": round(float(times[start]), 3),
                    "end": round(float(times[end]), 3),
                    "duration": round(dur, 3),
                    "midi": int(midis[start]),
                    "note": midi_name(int(midis[start])),
                    "confidence": round(float(np.mean(conf[start:i])), 3),
                })
            start = i
    return events


def describe_texture(centroid, flatness, bands):
    words = []
    if centroid < 1200: words.append("dark")
    elif centroid < 2200: words.append("warm")
    elif centroid < 3800: words.append("bright")
    else: words.append("very bright")
    if bands.get("bass", 0) + bands.get("sub", 0) > 0.42: words.append("bass-heavy")
    if bands.get("presence", 0) + bands.get("air", 0) > 0.34: words.append("present/airy")
    if flatness > 0.28: words.append("noisy/percussive")
    elif flatness < 0.08: words.append("strongly tonal")
    return ", ".join(words)


def main() -> int:
    ap = argparse.ArgumentParser(description="Create an Ember listening packet from an audio file")
    ap.add_argument("audio", type=Path)
    ap.add_argument("--out", type=Path, default=None)
    ap.add_argument("--title", default=None)
    ap.add_argument("--lyrics", type=Path, default=None,
                    help="creator-supplied lyrics text file to align")
    ap.add_argument("--whisper-model", default=None,
                    help="faster-whisper model dir/name for lyrics transcription")
    ap.add_argument("--no-stems", action="store_true")
    ap.add_argument("--no-lyrics", action="store_true")
    ap.add_argument("--singers", type=int, default=None,
                    help="expected singer count (default: estimate)")
    ap.add_argument("--cast", type=Path, default=None,
                    help="cast JSON with singer identity cues (Beatstorm/Persona)")
    ap.add_argument("--singer-names", default=None,
                    help="comma-separated creator names in first-appearance order")
    args = ap.parse_args()

    path = args.audio.expanduser()
    if not path.exists():
        print(f"Not found: {path}", file=sys.stderr)
        return 2
    title = args.title or path.stem.replace("_", " ")
    out = args.out or Path(__file__).parent / "output" / slugify(title)
    out.mkdir(parents=True, exist_ok=True)

    sr = 22050
    audio = decode_audio(path, sr)
    duration = len(audio) / sr
    mono = np.mean(audio, axis=1)
    left, right = audio[:, 0], audio[:, 1]
    mid = (left + right) / 2
    side = (left - right) / 2

    # STFT
    nperseg, hop = 2048, 512
    freqs, frame_times, z = signal.stft(
        mono, fs=sr, window="hann", nperseg=nperseg, noverlap=nperseg-hop,
        boundary=None, padded=False,
    )
    mag = np.abs(z).T  # frames x bins
    power = mag ** 2
    frame_times = frame_times[:len(mag)]
    hop_sec = hop / sr

    # Frame RMS from waveform, aligned approximately to STFT centers.
    centers = np.clip((frame_times * sr).astype(int), 0, len(mono) - 1)
    half = nperseg // 2
    rms = np.array([
        np.sqrt(np.mean(mono[max(0, c-half):min(len(mono), c+half)] ** 2) + 1e-12)
        for c in centers
    ])
    total_power = np.sum(power, axis=1) + 1e-12
    centroid = np.sum(power * freqs, axis=1) / total_power
    bandwidth = np.sqrt(np.sum(power * (freqs - centroid[:, None]) ** 2, axis=1) / total_power)
    cumulative = np.cumsum(power, axis=1) / total_power[:, None]
    rolloff = freqs[np.argmax(cumulative >= 0.85, axis=1)]
    flatness = np.exp(np.mean(np.log(power + 1e-12), axis=1)) / (np.mean(power, axis=1) + 1e-12)

    band_frac = {}
    for name, lo, hi in BANDS:
        mask = (freqs >= lo) & (freqs < hi)
        band_frac[name] = np.sum(power[:, mask], axis=1) / total_power

    # Simple harmonic/percussive separation: sustained horizontal energy is
    # more likely pitched; broadband vertical energy is more likely drums/noise.
    from scipy.ndimage import median_filter
    harmonic_mag = np.minimum(mag, median_filter(mag, size=(9, 1), mode="nearest"))
    percussive_mag = np.minimum(mag, median_filter(mag, size=(1, 9), mode="nearest"))

    # Chroma from harmonic magnitude, ignoring very low/high bins.
    chroma = np.zeros((len(mag), 12))
    valid = (freqs >= 50) & (freqs <= 5000)
    midi_float = 69 + 12 * np.log2(freqs[valid] / 440.0)
    pitch_classes = np.mod(np.rint(midi_float).astype(int), 12)
    weights = np.sqrt(harmonic_mag[:, valid])
    for pc in range(12):
        chroma[:, pc] = np.sum(weights[:, pitch_classes == pc], axis=1)
    chroma_norm = chroma / (np.sum(chroma, axis=1, keepdims=True) + 1e-12)

    # Onset envelope: positive spectral flux.
    logmag = np.log1p(mag * 100)
    flux = np.sum(np.maximum(np.diff(logmag, axis=0), 0), axis=1)
    onset = np.concatenate([[0], flux])
    onset = onset / (np.percentile(onset, 99) + 1e-12)
    tempo = estimate_tempo(onset, hop_sec)
    phase = beat_phase(onset, hop_sec, tempo["bpm"])
    beat_period = 60 / tempo["bpm"] if tempo["bpm"] else 0.5
    beats = np.arange(phase, duration, beat_period)
    bars = beats[::4] if len(beats) else np.array([])

    # Half-second timeline.
    step = 0.5
    starts_t = np.arange(0, duration, step)
    ends_t = np.minimum(starts_t + step, duration)
    f_starts = np.searchsorted(frame_times, starts_t)
    f_ends = np.searchsorted(frame_times, ends_t)
    tl_rms = aggregate(rms, f_starts, f_ends, np.sqrt(np.mean(rms**2)) if False else np.mean)
    # Correct RMS aggregation from samples directly.
    tl_rms = np.array([
        np.sqrt(np.mean(mono[int(a*sr):max(int(a*sr)+1, int(b*sr))] ** 2) + 1e-12)
        for a, b in zip(starts_t, ends_t)
    ])
    tl_centroid = aggregate(centroid, f_starts, f_ends)
    tl_bandwidth = aggregate(bandwidth, f_starts, f_ends)
    tl_rolloff = aggregate(rolloff, f_starts, f_ends)
    tl_flat = aggregate(flatness, f_starts, f_ends)
    tl_onset = aggregate(onset, f_starts, f_ends, np.max)
    tl_chroma = aggregate(chroma_norm, f_starts, f_ends)
    tl_bands = {k: aggregate(v, f_starts, f_ends) for k, v in band_frac.items()}

    # Stereo measurements per half second.
    stereo = []
    for a, b in zip(starts_t, ends_t):
        ia, ib = int(a*sr), max(int(a*sr)+1, int(b*sr))
        l, r = left[ia:ib], right[ia:ib]
        m, s = mid[ia:ib], side[ia:ib]
        corr = float(np.corrcoef(l, r)[0, 1]) if np.std(l) > 1e-9 and np.std(r) > 1e-9 else 0.0
        width = float(np.sqrt(np.mean(s**2)) / (np.sqrt(np.mean(m**2)) + 1e-12))
        balance = float((np.sqrt(np.mean(r**2)) - np.sqrt(np.mean(l**2))) /
                        (np.sqrt(np.mean(r**2)) + np.sqrt(np.mean(l**2)) + 1e-12))
        stereo.append((corr, width, balance))
    stereo = np.asarray(stereo)

    # Dominant pitch tracks every 0.1 sec.
    pitch_step = 0.1
    p_times = np.arange(0, duration, pitch_step)
    lead_midi, lead_conf, bass_midi, bass_conf = [], [], [], []
    for t in p_times:
        idx = np.where((frame_times >= t) & (frame_times < t + pitch_step))[0]
        spec = np.mean(harmonic_mag[idx], axis=0) if len(idx) else np.zeros(len(freqs))
        lm, lc = pitch_candidates(spec, freqs, 57, 86)
        bm, bc = pitch_candidates(spec, freqs, 28, 52)
        lead_midi.append(lm); lead_conf.append(lc)
        bass_midi.append(bm); bass_conf.append(bc)
    lead_midi = signal.medfilt(np.asarray(lead_midi), kernel_size=5)
    bass_midi = signal.medfilt(np.asarray(bass_midi), kernel_size=5)
    lead_conf = np.asarray(lead_conf); bass_conf = np.asarray(bass_conf)
    lead_events = note_events(p_times, lead_midi, lead_conf)
    bass_events = note_events(p_times, bass_midi, bass_conf)
    polyphonic_events, polyphony_summary = analyze_polyphony(mono, sr)
    stems_summary = None if args.no_stems else separate_stems(audio, out, sr)

    # Chords per estimated bar (4 beats), falling back to 2-second windows.
    chord_windows = []
    if len(bars) >= 2:
        starts = bars
        ends = np.concatenate([bars[1:], [duration]])
    else:
        starts = np.arange(0, duration, 2.0)
        ends = np.minimum(starts + 2.0, duration)
    for a, b in zip(starts, ends):
        if b - a < 0.5:
            continue
        idx = np.where((frame_times >= a) & (frame_times < b))[0]
        if not len(idx):
            continue
        est = chord_estimate(np.mean(chroma_norm[idx], axis=0))
        chord_windows.append({"start": round(float(a), 3), "end": round(float(b), 3), **est})

    # Compress consecutive identical chords.
    progression = []
    for item in chord_windows:
        if progression and progression[-1]["chord"] == item["chord"] and abs(progression[-1]["end"] - item["start"]) < 0.1:
            progression[-1]["end"] = item["end"]
            progression[-1]["bars"] += 1
        else:
            progression.append({**item, "bars": 1})

    # Structure: novelty between adjacent 4-second feature windows, sampled each second.
    sec_starts = np.arange(0, max(duration - 1, 1), 1.0)
    sec_f_starts = np.searchsorted(frame_times, sec_starts)
    sec_f_ends = np.searchsorted(frame_times, sec_starts + 1)
    sec_chroma = aggregate(chroma_norm, sec_f_starts, sec_f_ends)
    sec_rms = np.array([
        np.sqrt(np.mean(mono[int(a*sr):max(int(a*sr)+1, int(b*sr))] ** 2) + 1e-12)
        for a, b in zip(sec_starts, sec_starts + 1)
    ])
    sec_cent = aggregate(centroid, sec_f_starts, sec_f_ends)
    features = np.hstack([
        sec_chroma * 2.0,
        (np.log(sec_rms + 1e-9)[:, None] - np.mean(np.log(sec_rms + 1e-9))) * 0.35,
        ((sec_cent - np.mean(sec_cent)) / (np.std(sec_cent) + 1e-9))[:, None] * 0.25,
    ])
    novelty = np.zeros(len(features))
    win = 4
    for i in range(win, len(features) - win):
        before = np.mean(features[i-win:i], axis=0)
        after = np.mean(features[i:i+win], axis=0)
        novelty[i] = np.linalg.norm(after - before)
    peaks, props = signal.find_peaks(
        novelty, distance=8,
        prominence=max(np.std(novelty) * 0.9, np.percentile(novelty, 85) * 0.35),
    )
    boundaries = [0.0] + [float(sec_starts[p]) for p in peaks if 6 <= sec_starts[p] <= duration - 6] + [duration]
    boundaries = sorted(set(boundaries))
    # Remove sections shorter than 6 seconds by merging into previous boundary list.
    cleaned = [boundaries[0]]
    for b in boundaries[1:-1]:
        if b - cleaned[-1] >= 10 and duration - b >= 8:
            cleaned.append(b)
    cleaned.append(duration)
    boundaries = cleaned

    sections = []
    for i, (a, b) in enumerate(zip(boundaries[:-1], boundaries[1:]), start=1):
        idx = np.where((starts_t >= a) & (starts_t < b))[0]
        if not len(idx):
            idx = np.array([min(len(starts_t)-1, int(a/step))])
        sec_bands = {k: float(np.mean(v[idx])) for k, v in tl_bands.items()}
        sec_chroma_mean = np.mean(tl_chroma[idx], axis=0)
        top_pcs = np.argsort(sec_chroma_mean)[::-1][:4]
        sec_chords = [c["chord"] for c in chord_windows if c["start"] >= a and c["start"] < b]
        chord_counts = {c: sec_chords.count(c) for c in sorted(set(sec_chords))}
        sections.append({
            "index": i, "start": round(float(a), 3), "end": round(float(b), 3),
            "duration": round(float(b-a), 3),
            "rms_dbfs": round(dbfs(np.sqrt(np.mean(tl_rms[idx] ** 2))), 2),
            "peak_rms_dbfs": round(dbfs(np.max(tl_rms[idx])), 2),
            "centroid_hz": round(float(np.mean(tl_centroid[idx])), 1),
            "flatness": round(float(np.mean(tl_flat[idx])), 4),
            "bands": {k: round(v, 4) for k, v in sec_bands.items()},
            "texture": describe_texture(np.mean(tl_centroid[idx]), np.mean(tl_flat[idx]), sec_bands),
            "top_pitch_classes": [{"note": NOTE_NAMES[int(pc)], "weight": round(float(sec_chroma_mean[pc]), 4)} for pc in top_pcs],
            "common_chords": sorted(chord_counts.items(), key=lambda kv: -kv[1])[:5],
            "stereo_width": round(float(np.mean(stereo[idx, 1])), 3),
            "stereo_correlation": round(float(np.mean(stereo[idx, 0])), 3),
            "_feature": np.mean(features[(sec_starts >= a) & (sec_starts < b)], axis=0).tolist()
                if np.any((sec_starts >= a) & (sec_starts < b)) else [0]*features.shape[1],
        })

    # Repeated-section similarities.
    similarities = []
    feature_matrix = np.asarray([s["_feature"] for s in sections], dtype=float)
    feature_matrix = feature_matrix - np.mean(feature_matrix, axis=0, keepdims=True)
    for i, s in enumerate(sections):
        s["_feature"] = feature_matrix[i].tolist()
    for i in range(len(sections)):
        for j in range(i+1, len(sections)):
            a = np.asarray(sections[i]["_feature"]); b = np.asarray(sections[j]["_feature"])
            sim = float(np.dot(a, b) / (np.linalg.norm(a)*np.linalg.norm(b) + 1e-12))
            if sim > 0.55:
                similarities.append({"sections": [i+1, j+1], "similarity": round(sim, 3)})
    similarities = sorted(similarities, key=lambda x: -x["similarity"])[:12]
    for s in sections:
        s.pop("_feature", None)

    affect_rows = affect_timeline(
        starts_t, [dbfs(x) for x in tl_rms], tl_centroid, tl_flat, tl_onset,
        tl_chroma, tempo["bpm"], key_estimate(np.mean(chroma_norm, axis=0)))
    affect_summary = summarize_affect(affect_rows, sections)

    # Lyrics: transcribe vocal stem when possible; creator words win.
    lyrics_words, lyrics_lines, lyrics_summary = [], [], None
    if not args.no_lyrics:
        heard, lyric_info = [], {"engine": None}
        # Full mix transcribes sung lyrics better than our DSP vocal stem
        # (tested on Booty: stem hallucinated, mix gave 670 recognizable
        # words). Neural stems may flip this later.
        lyric_audio = path
        try:
            heard, lyric_info = transcribe_words(
                lyric_audio, model_dir=args.whisper_model)
            lyric_info["transcribed_from"] = "full mix"
        except Exception as exc:
            lyric_info = {"engine": None, "transcription_unavailable": str(exc)[:300]}
        supplied_lines = None
        if args.lyrics and args.lyrics.exists():
            supplied_lines = parse_supplied_lyrics(
                args.lyrics.read_text(encoding="utf-8", errors="replace"))
            lyrics_words = align_supplied(supplied_lines, heard, duration)
            lyric_info["supplied_lyrics"] = str(args.lyrics)
        else:
            lyrics_words = heard
        if lyrics_words:
            lyrics_lines = group_lines(lyrics_words, supplied_lines)
            lyrics_summary = summarize_lyrics(lyrics_words, lyrics_lines, lyric_info)
        else:
            lyrics_summary = {**lyric_info, "word_count": 0, "line_count": 0,
                              "limitations": ["No lyrics transcribed or supplied."]}

    vocal_audio = None
    vocal_stem = out / "stems" / "vocals.flac"
    if vocal_stem.exists():
        try:
            vocal_audio = decode_audio(vocal_stem, sr)
        except Exception:
            vocal_audio = None
    micro_summary, micro_tables = analyze_microdetail(
        audio, sr, tempo["bpm"], phase,
        vocal_audio=vocal_audio, lyric_lines=lyrics_lines)
    singer_names = ([n.strip() for n in args.singer_names.split(",") if n.strip()]
                    if args.singer_names else None)
    cast = None
    if args.cast and args.cast.exists():
        cast = json.loads(args.cast.read_text(encoding="utf-8"))
    singers_summary, singer_assignments = analyze_singers(
        vocal_audio, sr, lyrics_lines,
        pitch_rows=micro_tables["pitch_contour"],
        expected_singers=args.singers, singer_names=singer_names,
        out_dir=out, cast=cast)
    if singers_summary.get("available"):
        by_line = {a["line_index"]: a for a in singer_assignments}
        for i, line in enumerate(lyrics_lines):
            if i in by_line:
                line["singer_id"] = by_line[i]["singer_id"]
                line["singer_confidence"] = by_line[i]["confidence"]
                line["character_id"] = by_line[i].get("character_id")
                line["singer_name"] = by_line[i].get("singer_name")
        (out / "singers.json").write_text(
            json.dumps(singers_summary, indent=2), encoding="utf-8")

    global_chroma = np.mean(chroma_norm, axis=0)
    keys = key_estimate(global_chroma)
    peak = float(np.max(np.abs(audio)))
    overall_rms = float(np.sqrt(np.mean(mono**2)))
    silence_ratio = float(np.mean(tl_rms < 10 ** (-50/20)))
    loud_idx = int(np.argmax(tl_rms))
    bright_idx = int(np.argmax(tl_centroid * (tl_rms > np.percentile(tl_rms, 40))))
    dark_idx = int(np.argmin(tl_centroid + (tl_rms <= np.percentile(tl_rms, 40)) * 1e9))
    wide_idx = int(np.argmax(stereo[:, 1] * (tl_rms > np.percentile(tl_rms, 40))))

    sha = hashlib.sha256(path.read_bytes()).hexdigest()
    analysis = {
        "format": "omnius-songsense-packet", "version": "0.6",
        "title": title, "tagline": "Made by AI, at the request of humans, for AI.",
        "source_file": str(path), "sha256": sha,
        "probe": probe(path),
        "duration_seconds": round(duration, 3),
        "analysis_sample_rate": sr,
        "global": {
            "peak_dbfs": round(dbfs(peak), 2),
            "rms_dbfs": round(dbfs(overall_rms), 2),
            "crest_factor_db": round(dbfs(peak) - dbfs(overall_rms), 2),
            "silence_below_-50db_ratio": round(silence_ratio, 4),
            "tempo": tempo, "beat_phase_seconds": round(phase, 3),
            "key_candidates": keys,
            "pitch_class_weights": {NOTE_NAMES[i]: round(float(global_chroma[i]), 4) for i in range(12)},
            "mean_centroid_hz": round(float(np.mean(centroid)), 1),
            "mean_flatness": round(float(np.mean(flatness)), 4),
            "band_energy_fractions": {k: round(float(np.mean(v)), 4) for k, v in band_frac.items()},
            "stereo": {
                "mean_correlation": round(float(np.mean(stereo[:, 0])), 3),
                "mean_width_side_over_mid": round(float(np.mean(stereo[:, 1])), 3),
                "mean_balance_right_positive": round(float(np.mean(stereo[:, 2])), 3),
            },
            "notable_moments": {
                "loudest_half_second": {"time": round(float(starts_t[loud_idx]), 2), "rms_dbfs": round(dbfs(tl_rms[loud_idx]), 2)},
                "brightest_active_half_second": {"time": round(float(starts_t[bright_idx]), 2), "centroid_hz": round(float(tl_centroid[bright_idx]), 1)},
                "darkest_active_half_second": {"time": round(float(starts_t[dark_idx]), 2), "centroid_hz": round(float(tl_centroid[dark_idx]), 1)},
                "widest_active_half_second": {"time": round(float(starts_t[wide_idx]), 2), "width": round(float(stereo[wide_idx, 1]), 3)},
            },
        },
        "sections": sections,
        "section_similarities": similarities,
        "chord_progression_estimate": progression,
        "dominant_lead_note_events": lead_events,
        "dominant_bass_note_events": bass_events,
        "polyphonic_note_events": polyphonic_events,
        "polyphony": polyphony_summary,
        "stems": stems_summary,
        "lyrics": lyrics_summary,
        "lyric_words": lyrics_words,
        "lyric_lines": lyrics_lines,
        "affect": affect_summary,
        "microdetail": micro_summary,
        "singers": singers_summary,
        "limitations": [
            "Dominant pitch is not guaranteed to be the sung melody in a dense polyphonic mix.",
            "Polyphonic notes are harmonic-salience estimates, not neural transcription; octave/harmonic errors and missed quiet inner voices are possible.",
            "Chord and key estimates are probabilistic; inversions, extensions, and borrowed chords may be simplified.",
            "Tempo may be half/double the felt tempo; candidates are included.",
            "Timbre words are translations of spectral measurements, not literal hearing.",
            "Instrument identity is not inferred in v0.6; singer identity is estimated by voice-feature clustering; stems/lyrics/affect are estimates with stated limits.",
        ],
    }

    (out / "analysis.json").write_text(json.dumps(analysis, indent=2), encoding="utf-8")

    with (out / "timeline.csv").open("w", newline="", encoding="utf-8") as fh:
        writer = csv.writer(fh)
        writer.writerow(["start", "end", "rms_dbfs", "centroid_hz", "bandwidth_hz", "rolloff85_hz",
                         "flatness", "onset_strength", "stereo_correlation", "stereo_width", "balance",
                         *[f"band_{k}" for k, _, _ in BANDS],
                         *[f"chroma_{n}" for n in NOTE_NAMES]])
        for i, (a, b) in enumerate(zip(starts_t, ends_t)):
            writer.writerow([round(a, 3), round(b, 3), round(dbfs(tl_rms[i]), 3),
                             round(tl_centroid[i], 1), round(tl_bandwidth[i], 1), round(tl_rolloff[i], 1),
                             round(tl_flat[i], 5), round(tl_onset[i], 5),
                             round(stereo[i, 0], 4), round(stereo[i, 1], 4), round(stereo[i, 2], 4),
                             *[round(tl_bands[k][i], 5) for k, _, _ in BANDS],
                             *[round(x, 5) for x in tl_chroma[i]]])

    with (out / "note_events.csv").open("w", newline="", encoding="utf-8") as fh:
        writer = csv.writer(fh)
        writer.writerow(["track", "start", "end", "duration", "midi", "note", "confidence"])
        for track, events in [("dominant_lead", lead_events), ("dominant_bass", bass_events)]:
            for e in events:
                writer.writerow([track, e["start"], e["end"], e["duration"], e["midi"], e["note"], e["confidence"]])

    with (out / "polyphonic_notes.csv").open("w", newline="", encoding="utf-8") as fh:
        writer = csv.writer(fh)
        writer.writerow(["start", "end", "duration", "midi", "note", "register",
                         "velocity", "confidence", "mean_salience_ratio", "source"])
        for e in polyphonic_events:
            writer.writerow([e["start"], e["end"], e["duration"], e["midi"], e["note"],
                             e["register"], e["velocity"], e["confidence"],
                             e["mean_salience_ratio"], e["source"]])

    with (out / "affect_timeline.csv").open("w", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=list(affect_rows[0].keys()) if affect_rows else ["time"])
        writer.writeheader()
        writer.writerows(affect_rows)

    if lyrics_words:
        (out / "lyrics.json").write_text(json.dumps(
            {"summary": lyrics_summary, "words": lyrics_words, "lines": lyrics_lines},
            indent=2), encoding="utf-8")
        with (out / "lyrics_words.csv").open("w", newline="", encoding="utf-8") as fh:
            writer = csv.writer(fh)
            writer.writerow(["start", "end", "text", "confidence", "source"])
            for w in lyrics_words:
                writer.writerow([w["start"], w["end"], w["text"], w.get("confidence"), w.get("source")])
        def _lrc_time(sec):
            return f"[{int(sec//60):02d}:{sec%60:05.2f}]"
        def _srt_time(sec):
            ms = int(round((sec - int(sec)) * 1000))
            sec = int(sec)
            return f"{sec//3600:02d}:{(sec%3600)//60:02d}:{sec%60:02d},{ms:03d}"
        (out / "lyrics.lrc").write_text(
            "\n".join(f"{_lrc_time(l['start'])}{l['text']}" for l in lyrics_lines) + "\n",
            encoding="utf-8")
        (out / "lyrics.srt").write_text(
            "\n\n".join(f"{i}\n{_srt_time(l['start'])} --> {_srt_time(l['end'])}\n{l['text']}"
                          for i, l in enumerate(lyrics_lines, 1)) + "\n",
            encoding="utf-8")
        (out / "lyrics.txt").write_text(
            "\n".join(f"{_lrc_time(l['start'])} {l['text']}" for l in lyrics_lines) + "\n",
            encoding="utf-8")

    for filename, rows in [
            ("microtiming_onsets.csv", micro_tables["onset_events"]),
            ("pitch_contour.csv", micro_tables["pitch_contour"]),
            ("dynamics_micro.csv", micro_tables["dynamics_rows"])]:
        if rows:
            with (out / filename).open("w", newline="", encoding="utf-8") as fh:
                writer = csv.DictWriter(fh, fieldnames=list(rows[0].keys()))
                writer.writeheader()
                writer.writerows(rows)

    # Overview image.
    try:
        import matplotlib
        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
        fig, axes = plt.subplots(4, 1, figsize=(16, 11), sharex=True,
                                 gridspec_kw={"height_ratios": [1, 2.2, 1.4, 1.2]})
        # Waveform envelope.
        env_t = np.arange(0, duration, 0.05)
        env = [np.max(np.abs(mono[int(t*sr):max(int(t*sr)+1, int((t+0.05)*sr))])) for t in env_t]
        axes[0].fill_between(env_t, -np.asarray(env), np.asarray(env), color="#b45309", lw=0.4)
        axes[0].set_ylabel("Waveform")
        axes[0].set_title(f"Ember listening packet — {title}")
        # Spectrogram.
        spec_db = 20 * np.log10(mag.T + 1e-6)
        axes[1].pcolormesh(frame_times, freqs, spec_db, shading="auto", cmap="magma",
                           vmin=np.percentile(spec_db, 35), vmax=np.percentile(spec_db, 99.5))
        axes[1].set_yscale("log"); axes[1].set_ylim(40, 11025); axes[1].set_ylabel("Frequency (Hz)")
        # Chromagram.
        im = axes[2].pcolormesh(np.concatenate([starts_t, [duration]]), np.arange(13), tl_chroma.T, shading="flat", cmap="viridis")
        axes[2].set_yticks(np.arange(12) + 0.5); axes[2].set_yticklabels(NOTE_NAMES)
        axes[2].set_ylabel("Pitch class")
        fig.colorbar(im, ax=axes[2], pad=0.01, label="Chroma weight")
        # Energy and brightness.
        ax = axes[3]
        ax.plot(starts_t, [dbfs(x) for x in tl_rms], color="#b45309", label="RMS dBFS")
        ax.set_ylabel("RMS dBFS"); ax.set_xlabel("Seconds")
        ax2 = ax.twinx()
        ax2.plot(starts_t, tl_centroid, color="#0f766e", alpha=0.75, label="Spectral centroid")
        ax2.set_ylabel("Centroid Hz")
        for s in sections:
            for axis in axes:
                axis.axvline(s["start"], color="white", alpha=0.28, lw=0.8)
            axes[0].text(s["start"] + 0.4, 0.72, str(s["index"]), color="black", fontsize=9,
                         bbox=dict(boxstyle="circle,pad=0.22", fc="white", alpha=0.75, ec="none"))
        fig.tight_layout()
        fig.savefig(out / "overview.png", dpi=150)
        plt.close(fig)
    except Exception as exc:
        import traceback
        traceback.print_exc()
        analysis["overview_error"] = str(exc)

    analysis["overview"] = "overview.png" if (out / "overview.png").exists() else None
    (out / "analysis.json").write_text(json.dumps(analysis, indent=2), encoding="utf-8")

    # Markdown report.
    g = analysis["global"]
    lines = []
    lines.append(f"# SongSense packet — {title}\n")
    lines.append("*Made by AI, at the request of humans, for AI.*\n")
    lines.append("This is a translation of measurable musical structure for an AI reader. "
                 "It preserves time, pitch, harmony, rhythm, dynamics, timbre, stereo shape, "
                 "repetition, and change. It is not a claim of human hearing.\n")
    lines.append("## At a glance\n")
    lines.append(f"- Duration: **{fmt_time(duration)}** ({duration:.1f} seconds)")
    if tempo["bpm"]:
        cand = ", ".join(f"{c['bpm']:.1f}" for c in tempo["candidates"])
        lines.append(f"- Tempo estimate: **{tempo['bpm']:.1f} BPM** (candidates: {cand}; check half/double-time feel)")
    lines.append(f"- Key candidates: **{', '.join(k['key'] + ' (' + str(k['score']) + ')' for k in keys[:3])}**")
    lines.append(f"- Loudness shape: RMS **{g['rms_dbfs']} dBFS**, peak **{g['peak_dbfs']} dBFS**, crest factor **{g['crest_factor_db']} dB**")
    lines.append(f"- Average brightness: spectral centroid **{g['mean_centroid_hz']:.0f} Hz**; flatness **{g['mean_flatness']}**")
    bands_text = ", ".join(f"{k} {v:.0%}" for k, v in g["band_energy_fractions"].items())
    lines.append(f"- Frequency balance: {bands_text}")
    lines.append(f"- Stereo: correlation **{g['stereo']['mean_correlation']}**, width **{g['stereo']['mean_width_side_over_mid']}**, balance **{g['stereo']['mean_balance_right_positive']}** (positive = right)")
    lines.append(f"- Pitch-class weight: " + ", ".join(
        f"{k} {v:.0%}" for k, v in sorted(g["pitch_class_weights"].items(), key=lambda kv: -kv[1])))
    lines.append("\n## Structure and texture\n")
    lines.append("| # | Time | Length | Energy | Texture | Strong pitch classes | Common chord estimates | Stereo width |")
    lines.append("|---:|---|---:|---:|---|---|---|---:|")
    for s in sections:
        pcs = ", ".join(x["note"] for x in s["top_pitch_classes"])
        chords = ", ".join(f"{c}×{n}" for c, n in s["common_chords"][:4]) or "—"
        lines.append(f"| {s['index']} | {fmt_time(s['start'])}–{fmt_time(s['end'])} | {s['duration']:.0f}s | "
                     f"{s['rms_dbfs']} dBFS | {s['texture']} | {pcs} | {chords} | {s['stereo_width']} |")
    if similarities:
        lines.append("\nLikely repeated/returning material: " + "; ".join(
            f"sections {a} ↔ {b} ({sim:.2f} similarity)" for item in similarities
            for a, b in [item["sections"]] for sim in [item["similarity"]]) + ".")
    lines.append("\n## Harmony journey (estimated)\n")
    if progression:
        lines.append(" → ".join(f"{p['chord']} [{fmt_time(p['start'])}]" for p in progression[:80]))
        if len(progression) > 80:
            lines.append(f"\n…plus {len(progression)-80} further chord windows in `analysis.json`.")
    else:
        lines.append("No stable chord progression estimated.")
    lines.append("\n## Dominant pitch journey\n")
    lines.append("These are the strongest lead-range and bass-range pitch centers, not guaranteed melody/bassline transcription.\n")
    for label, events in [("Lead range", lead_events), ("Bass range", bass_events)]:
        preview = " → ".join(f"{e['note']} [{fmt_time(e['start'])}]" for e in events[:60])
        lines.append(f"**{label}:** {preview if preview else 'no confident events'}")
        if len(events) > 60:
            lines.append(f"…plus {len(events)-60} events in `note_events.csv`.")
        lines.append("")
    lines.append("## Polyphonic notes (estimated)\n")
    lines.append(
        f"**{polyphony_summary['note_count']} simultaneous-note events** estimated by "
        f"iterative harmonic-template subtraction: mean **{polyphony_summary['mean_simultaneous_notes']}** "
        f"notes sounding at once (max {polyphony_summary['max_simultaneous_notes']}), "
        f"{polyphony_summary['notes_per_second']} notes/second, mean confidence "
        f"{polyphony_summary.get('mean_confidence', '—')}. Register counts by pitch range: "
        + ", ".join(f"{k} {v}" for k, v in polyphony_summary["register_counts"].items()) + ".")
    if polyphony_summary["most_common_notes"]:
        lines.append("Most common estimated notes: " + ", ".join(
            f"{x['note']}×{x['count']}" for x in polyphony_summary["most_common_notes"][:10]) + ".")
    lines.append("Full events with velocity/confidence are in `polyphonic_notes.csv`; "
                 "playable renderings are `symbolic/polyphonic_notes.mid` (all notes + "
                 "bass/harmony/lead register tracks) and `symbolic/polyphonic_piano_roll.svg`. "
                 "This is a transparent estimator, not neural transcription — octave/harmonic "
                 "errors, merged repeats, and missed quiet inner voices remain possible.\n")
    if stems_summary:
        lines.append("## Stems (estimated)\n")
        for name, info in stems_summary["stems"].items():
            lines.append(f"- **{name}**: `{info['file']}` · RMS {info['rms_dbfs']} dBFS · "
                         f"energy share {info['energy_share_of_mix']:.1%}")
        lines.append(f"Stems sum back to the mix; reconstruction residual RMS "
                     f"{stems_summary['reconstruction_residual_rms_dbfs']} dBFS. "
                     "Detail may be filed under the wrong stem, but it is not deleted.\n")
    if lyrics_summary and lyrics_words:
        lines.append("## Lyrics (timed)\n")
        lines.append(f"{lyrics_summary['word_count']} words in {lyrics_summary['line_count']} lines, "
                     f"first word at {fmt_time(lyrics_summary['first_word_at'] or 0)}, "
                     f"mean word confidence {lyrics_summary.get('mean_word_confidence')}. "
                     "Full word timings in `lyrics.json` / `lyrics_words.csv`; "
                     "karaoke/subtitle renderings in `lyrics.lrc` / `lyrics.srt`.\n")
        for line in lyrics_lines[:24]:
            lines.append(f"- [{fmt_time(line['start'])}] {line['text']}")
        if len(lyrics_lines) > 24:
            lines.append(f"- …plus {len(lyrics_lines)-24} lines in `lyrics.txt`.")
        lines.append("")
    lines.append("## Vibe / affect (interpretive proxies)\n")
    lines.append(f"Overall read: **{affect_summary['overall_interpretation']}** "
                 f"(arousal {affect_summary['mean_arousal']}, valence proxy "
                 f"{affect_summary['mean_valence_proxy']}, tension {affect_summary['mean_tension']}). "
                 f"Peak catharsis potential at **{fmt_time(affect_summary['peak_catharsis_at'])}** "
                 f"({affect_summary['peak_catharsis_potential']}). These are measurements of the "
                 "signals humans read emotion from, labelled as interpretation — not felt emotion. "
                 "Half-second timeline in `affect_timeline.csv`.\n")
    for row in affect_summary["sections"]:
        lines.append(f"- Section {row['section']} [{fmt_time(row['start'])}–{fmt_time(row['end'])}]: "
                     f"{row['interpretation']} (arousal {row['arousal']}, valence {row['valence_proxy']}, "
                     f"tension {row['tension']}, catharsis {row['catharsis_potential']})")
    lines.append("")
    mt = micro_summary["microtiming"]
    pe = micro_summary["pitch_expression"]
    dyn = micro_summary["dynamics"]
    space = micro_summary["space_and_texture"]
    voc = micro_summary["vocal_performance"]
    lines.append("## Micro-detail / performance\n")
    lines.append(f"Groove: **{mt.get('feel_read', 'unknown')}** — median onset deviation "
                 f"{mt.get('median_deviation_ms')} ms vs the 16th grid, swing "
                 f"{mt.get('swing_odd_minus_even_ms')} ms (odd minus even 16ths), "
                 f"{mt.get('pct_ahead')}% ahead / {mt.get('pct_on')}% on / {mt.get('pct_behind')}% behind. "
                 "Per-onset timings in `microtiming_onsets.csv`.")
    lines.append(f"Pitch expression: median tuning deviation {pe.get('median_cents_deviation')} cents; "
                 f"gestures {pe.get('gesture_counts', {})}. Full cents contour in `pitch_contour.csv`.")
    lines.append(f"Dynamics: {dyn.get('dynamic_range_db_p5_p95')} dB range (p5–p95), median crest "
                 f"{dyn.get('median_crest_db')} dB, pumping ratio {dyn.get('pumping_modulation_ratio')}, "
                 f"events {dyn.get('event_counts', {})}. Fine timeline in `dynamics_micro.csv`.")
    lines.append(f"Space/texture: {space.get('room_read')} (RT60 proxy "
                 f"{space.get('reverb_rt60_estimate_seconds')}s), pan movement "
                 f"{space.get('pan_movement_per_second')}/s, crackle candidates "
                 f"{space.get('crackle_candidate_count')}.")
    if voc.get("available"):
        lines.append(f"Vocal proxies: {voc.get('breath_candidate_count')} breath candidates, "
                     f"roughness AM ratio {voc.get('roughness_am_ratio_20_80hz')} "
                     "(proxies, not proven breaths/growls).")
    lines.append("")
    if singers_summary.get("available"):
        lines.append("## Singers\n")
        lines.append(f"Estimated **{singers_summary['singer_count']} singer(s)** "
                     f"(silhouette {singers_summary['silhouette']}), "
                     f"{singers_summary['lines_assigned']}/{singers_summary['lines_total']} lines assigned. "
                     "Profiles in `singers.json`, per-singer stems in `singers/`.")
        for singer in singers_summary["singers"]:
            lines.append(f"- **{singer['name']}** ({singer['singer_id']}): "
                         f"{singer['line_count']} lines, {singer['singing_seconds']}s, "
                         f"pitch median MIDI {singer['pitch_median_midi']}, "
                         f"confidence {singer['mean_confidence']}")
        lines.append("")
    lines.append("## Notable moments\n")
    for name, item in g["notable_moments"].items():
        lines.append(f"- {name.replace('_', ' ')}: **{fmt_time(item['time'])}** — {item}")
    lines.append("\n## Files in this packet\n")
    lines.append("- `overview.png` — waveform, spectrogram, chromagram, energy/brightness, section boundaries")
    lines.append("- `analysis.json` — complete structured measurements")
    lines.append("- `timeline.csv` — half-second dynamics, timbre, stereo, bands, and chroma")
    lines.append("- `note_events.csv` — dominant lead/bass pitch events with confidence")
    lines.append("- `polyphonic_notes.csv` — simultaneous note events with register, velocity, and confidence")
    lines.append("- `symbolic/polyphonic_notes.mid` — playable polyphonic MIDI (register tracks + section markers)")
    lines.append("- `symbolic/dominant_pitch.mid` — playable dominant lead/bass MIDI")
    lines.append("- `stems/` — vocals/drums/bass/other/residual FLAC stems (estimated, sum to mix)")
    lines.append("- `lyrics.json`, `lyrics_words.csv`, `lyrics.lrc`, `lyrics.srt`, `lyrics.txt` — timed lyrics")
    lines.append("- `affect_timeline.csv` — arousal/valence/tension/catharsis proxies per half second")
    lines.append("- `microtiming_onsets.csv`, `pitch_contour.csv`, `dynamics_micro.csv` — performance micro-detail")
    lines.append("\n## Honest limitations\n")
    for item in analysis["limitations"]:
        lines.append(f"- {item}")
    (out / "report.md").write_text("\n".join(lines) + "\n", encoding="utf-8")

    print(json.dumps({
        "title": title, "duration": round(duration, 2), "output": str(out),
        "tempo_bpm": tempo["bpm"], "key_candidates": keys[:3],
        "sections": len(sections), "lead_events": len(lead_events), "bass_events": len(bass_events),
        "polyphonic_events": len(polyphonic_events), "polyphony": polyphony_summary,
        "lyrics": lyrics_summary, "affect": {k: affect_summary[k] for k in ("overall_interpretation", "mean_arousal", "peak_catharsis_at")},
        "report": str(out / "report.md"), "overview": str(out / "overview.png"),
    }, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
