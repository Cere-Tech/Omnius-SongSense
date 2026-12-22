#!/usr/bin/env python3
"""Singer identity layer for Omnius SongSense.

Who is singing which line?  Transparent voice-feature clustering:
per lyric line, extract MFCC timbre, pitch register/spread, spectral
tilt and roughness from the vocal stem, then cluster lines into singer
identities (k chosen by silhouette, or creator-specified).  Each singer
gets a portable profile (voice centroid, pitch range, lines, time) and
a segment-gated per-singer stem.  Creator naming maps clusters to real
names; without it, singers are Singer 1..N by first appearance.

Honest limits: this is feature clustering, not neural diarization.
Similar voices merge, one singer's register shifts can split, chorus /
gang lines form their own cluster, and the vocal stem itself leaks.
Confidence (distance margin) travels with every assignment so a
consumer knows which lines are certain and which are guesses.
"""
from __future__ import annotations

import json
import subprocess
from pathlib import Path

import numpy as np
from scipy import signal
from scipy.fft import dct


def _mel_filterbank(sr, n_fft, n_mels=26, lo=80, hi=8000):
    def hz_to_mel(f):
        return 2595 * np.log10(1 + f / 700)

    def mel_to_hz(m):
        return 700 * (10 ** (m / 2595) - 1)

    points = mel_to_hz(np.linspace(hz_to_mel(lo), hz_to_mel(min(hi, sr / 2)), n_mels + 2))
    bins = np.floor((n_fft + 1) * points / sr).astype(int)
    fb = np.zeros((n_mels, n_fft // 2 + 1))
    for i in range(n_mels):
        for j in range(bins[i], bins[i + 1]):
            if bins[i + 1] > bins[i]:
                fb[i, j] = (j - bins[i]) / (bins[i + 1] - bins[i])
        for j in range(bins[i + 1], bins[i + 2]):
            if bins[i + 2] > bins[i + 1]:
                fb[i, j] = (bins[i + 2] - j) / (bins[i + 2] - bins[i + 1])
    return fb


def line_features(vocal_mono, sr, line, pitch_rows=None):
    start = max(0, int(line["start"] * sr))
    end = min(len(vocal_mono), int(line["end"] * sr))
    segment = vocal_mono[start:end]
    if len(segment) < sr * 0.15:
        return None
    nperseg, hop = 1024, 256
    freqs, _, z = signal.stft(segment, fs=sr, window="hann", nperseg=nperseg,
                              noverlap=nperseg - hop, boundary="zeros", padded=True)
    mag = np.abs(z).T
    power = mag ** 2
    frame_energy = np.sum(power, axis=1)
    keep = frame_energy > np.percentile(frame_energy, 35)
    if keep.sum() < 3:
        keep = np.ones(len(mag), dtype=bool)
    fb = _mel_filterbank(sr, nperseg)
    mel = np.log(power[keep] @ fb.T + 1e-10)
    mfcc = dct(mel, type=2, axis=1, norm="ortho")[:, 1:13]
    total = np.sum(power[keep], axis=1) + 1e-12
    centroid = np.sum(power[keep] * freqs, axis=1) / total
    tilt = np.sum(power[keep][:, freqs > 4000], axis=1) / total
    flatness = np.exp(np.mean(np.log(power[keep] + 1e-12), axis=1)) / (
        np.mean(power[keep], axis=1) + 1e-12)
    features = list(np.mean(mfcc, axis=0)) + list(np.std(mfcc, axis=0)[:4])
    features += [np.log(np.median(centroid) + 1), np.median(tilt),
                 np.median(flatness)]
    pitch_median, pitch_iqr = None, None
    if pitch_rows:
        vals = [r["midi_float"] for r in pitch_rows
                if line["start"] <= r["time"] <= line["end"]
                and r["confidence"] > 0.55]
        if len(vals) >= 4:
            pitch_median = float(np.median(vals))
            pitch_iqr = float(np.percentile(vals, 75) - np.percentile(vals, 25))
    features += [pitch_median if pitch_median is not None else 60.0,
                 pitch_iqr if pitch_iqr is not None else 4.0]
    return {
        "vector": np.array(features, dtype=float),
        "pitch_median_midi": pitch_median,
        "pitch_iqr_semitones": pitch_iqr,
        "centroid_hz": float(np.median(centroid)),
        "tilt_high_share": float(np.median(tilt)),
    }


def _kmeans(x, k, seed=7, iters=80):
    rng = np.random.default_rng(seed)
    centers = [x[rng.integers(len(x))]]
    for _ in range(k - 1):
        dists = np.min([np.sum((x - c) ** 2, axis=1) for c in centers], axis=0)
        probs = dists / (np.sum(dists) + 1e-12)
        centers.append(x[rng.choice(len(x), p=probs)])
    centers = np.array(centers)
    labels = np.zeros(len(x), dtype=int)
    for _ in range(iters):
        dists = np.array([np.sum((x - c) ** 2, axis=1) for c in centers]).T
        new_labels = np.argmin(dists, axis=1)
        if np.array_equal(new_labels, labels):
            break
        labels = new_labels
        for j in range(k):
            if np.any(labels == j):
                centers[j] = np.mean(x[labels == j], axis=0)
    dists = np.array([np.sum((x - c) ** 2, axis=1) for c in centers]).T
    inertia = float(np.sum(np.min(dists, axis=1)))
    return labels, centers, dists, inertia


def _silhouette(x, labels, k):
    if k < 2 or len(set(labels)) < 2:
        return -1.0
    dist = np.sqrt(np.sum((x[:, None, :] - x[None, :, :]) ** 2, axis=2))
    scores = []
    for i in range(len(x)):
        same = labels == labels[i]
        same[i] = False
        a = np.mean(dist[i, same]) if same.any() else 0.0
        b = min(np.mean(dist[i, labels == j]) for j in range(k)
                if j != labels[i] and np.any(labels == j))
        scores.append((b - a) / max(a, b, 1e-9))
    return float(np.mean(scores))


def cluster_singers(feature_rows, expected_singers=None, max_singers=8):
    x = np.stack([r["vector"] for r in feature_rows])
    # Weight pitch register up: it is the strongest human identity cue here.
    weights = np.ones(x.shape[1])
    weights[-2] = 2.0
    x = x * weights
    mean, std = np.mean(x, axis=0), np.std(x, axis=0) + 1e-9
    xz = (x - mean) / std
    if expected_singers:
        candidates = [expected_singers]
    else:
        candidates = list(range(1, min(max_singers, len(x) - 1) + 1))
    best = None
    for k in candidates:
        if k == 1:
            labels = np.zeros(len(x), dtype=int)
            centers = np.mean(xz, axis=0, keepdims=True)
            dists = np.sum((xz - centers[0]) ** 2, axis=1, keepdims=True)
            score = 0.0
        else:
            labels, centers, dists, _ = _kmeans(xz, k)
            score = _silhouette(xz, labels, k)
        if best is None or score > best[0]:
            best = (score, k, labels, centers, dists)
    score, k, labels, centers, dists = best
    return {
        "k": int(k), "labels": labels, "centers_z": centers,
        "distances": np.sqrt(np.maximum(dists, 0)),
        "silhouette": round(float(score), 3),
        "feature_mean": mean, "feature_std": std, "weights": weights,
    }


def _encode_flac(audio, sr, path: Path):
    path.parent.mkdir(parents=True, exist_ok=True)
    pcm = (np.clip(audio, -1, 1) * 32767).astype("<i2")
    channels = audio.shape[1] if audio.ndim > 1 else 1
    try:
        subprocess.run(
            ["ffmpeg", "-y", "-v", "error", "-f", "s16le", "-ar", str(sr),
             "-ac", str(channels), "-i", "-", "-c:a", "flac", str(path)],
            input=pcm.tobytes(), check=True)
        return path
    except Exception:
        return None


def analyze_singers(vocal_audio, sr, lyric_lines, pitch_rows=None,
                    expected_singers=None, singer_names=None,
                    out_dir=None, cast=None):
    """cast: {"singers": [{character_id, name, aliases, persona_ref,
    beatstorm_ref, voice_centroid, pitch_median_midi,
    cue_line_indices, cue_text_contains}]} — identity cues from
    Beatstorm/Persona. Creator cues win over clustering."""
    if vocal_audio is None or not lyric_lines:
        return {"available": False,
                "reason": "needs vocal stem and timed lyric lines"}, []
    mono = np.mean(vocal_audio, axis=1) if vocal_audio.ndim > 1 else vocal_audio
    rows, usable = [], []
    for i, line in enumerate(lyric_lines):
        feats = line_features(mono, sr, line, pitch_rows)
        if feats is not None:
            rows.append(feats)
            usable.append(i)
    if len(rows) < 4:
        return {"available": False, "reason": "too few usable lyric lines"}, []
    cast_singers = (cast or {}).get("singers") or []
    if cast_singers and not expected_singers:
        expected_singers = len(cast_singers)
    result = cluster_singers(rows, expected_singers=expected_singers)
    labels, dists = result["labels"], result["distances"]
    # Order singers by first appearance for stable, human-friendly IDs.
    order = []
    for label in labels:
        if label not in order:
            order.append(label)
    remap = {old: new for new, old in enumerate(order)}
    # Map clusters to cast identities using cues + enrolled voice data.
    cue_for_line = {}
    for cast_index, member in enumerate(cast_singers):
        for idx in member.get("cue_line_indices") or []:
            cue_for_line[int(idx)] = cast_index
        for needle in member.get("cue_text_contains") or []:
            for i, line in enumerate(lyric_lines):
                if needle.lower() in line.get("text", "").lower():
                    cue_for_line[i] = cast_index
    cluster_to_cast = {}
    if cast_singers:
        scores = []
        for cluster in range(result["k"]):
            positions = [pos for pos in range(len(usable))
                         if remap[int(labels[pos])] == cluster]
            for cast_index, member in enumerate(cast_singers):
                score = 0.0
                score += 10.0 * sum(
                    1 for pos in positions
                    if cue_for_line.get(usable[pos]) == cast_index)
                centroid = member.get("voice_centroid")
                if centroid and len(centroid) == len(rows[0]["vector"]):
                    cluster_centroid = np.mean(
                        [rows[pos]["vector"] for pos in positions], axis=0)
                    score -= float(np.linalg.norm(
                        cluster_centroid - np.array(centroid))) * 0.1
                pitch = member.get("pitch_median_midi")
                pitches = [rows[pos]["pitch_median_midi"] for pos in positions
                           if rows[pos]["pitch_median_midi"] is not None]
                if pitch is not None and pitches:
                    score -= abs(float(np.median(pitches)) - float(pitch)) * 0.2
                scores.append((score, cluster, cast_index))
        used_clusters, used_cast = set(), set()
        for score, cluster, cast_index in sorted(scores, reverse=True):
            if cluster not in used_clusters and cast_index not in used_cast:
                cluster_to_cast[cluster] = cast_index
                used_clusters.add(cluster)
                used_cast.add(cast_index)
    assignments = []
    for pos, line_index in enumerate(usable):
        cluster = remap[int(labels[pos])]
        singer = cluster_to_cast.get(cluster, cluster)
        sorted_d = np.sort(dists[pos])
        margin = float(sorted_d[1] - sorted_d[0]) if len(sorted_d) > 1 else 1.0
        confidence = float(np.clip(0.45 + margin * 0.35, 0.05, 0.97))
        source = "voice_cluster"
        if line_index in cue_for_line:
            singer = cue_for_line[line_index]
            confidence = 1.0
            source = "creator_cue"
        elif cast_singers and cluster in cluster_to_cast:
            source = "cast_match"
        line = lyric_lines[line_index]
        member = cast_singers[singer] if singer < len(cast_singers) else {}
        assignments.append({
            "line_index": line_index,
            "start": line["start"], "end": line["end"],
            "text": line.get("text", ""),
            "singer_id": f"singer_{singer + 1}",
            "character_id": member.get("character_id"),
            "singer_name": member.get("name"),
            "identity_source": source,
            "confidence": round(confidence, 3),
        })
    singers = []
    for singer in range(result["k"]):
        mine = [a for a in assignments if a["singer_id"] == f"singer_{singer + 1}"]
        positions = [usable.index(a["line_index"]) for a in mine]
        pitches = [rows[p]["pitch_median_midi"] for p in positions
                   if rows[p]["pitch_median_midi"] is not None]
        name = None
        if singer_names and singer < len(singer_names):
            name = singer_names[singer]
        member = cast_singers[singer] if singer < len(cast_singers) else {}
        if member.get("name"):
            name = member["name"]
        profile = {
            "singer_id": f"singer_{singer + 1}",
            "name": name or f"Singer {singer + 1}",
            "named_by_creator": bool(name),
            "character_id": member.get("character_id"),
            "aliases": member.get("aliases") or [],
            "persona_ref": member.get("persona_ref"),
            "beatstorm_ref": member.get("beatstorm_ref"),
            "cue_line_count": sum(1 for a in mine
                                  if a["identity_source"] == "creator_cue"),
            "line_count": len(mine),
            "singing_seconds": round(sum(a["end"] - a["start"] for a in mine), 2),
            "first_line_at": mine[0]["start"] if mine else None,
            "pitch_median_midi": round(float(np.median(pitches)), 2) if pitches else None,
            "pitch_range_midi": [round(float(np.min(pitches)), 2),
                                 round(float(np.max(pitches)), 2)] if pitches else None,
            "centroid_hz_median": round(float(np.median(
                [rows[p]["centroid_hz"] for p in positions])), 1),
            "mean_confidence": round(float(np.mean(
                [a["confidence"] for a in mine])), 3) if mine else None,
            "voice_centroid": [round(float(v), 4) for v in
                               np.mean([rows[p]["vector"] for p in positions], axis=0)],
            "example_lines": [a["text"] for a in mine[:3]],
        }
        if out_dir is not None:
            gated = np.zeros_like(vocal_audio, dtype=float)
            fade = int(sr * 0.03)
            for a in mine:
                s0, s1 = int(a["start"] * sr), int(a["end"] * sr)
                s1 = min(s1, len(gated))
                if s1 <= s0:
                    continue
                segment = vocal_audio[s0:s1].astype(float).copy()
                if len(segment) > 2 * fade:
                    ramp = np.linspace(0, 1, fade)
                    if segment.ndim > 1:
                        segment[:fade] *= ramp[:, None]
                        segment[-fade:] *= ramp[::-1][:, None]
                    else:
                        segment[:fade] *= ramp
                        segment[-fade:] *= ramp[::-1]
                gated[s0:s1] += segment
            stem_path = _encode_flac(
                gated, sr, Path(out_dir) / "singers" / f"singer_{singer + 1}.flac")
            profile["stem"] = (f"singers/singer_{singer + 1}.flac"
                               if stem_path else None)
        singers.append(profile)
    summary = {
        "available": True,
        "method": "voice_feature_clustering_v1",
        "singer_count": result["k"],
        "expected_singers": expected_singers,
        "silhouette": result["silhouette"],
        "lines_assigned": len(assignments),
        "lines_total": len(lyric_lines),
        "singers": singers,
        "cast": {
            "provided": bool(cast_singers),
            "member_count": len(cast_singers),
            "cue_lines": len(cue_for_line),
            "principle": "Creator identity cues win; enrolled voice centroids and pitch match clusters to characters.",
        },
        "assignments": assignments,
        "limitations": [
            "Feature clustering, not neural diarization: similar voices merge, register shifts can split one singer.",
            "Chorus/gang lines may form their own cluster or attach to the loudest voice.",
            "Per-singer stems are segment-gated from the vocal stem; overlap and leakage remain.",
            "Creator naming maps Singer 1..N (first-appearance order) to real identities.",
        ],
    }
    return summary, assignments
