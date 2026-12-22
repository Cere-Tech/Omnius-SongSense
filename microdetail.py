#!/usr/bin/env python3
"""Micro-detail / performance layer for Omnius SongSense.

"No smol detail missed": human ears read emotion from performance detail --
pushing or dragging against the beat, vibrato, scoops and fall-offs, the
silence before an impact, room decay, breaths, hiss.  This layer measures
those signals and preserves them as timelines + events with confidence.

Measured: onset microtiming vs the beat grid (groove/swing), dominant pitch
contour in cents (vibrato/bends/scoops/fall-offs, tuning drift), fine
dynamics (swells, drops, silence, impacts, pumping), stereo movement,
reverb-decay estimate, texture events (risers, crackle, hiss), and vocal
performance proxies (breath candidates, roughness).

Interpretation stays labelled: a breath *candidate* is broadband noise in
a lyric gap, not a proven breath; roughness is amplitude modulation, not a
proven growl.
"""
from __future__ import annotations

import numpy as np
from scipy import signal
from scipy.ndimage import median_filter

NOTE_NAMES = ["C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B"]


def _db(x):
    return 20 * np.log10(np.maximum(np.asarray(x, dtype=float), 1e-12))


def _frames(mono, sr, nperseg=2048, hop=512):
    freqs, times, z = signal.stft(mono, fs=sr, window="hann", nperseg=nperseg,
                                  noverlap=nperseg - hop, boundary="zeros", padded=True)
    return freqs, times, np.abs(z).T  # frames x bins


