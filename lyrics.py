#!/usr/bin/env python3
"""Lyrics timing for Omnius SongSense.

Two routes, both preserving uncertainty:

1. Transcription (optional): faster-whisper with word timestamps, run on the
   vocal stem when available.  No VAD gate by default -- sung lines over a
   beat are exactly what voice-activity detectors throw away.
2. Supplied lyrics: if the creator provides the true words, they are aligned
   to transcribed word timings by sequence matching; unmatched words are
   interpolated and flagged.  Creator words beat machine mishears.

Outputs word and line timings with confidence/source per word, plus LRC/SRT
renderings written by the packet renderer.
"""
from __future__ import annotations

import difflib
import os
import re
import subprocess
from pathlib import Path

import numpy as np


def normalize(word: str) -> str:
    return "".join(c for c in word.casefold() if c.isalnum() or c == "'")


def transcribe_words(audio_path: Path, model_dir: str | Path | None = None,
                     language: str | None = None) -> tuple[list[dict], dict]:
    """Return (words, info). Raises ImportError/RuntimeError if unavailable."""
    from faster_whisper import WhisperModel  # optional dependency

    model = str(model_dir or os.environ.get("SONGSENSE_WHISPER_MODEL")
                or Path.home() / "workspace" / "models" / "whisper-small")
    if not Path(model).exists() and "/" in model:
        raise RuntimeError(f"Whisper model not found: {model}")
    whisper = WhisperModel(model, device="cpu", compute_type="int8")
    # Decode ourselves (16 kHz mono float32) so transcription does not depend
    # on the bundled PyAV version's file-opening API.
    proc = subprocess.run(
        ["ffmpeg", "-v", "error", "-i", str(audio_path), "-vn", "-ac", "1",
         "-ar", "16000", "-f", "f32le", "-"],
        stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    if proc.returncode != 0:
        raise RuntimeError(proc.stderr.decode("utf-8", "replace")[-1000:])
    audio = np.frombuffer(proc.stdout, dtype=np.float32)
    segments, info = whisper.transcribe(
        audio, language=language, word_timestamps=True,
        vad_filter=False, beam_size=5, condition_on_previous_text=False,
    )
    words = []
    for segment in segments:
        for w in segment.words or []:
            text = w.word.strip()
            if not text:
                continue
            words.append({
                "start": round(float(w.start), 3),
                "end": round(float(w.end), 3),
                "text": text,
                "confidence": round(float(w.probability), 3) if w.probability is not None else None,
                "source": "transcription",
            })
    words.sort(key=lambda w: w["start"])
    return words, {"engine": "faster-whisper", "model": model,
                   "language": getattr(info, "language", language),
                   "language_probability": round(float(getattr(info, "language_probability", 0) or 0), 3)}


def parse_supplied_lyrics(text: str) -> list[list[str]]:
    """Lines of words; bracketed section tags and metadata are skipped."""
    lines = []
    for raw in text.splitlines():
        line = raw.strip()
        if not line or (line.startswith("[") and line.endswith("]")):
            continue
        if re.match(r"^(artist|source|title|transcription notes)\b", line, re.I):
            continue
        words = line.split()
        if words:
            lines.append(words)
    return lines


def align_supplied(lines: list[list[str]], heard: list[dict],
                   duration: float) -> list[dict]:
    """Align creator-supplied words to transcribed timings."""
    supplied = [w for line in lines for w in line]
    if not supplied:
        return heard
    if not heard:
        # No timings at all: spread evenly, loudly flagged as rough.
        step = duration / max(len(supplied), 1)
        return [{"start": round(i * step, 3), "end": round((i + 1) * step, 3),
                 "text": w, "confidence": 0.1, "source": "supplied_even_spread"}
                for i, w in enumerate(supplied)]
    matcher = difflib.SequenceMatcher(
        a=[normalize(w) for w in supplied],
        b=[normalize(w["text"]) for w in heard], autojunk=False)
    aligned: list[dict | None] = [None] * len(supplied)
    for tag, i1, i2, j1, j2 in matcher.get_opcodes():
        if tag == "equal":
            for k in range(i2 - i1):
                h = heard[j1 + k]
                aligned[i1 + k] = {"start": h["start"], "end": h["end"],
                                   "text": supplied[i1 + k],
                                   "confidence": h.get("confidence"),
                                   "source": "supplied_aligned"}
        elif tag in ("replace", "insert", "delete") and i2 > i1 and j2 > j1:
            # Same span, different hearing: creator words win, timings shared.
            span_start, span_end = heard[j1]["start"], heard[j2 - 1]["end"]
            step = (span_end - span_start) / (i2 - i1)
            for k in range(i2 - i1):
                aligned[i1 + k] = {"start": round(span_start + k * step, 3),
                                   "end": round(span_start + (k + 1) * step, 3),
                                   "text": supplied[i1 + k], "confidence": 0.45,
                                   "source": "supplied_span_aligned"}
    # Interpolate any remaining gaps between anchored neighbours.
    known = [i for i, w in enumerate(aligned) if w]
    for i, w in enumerate(aligned):
        if w:
            continue
        before = max([k for k in known if k < i], default=None)
        after = min([k for k in known if k > i], default=None)
        if before is not None and after is not None:
            a, b = aligned[before]["end"], aligned[after]["start"]
            frac = (i - before) / (after - before)
            start = a + frac * (b - a)
            end = a + (frac + 1 / (after - before)) * (b - a)
        elif before is not None:
            start = aligned[before]["end"] + 0.3 * (i - before - 1)
            end = start + 0.3
        elif after is not None:
            end = max(0.0, aligned[after]["start"] - 0.3 * (after - i - 1))
            start = max(0.0, end - 0.3)
        else:
            start, end = 0.0, 0.3
        aligned[i] = {"start": round(float(start), 3), "end": round(float(end), 3),
                      "text": supplied[i], "confidence": 0.3,
                      "source": "supplied_interpolated"}
    return [w for w in aligned if w]


def group_lines(words: list[dict], supplied_lines: list[list[str]] | None = None,
                max_gap: float = 1.0, max_line_seconds: float = 8.0) -> list[dict]:
    if supplied_lines and sum(len(l) for l in supplied_lines) == len(words):
        lines, idx = [], 0
        for line_words in supplied_lines:
            chunk = words[idx:idx + len(line_words)]
            idx += len(line_words)
            if chunk:
                lines.append({"start": chunk[0]["start"], "end": chunk[-1]["end"],
                              "text": " ".join(w["text"] for w in chunk),
                              "word_count": len(chunk)})
        return lines
    lines = []
    for w in words:
        if (not lines or w["start"] - lines[-1]["end"] > max_gap
                or w["end"] - lines[-1]["start"] > max_line_seconds):
            lines.append({"start": w["start"], "end": w["end"], "text": w["text"],
                          "word_count": 1})
        else:
            lines[-1]["end"] = w["end"]
            lines[-1]["text"] += " " + w["text"]
            lines[-1]["word_count"] += 1
    return lines


def summarize(words: list[dict], lines: list[dict], info: dict) -> dict:
    confidences = [w["confidence"] for w in words if w.get("confidence") is not None]
    from collections import Counter
    return {
        **info,
        "word_count": len(words),
        "line_count": len(lines),
        "first_word_at": words[0]["start"] if words else None,
        "last_word_at": words[-1]["end"] if words else None,
        "mean_word_confidence": round(sum(confidences) / len(confidences), 3) if confidences else None,
        "word_sources": dict(Counter(w.get("source", "?") for w in words)),
        "limitations": [
            "Sung/rapped lyrics over a beat cause mishears; low-confidence words are flagged, not hidden.",
            "Word timings are estimates; repeated chants may merge or drop counts.",
            "Singer identity per line is not yet assigned.",
        ],
    }
