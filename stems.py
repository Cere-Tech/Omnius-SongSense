#!/usr/bin/env python3
"""Stem estimation for Omnius SongSense (transparent DSP v1).

Soft time-frequency masks split the mix into vocals / drums / bass / other.
The masks sum to one at every time-frequency bin, so the four stems sum back
to (very nearly) the original mix; a residual stem proves what was left over.
That is the "no smol detail missed" guarantee at this layer: detail may be
filed under the wrong stem, but it is not deleted.

This is not Demucs-class separation.  Vocals are estimated as centred,
sustained, midrange energy; drums as broadband percussive energy; bass as
sustained low energy; other is the remaining harmonic bed.  A neural engine
can replace the mask estimator later without changing the packet format.
"""
from __future__ import annotations

import subprocess
import wave
from pathlib import Path

import numpy as np
from scipy import signal
from scipy.ndimage import median_filter

STEM_NAMES = ["vocals", "drums", "bass", "other"]


def _sigmoid(x):
    return 1.0 / (1.0 + np.exp(-x))


def estimate_masks(audio: np.ndarray, sr: int = 22050):
    """audio: (samples, 2). Returns freqs, times, masks dict, stfts per channel."""
    nperseg, hop = 2048, 512
    left, right = audio[:, 0], audio[:, 1]
    mid, side = (left + right) / 2, (left - right) / 2
    freqs, times, z_mid = signal.stft(mid, fs=sr, window="hann", nperseg=nperseg,
                                       noverlap=nperseg - hop, boundary="zeros", padded=True)
    _, _, z_side = signal.stft(side, fs=sr, window="hann", nperseg=nperseg,
                               noverlap=nperseg - hop, boundary="zeros", padded=True)
    mag = np.abs(z_mid).T  # frames x bins
    side_mag = np.abs(z_side).T
    harmonic = np.minimum(mag, median_filter(mag, size=(9, 1), mode="nearest"))
    percussive = np.minimum(mag, median_filter(mag, size=(1, 9), mode="nearest"))
    center_ratio = mag / (mag + side_mag + 1e-12)  # 1 = dead centre

    f = freqs[None, :]
    low_weight = _sigmoid((320 - f) / 70.0)                      # bass below ~320 Hz
    vocal_band = _sigmoid((f - 220) / 60.0) * _sigmoid((4200 - f) / 700.0)
    drum_band = _sigmoid((f - 55) / 25.0)

    harm_power = harmonic ** 2
    raw = {
        "drums": (percussive ** 2) * drum_band,
        "bass": harm_power * low_weight,
        "vocals": harm_power * vocal_band * (center_ratio ** 1.5) * 1.6,
    }
    raw["other"] = harm_power * np.clip(
        1.0 - low_weight - vocal_band * (center_ratio ** 1.5), 0.02, 1.0)
    total = sum(raw.values()) + 1e-18
    masks = {name: (raw[name] / total).T for name in STEM_NAMES}  # bins x frames

    stfts = []
    for channel in (left, right):
        _, _, z = signal.stft(channel, fs=sr, window="hann", nperseg=nperseg,
                              noverlap=nperseg - hop, boundary="zeros", padded=True)
        stfts.append(z)
    return freqs, times, masks, stfts, (nperseg, hop)


def _istft(z, sr, nperseg, hop, length):
    _, x = signal.istft(z, fs=sr, window="hann", nperseg=nperseg,
                        noverlap=nperseg - hop, boundary=True)
    if len(x) < length:
        x = np.pad(x, (0, length - len(x)))
    return x[:length]


def write_wav(path: Path, audio: np.ndarray, sr: int = 22050):
    path.parent.mkdir(parents=True, exist_ok=True)
    clipped = np.clip(audio, -1.0, 1.0)
    pcm = (clipped * 32767).astype("<i2")
    with wave.open(str(path), "wb") as fh:
        fh.setnchannels(2)
        fh.setsampwidth(2)
        fh.setframerate(sr)
        fh.writeframes(pcm.tobytes())


def _dbfs(x):
    return float(20 * np.log10(max(float(x), 1e-12)))


def separate_stems(audio: np.ndarray, out_dir: Path, sr: int = 22050) -> dict:
    """Write stems/*.wav under out_dir; return summary dict."""
    freqs, times, masks, stfts, (nperseg, hop) = estimate_masks(audio, sr)
    length = len(audio)
    stem_audio = {}
    for name in STEM_NAMES:
        channels = [_istft(z * masks[name], sr, nperseg, hop, length) for z in stfts]
        stem_audio[name] = np.column_stack(channels)
    reconstructed = sum(stem_audio.values())
    residual = audio - reconstructed
    stem_audio["residual"] = residual

    # Common gain staging: mask ISTFT can overshoot 0 dBFS on transients.
    # One shared gain keeps stems summing to the mix (at that gain) unclipped.
    max_peak = max(float(np.max(np.abs(d))) for d in stem_audio.values())
    gain = min(1.0, 0.99 / max_peak) if max_peak > 0 else 1.0
    if gain < 1.0:
        stem_audio = {k: v * gain for k, v in stem_audio.items()}
    mix_rms = float(np.sqrt(np.mean(audio ** 2)) + 1e-12)
    summary = {"method": "soft_mask_dsp_v1",
               "description": ("Centred-sustained-midrange vocals, percussive drums, "
                               "sustained-low bass, remaining harmonic other. Masks sum "
                               "to one; stems reconstruct the mix."),
               "sample_rate": sr, "stem_gain_db": round(_dbfs(gain), 2), "stems": {}}
    for name, data in stem_audio.items():
        wav_path = out_dir / "stems" / f"{name}.wav"
        write_wav(wav_path, data, sr)
        path = wav_path
        # Lossless FLAC keeps every smol detail at a fraction of WAV size.
        flac_path = wav_path.with_suffix(".flac")
        try:
            subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", str(wav_path),
                            "-c:a", "flac", str(flac_path)],
                           check=True, timeout=300)
            wav_path.unlink()
            path = flac_path
        except Exception:
            pass
        rms = float(np.sqrt(np.mean(data ** 2)))
        summary["stems"][name] = {
            "file": f"stems/{path.name}",
            "rms_dbfs": round(_dbfs(rms), 2),
            "peak_dbfs": round(_dbfs(np.max(np.abs(data))), 2),
            "energy_share_of_mix": round(float(rms ** 2 / mix_rms ** 2), 4),
            "bytes": path.stat().st_size,
        }
    summary["reconstruction_residual_rms_dbfs"] = summary["stems"]["residual"]["rms_dbfs"]
    summary["limitations"] = [
        "DSP mask estimate, not neural separation: centred instruments can leak into vocals, reverberant vocals can leak into other.",
        "Drums include other broadband transients; bass includes low harmonic bed.",
        "Detail is preserved in total (masks sum to one, residual stem included) even when filed under the wrong stem.",
    ]
    return summary