def onset_microtiming(mono, sr, tempo_bpm, beat_phase):
    freqs, times, mag = _frames(mono, sr)
    logmag = np.log1p(mag * 100)
    flux = np.concatenate([[0], np.sum(np.maximum(np.diff(logmag, axis=0), 0), axis=1)])
    flux = flux / (np.percentile(flux, 99) + 1e-12)
    hop = float(np.median(np.diff(times))) if len(times) > 1 else 512 / sr
    peaks, props = signal.find_peaks(
        flux, distance=max(1, int(0.09 / hop)),
        prominence=max(0.08, np.std(flux) * 0.8))
    bpm = tempo_bpm or 120.0
    beat = 60.0 / bpm
    subdiv = beat / 4  # sixteenth grid
    events = []
    for p in peaks:
        t = float(times[p])
        grid_index = int(round((t - beat_phase) / subdiv))
        grid_time = beat_phase + grid_index * subdiv
        deviation_ms = (t - grid_time) * 1000
        events.append({
            "time": round(t, 3),
            "strength": round(float(flux[p]), 4),
            "subdivision_in_bar": int(grid_index % 16),
            "beat_in_bar": int((grid_index // 4) % 4),
            "deviation_ms": round(float(deviation_ms), 2),
            "feel": "ahead" if deviation_ms < -8 else ("behind" if deviation_ms > 8 else "on"),
        })
    if not events:
        return events, {"onset_count": 0}
    dev = np.array([e["deviation_ms"] for e in events])
    strength = np.array([e["strength"] for e in events])
    groove = []
    for pos in range(16):
        sel = [e for e in events if e["subdivision_in_bar"] == pos]
        if sel:
            groove.append({
                "subdivision_in_bar": pos,
                "count": len(sel),
                "mean_deviation_ms": round(float(np.mean([e["deviation_ms"] for e in sel])), 2),
                "mean_strength": round(float(np.mean([e["strength"] for e in sel])), 4),
            })
    # Swing: odd sixteenths delayed relative to even ones.
    odd = [e["deviation_ms"] for e in events if e["subdivision_in_bar"] % 2 == 1]
    even = [e["deviation_ms"] for e in events if e["subdivision_in_bar"] % 2 == 0]
    swing_ms = float(np.mean(odd) - np.mean(even)) if odd and even else 0.0
    summary = {
        "onset_count": len(events),
        "grid": "16th notes from estimated tempo/phase",
        "mean_deviation_ms": round(float(np.mean(dev)), 2),
        "median_deviation_ms": round(float(np.median(dev)), 2),
        "deviation_std_ms": round(float(np.std(dev)), 2),
        "strength_weighted_mean_deviation_ms": round(
            float(np.average(dev, weights=strength + 1e-9)), 2),
        "pct_ahead": round(float(np.mean(dev < -8) * 100), 1),
        "pct_on": round(float(np.mean(np.abs(dev) <= 8) * 100), 1),
        "pct_behind": round(float(np.mean(dev > 8) * 100), 1),
        "swing_odd_minus_even_ms": round(swing_ms, 2),
        "feel_read": ("pushing ahead of the grid" if np.median(dev) < -8 else
                      "laid back behind the grid" if np.median(dev) > 8 else
                      "locked to the grid"),
        "groove_profile": groove,
        "limitations": ["Grid inherits tempo/phase estimate error; relative groove shape is more reliable than absolute deviation."],
    }
    return events, summary


def pitch_contour(mono, sr, lo_hz=70, hi_hz=1100):
    """Dominant f0 per ~23 ms frame via FFT autocorrelation, in cents."""
    nperseg, hop = 2048, 512
    window = np.hanning(nperseg)
    starts = np.arange(0, max(len(mono) - nperseg, 1), hop)
    frames = np.stack([mono[s:s + nperseg] * window for s in starts])
    frames = frames - np.mean(frames, axis=1, keepdims=True)
    spectrum = np.fft.rfft(frames, n=4096, axis=1)
    autocorr = np.fft.irfft(spectrum * np.conj(spectrum), n=4096, axis=1)[:, :nperseg]
    autocorr = autocorr / (autocorr[:, [0]] + 1e-12)
    min_lag, max_lag = int(sr / hi_hz), int(sr / lo_hz)
    search = autocorr[:, min_lag:max_lag]
    lag = np.argmax(search, axis=1) + min_lag
    confidence = np.max(search, axis=1)
    # Parabolic interpolation for sub-sample lag -> cents precision.
    refined = lag.astype(float)
    for i in range(len(lag)):
        l = lag[i]
        if 0 < l < autocorr.shape[1] - 1:
            a, b, c = autocorr[i, l - 1], autocorr[i, l], autocorr[i, l + 1]
            denom = a - 2 * b + c
            if denom != 0:
                refined[i] = l + 0.5 * (a - c) / denom
    f0 = sr / np.maximum(refined, 1)
    midi_float = 69 + 12 * np.log2(np.maximum(f0, 1) / 440.0)
    nearest = np.rint(midi_float).astype(int)
    cents = (midi_float - nearest) * 100
    rms = np.sqrt(np.mean(frames ** 2, axis=1) + 1e-12)
    times = (starts + nperseg / 2) / sr
    rows = []
    for i in range(len(times)):
        rows.append({
            "time": round(float(times[i]), 3),
            "f0_hz": round(float(f0[i]), 2),
            "midi_float": round(float(midi_float[i]), 3),
            "nearest_note": f"{NOTE_NAMES[nearest[i] % 12]}{nearest[i] // 12 - 1}",
            "cents_deviation": round(float(cents[i]), 1),
            "confidence": round(float(np.clip(confidence[i], 0, 1)), 3),
            "rms_dbfs": round(float(_db(rms[i])), 2),
        })
    return rows, times, midi_float, confidence, rms


def pitch_gestures(rows, times, midi_float, confidence, rms):
    hop = float(np.median(np.diff(times))) if len(times) > 1 else 0.023
    voiced = (confidence > 0.55) & (_db(rms) > -42)
    cents_total = midi_float * 100
    smooth = median_filter(cents_total, size=3, mode="nearest")
    gestures = []
    # Vibrato: sustained near-constant pitch with 3-8 Hz cents oscillation.
    i = 0
    while i < len(times):
        if not voiced[i]:
            i += 1
            continue
        j = i
        while j < len(times) and voiced[j] and abs(smooth[j] - smooth[i]) < 90:
            j += 1
        duration = (j - i) * hop
        if duration >= 0.45:
            segment = smooth[i:j] - np.mean(smooth[i:j])
            if np.std(segment) > 6:
                spec = np.abs(np.fft.rfft(segment * np.hanning(len(segment))))
                freqs = np.fft.rfftfreq(len(segment), d=hop)
                band = (freqs >= 3) & (freqs <= 8)
                if band.any():
                    peak = np.argmax(spec[band])
                    rate = float(freqs[band][peak])
                    depth = float(np.std(segment) * np.sqrt(2))
                    prominence = float(spec[band][peak] / (np.median(spec[band]) + 1e-9))
                    if depth >= 12 and prominence >= 2.5:
                        gestures.append({
                            "type": "vibrato", "start": round(float(times[i]), 3),
                            "end": round(float(times[j - 1]), 3),
                            "rate_hz": round(rate, 2),
                            "depth_cents": round(depth, 1),
                            "note": rows[i]["nearest_note"],
                        })
        i = max(j, i + 1)
    # Bends/slides/scoops/fall-offs: continuous pitch travel.
    velocity = np.gradient(smooth) / max(hop, 1e-9)  # cents per second
    moving = voiced & (np.abs(velocity) > 180)
    i = 0
    while i < len(times):
        if not moving[i]:
            i += 1
            continue
        j = i
        while j < len(times) and (moving[j] or (voiced[j] and j - i < 4)):
            j += 1
        travel = float(smooth[j - 1] - smooth[i])
        duration = (j - i) * hop
        if abs(travel) >= 70 and 0.05 <= duration <= 0.8:
            kind = "bend_up" if travel > 0 else "fall_off"
            gestures.append({
                "type": kind, "start": round(float(times[i]), 3),
                "end": round(float(times[j - 1]), 3),
                "travel_cents": round(travel, 1),
                "from_note": rows[i]["nearest_note"],
                "to_note": rows[j - 1]["nearest_note"],
            })
        i = max(j, i + 1)
    gestures.sort(key=lambda g: g["start"])
    voiced_cents = np.array([r["cents_deviation"] for r, v in zip(rows, voiced) if v])
    summary = {
        "voiced_frame_ratio": round(float(np.mean(voiced)), 3) if len(voiced) else 0,
        "median_cents_deviation": round(float(np.median(voiced_cents)), 1) if len(voiced_cents) else None,
        "cents_deviation_std": round(float(np.std(voiced_cents)), 1) if len(voiced_cents) else None,
        "gesture_counts": {t: sum(1 for g in gestures if g["type"] == t)
                           for t in sorted({g["type"] for g in gestures})},
        "gestures": gestures[:300],
        "limitations": [
            "Dominant pitch only; in dense polyphony this tracks the strongest voice, not every singer.",
            "Autocorrelation can octave-jump; confidence travels with every frame.",
        ],
    }
    return gestures, summary


def dynamics_micro(mono, sr):
    hop = int(sr * 0.05)
    starts = np.arange(0, max(len(mono) - hop, 1), hop)
    rms = np.array([np.sqrt(np.mean(mono[s:s + hop] ** 2) + 1e-12) for s in starts])
    peak = np.array([np.max(np.abs(mono[s:s + hop])) for s in starts])
    times = starts / sr
    db = _db(rms)
    rows = [{"time": round(float(t), 3), "rms_dbfs": round(float(d), 2),
             "peak_dbfs": round(float(_db(p)), 2),
             "crest_db": round(float(_db(p) - d), 2)}
            for t, d, p in zip(times, db, peak)]
    # Swells/drops: dB change over ~1 second.
    lag = max(1, int(1.0 / 0.05))
    change = np.concatenate([np.zeros(lag), db[lag:] - db[:-lag]])
    events = []
    for kind, mask in [("swell", change > 9), ("drop", change < -9)]:
        idx = np.where(mask)[0]
        last = -10 ** 9
        for i in idx:
            if i - last > lag:
                events.append({"type": kind, "time": round(float(times[i]), 3),
                               "change_db_over_1s": round(float(change[i]), 2)})
                last = i
    # Silence gaps and impacts after them.
    quiet = db < -45
    i = 0
    while i < len(times):
        if not quiet[i]:
            i += 1
            continue
        j = i
        while j < len(times) and quiet[j]:
            j += 1
        if (j - i) * 0.05 >= 0.15 and j < len(times):
            impact_db = float(np.max(db[j:j + 4]) - np.median(db[i:j])) if j > i else 0
            events.append({"type": "silence_then_impact" if impact_db > 15 else "silence_gap",
                           "start": round(float(times[i]), 3),
                           "end": round(float(times[j]), 3),
                           "duration": round(float((j - i) * 0.05), 3),
                           "impact_rise_db": round(impact_db, 2)})
        i = max(j, i + 1)
    # Pumping: RMS modulation energy 0.5-4 Hz relative to total.
    envelope = db - np.mean(db)
    spec = np.abs(np.fft.rfft(envelope * np.hanning(len(envelope)))) ** 2
    freqs = np.fft.rfftfreq(len(envelope), d=0.05)
    band = (freqs >= 0.5) & (freqs <= 4)
    pumping = float(np.sum(spec[band]) / (np.sum(spec) + 1e-12)) if len(spec) else 0
    events.sort(key=lambda e: e.get("time", e.get("start", 0)))
    summary = {
        "dynamic_range_db_p5_p95": round(float(np.percentile(db, 95) - np.percentile(db, 5)), 2),
        "median_crest_db": round(float(np.median(_db(peak) - db)), 2),
        "quiet_below_-45db_ratio": round(float(np.mean(quiet)), 4),
        "pumping_modulation_ratio": round(pumping, 4),
        "events": events[:300],
        "event_counts": {t: sum(1 for e in events if e["type"] == t)
                         for t in sorted({e["type"] for e in events})},
    }
    return rows, summary


def space_and_texture(audio, sr):
    mono = np.mean(audio, axis=1)
    left, right = audio[:, 0], audio[:, 1]
    freqs, times, mag = _frames(mono, sr)
    power = mag ** 2
    total = np.sum(power, axis=1) + 1e-12
    centroid = np.sum(power * freqs, axis=1) / total
    flatness = np.exp(np.mean(np.log(power + 1e-12), axis=1)) / (np.mean(power, axis=1) + 1e-12)
    high = np.sum(power[:, freqs > 8000], axis=1) / total
    low = np.sum(power[:, freqs < 150], axis=1) / total
    # Stereo movement at half-second grain.
    step = int(sr * 0.5)
    balances, widths = [], []
    for s in range(0, max(len(mono) - step, 1), step):
        l, r = left[s:s + step], right[s:s + step]
        balances.append(float((np.sqrt(np.mean(r ** 2)) - np.sqrt(np.mean(l ** 2))) /
                              (np.sqrt(np.mean(r ** 2)) + np.sqrt(np.mean(l ** 2)) + 1e-12)))
        mid, side = (l + r) / 2, (l - r) / 2
        widths.append(float(np.sqrt(np.mean(side ** 2)) / (np.sqrt(np.mean(mid ** 2)) + 1e-12)))
    balances, widths = np.array(balances), np.array(widths)
    # Reverb decay: fit dB slope in falling-energy segments.
    hop = int(sr * 0.05)
    starts = np.arange(0, max(len(mono) - hop, 1), hop)
    db = _db([np.sqrt(np.mean(mono[s:s + hop] ** 2) + 1e-12) for s in starts])
    slopes = []
    win = 10  # 0.5 s
    for i in range(len(db) - win):
        segment = db[i:i + win]
        if segment[0] > -35 and segment[-1] < segment[0] - 8:
            slope = np.polyfit(np.arange(win) * 0.05, segment, 1)[0]
            if slope < -3:
                slopes.append(-slope)
    rt60 = float(60 / np.median(slopes)) if slopes else None
    # Texture events.
    events = []
    hop_sec = float(np.median(np.diff(times))) if len(times) > 1 else 0.023
    lag = max(1, int(2.0 / hop_sec))
    if len(centroid) > lag:
        rise = centroid[lag:] - centroid[:-lag]
        idx = np.where(rise > 1800)[0]
        last = -10 ** 9
        for i in idx:
            if i - last > lag:
                events.append({"type": "riser_candidate",
                               "start": round(float(times[i]), 3),
                               "end": round(float(times[i + lag]), 3),
                               "centroid_rise_hz": round(float(rise[i]), 1)})
                last = i
    # Crackle: sparse high-frequency impulses.
    high_flux = np.concatenate([[0], np.maximum(np.diff(high), 0)])
    peaks, _ = signal.find_peaks(high_flux, prominence=max(0.02, np.std(high_flux) * 3),
                                 distance=max(1, int(0.05 / hop_sec)))
    quiet_frames = _db(np.sqrt(np.mean(mag ** 2, axis=1))) < np.percentile(
        _db(np.sqrt(np.mean(mag ** 2, axis=1))), 30)
    hiss = float(np.median(high[quiet_frames])) if quiet_frames.any() else 0.0
    summary = {
        "stereo_balance_std": round(float(np.std(balances)), 4) if len(balances) else 0,
        "stereo_width_mean": round(float(np.mean(widths)), 4) if len(widths) else 0,
        "stereo_width_std": round(float(np.std(widths)), 4) if len(widths) else 0,
        "pan_movement_per_second": round(
            float(np.mean(np.abs(np.diff(balances))) * 2), 4) if len(balances) > 1 else 0,
        "reverb_rt60_estimate_seconds": round(rt60, 3) if rt60 else None,
        "reverb_decay_segments": len(slopes),
        "room_read": ("dry / close" if rt60 and rt60 < 0.6 else
                      "small room" if rt60 and rt60 < 1.4 else
                      "large / wet space" if rt60 else "unknown"),
        "hiss_high_band_share_in_quiet": round(hiss, 4),
        "crackle_candidate_count": int(len(peaks)),
        "mean_flatness": round(float(np.mean(flatness)), 4),
        "texture_events": events[:200],
        "limitations": [
            "RT60 from mix decay slopes conflates reverb with arrangement fades; treat as room-size proxy.",
            "Crackle/hiss candidates include hats and sibilance.",
        ],
    }
    return summary


def vocal_proxies(vocal_audio, sr, lyric_lines):
    """Breath candidates + roughness from the vocal stem (proxies)."""
    if vocal_audio is None or len(vocal_audio) == 0:
        return {"available": False}
    mono = np.mean(vocal_audio, axis=1) if vocal_audio.ndim > 1 else vocal_audio
    freqs, times, mag = _frames(mono, sr)
    power = mag ** 2
    total = np.sum(power, axis=1) + 1e-12
    breath_band = np.sum(power[:, (freqs >= 1200) & (freqs <= 6500)], axis=1) / total
    flatness = np.exp(np.mean(np.log(power + 1e-12), axis=1)) / (np.mean(power, axis=1) + 1e-12)
    rms_db = _db(np.sqrt(np.mean(mag ** 2, axis=1)))
    hop = float(np.median(np.diff(times))) if len(times) > 1 else 0.023
    # Breath candidate: noisy mid-high energy, moderate level, just before a line.
    candidates = []
    line_starts = [l["start"] for l in (lyric_lines or [])]
    noisy = (breath_band > 0.35) & (flatness > 0.18) & (rms_db > np.percentile(rms_db, 55))
    i = 0
    while i < len(times):
        if not noisy[i]:
            i += 1
            continue
        j = i
        while j < len(times) and noisy[j]:
            j += 1
        duration = (j - i) * hop
        if 0.08 <= duration <= 0.7:
            end = float(times[j - 1])
            before_line = min([abs(end - s) for s in line_starts], default=None)
            candidates.append({
                "start": round(float(times[i]), 3), "end": round(end, 3),
                "duration": round(float(duration), 3),
                "seconds_before_next_line": round(float(before_line), 3) if before_line is not None else None,
                "confidence": 0.55 if before_line is not None and before_line < 0.6 else 0.3,
            })
        i = max(j, i + 1)
    # Roughness: amplitude modulation 20-80 Hz of the vocal envelope.
    hop_s = int(sr * 0.005)
    starts = np.arange(0, max(len(mono) - hop_s, 1), hop_s)
    envelope = np.array([np.sqrt(np.mean(mono[s:s + hop_s] ** 2) + 1e-12) for s in starts])
    envelope = envelope - np.mean(envelope)
    spec = np.abs(np.fft.rfft(envelope * np.hanning(len(envelope)))) ** 2
    efreqs = np.fft.rfftfreq(len(envelope), d=0.005)
    band = (efreqs >= 20) & (efreqs <= 80)
    roughness = float(np.sum(spec[band]) / (np.sum(spec) + 1e-12)) if len(spec) else 0
    return {
        "available": True,
        "breath_candidates": candidates[:200],
        "breath_candidate_count": len(candidates),
        "roughness_am_ratio_20_80hz": round(roughness, 4),
        "limitations": [
            "Breath candidates are noisy bursts near lyric gaps; hats/sibilance can impersonate breaths.",
            "Roughness is an amplitude-modulation proxy, not proof of growl/fry.",
            "Singer identity, ad-lib assignment, and register labels need the identity layer.",
        ],
    }


def analyze_microdetail(audio, sr, tempo_bpm, beat_phase,
                        vocal_audio=None, lyric_lines=None):
    mono = np.mean(audio, axis=1)
    onset_events, timing = onset_microtiming(mono, sr, tempo_bpm, beat_phase)
    contour_rows, times, midi_float, confidence, rms = pitch_contour(mono, sr)
    gestures, pitch_summary = pitch_gestures(contour_rows, times, midi_float, confidence, rms)
    dynamics_rows, dynamics = dynamics_micro(mono, sr)
    space = space_and_texture(audio, sr)
    vocal = vocal_proxies(vocal_audio, sr, lyric_lines)
    summary = {
        "method": "microdetail_v1",
        "description": ("Performance detail human ears read emotion from: groove "
                        "microtiming, pitch expression in cents, fine dynamics, "
                        "space, texture, vocal proxies. Confidence preserved."),
        "microtiming": timing,
        "pitch_expression": pitch_summary,
        "dynamics": dynamics,
        "space_and_texture": space,
        "vocal_performance": vocal,
    }
    return summary, {
        "onset_events": onset_events,
        "pitch_contour": contour_rows,
        "dynamics_rows": dynamics_rows,
    }
