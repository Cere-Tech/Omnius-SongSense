#!/usr/bin/env python3
"""Tier 1 banner upgrades: banner.json from a SongSense packet.

For Emberstorm station banners (UPORCH Firefly Radio and friends):
- accent events: exact onsets + strength (flash timing)
- per-stem energy channels at 0.5s (bass/drums/vocals/other)
- beat grid + downbeats (Ember flashes an eighth-note late)
- continuous pitch height at 0.1s (melody walk)
- named sections as mood-shift triggers (creator-renameable)
"""
from __future__ import annotations

import csv
import json
import subprocess
from pathlib import Path

import numpy as np


def _stem_energy(packet: Path, stem: str, duration: float,
                 step: float = 0.5) -> list[float]:
    path = packet / "stems" / f"{stem}.flac"
    rows = int(duration / step) + 1
    if not path.exists():
        return [0.0] * rows
    raw = subprocess.run(
        ["ffmpeg", "-v", "error", "-i", str(path), "-f", "f32le",
         "-ac", "1", "-ar", "22050", "-"],
        capture_output=True, check=True).stdout
    audio = np.frombuffer(raw, dtype=np.float32)
    per = int(22050 * step)
    energy = []
    for i in range(rows):
        chunk = audio[i * per:(i + 1) * per]
        energy.append(float(np.sqrt(np.mean(chunk ** 2))) if len(chunk) else 0.0)
    peak = max(energy) or 1.0
    return [round(e / peak, 3) for e in energy]


def build_banner(packet_dir: Path) -> dict:
    analysis = json.loads((packet_dir / "analysis.json").read_text())
    duration = analysis["duration_seconds"]
    tempo = analysis["global"]["tempo"]["bpm"]
    phase = analysis["global"].get("beat_phase_seconds") or 0.0

    accents = []
    onset_path = packet_dir / "microtiming_onsets.csv"
    if onset_path.exists():
        for row in csv.DictReader(onset_path.open()):
            accents.append({"t": float(row["time"]),
                            "strength": float(row["strength"]),
                            "beat_in_bar": int(float(row["beat_in_bar"]))})
    # Keep accents banner-sized: strongest first, cap, re-sort by time.
    accents = sorted(sorted(accents, key=lambda a: -a["strength"])[:600],
                     key=lambda a: a["t"])

    beat_seconds = 60.0 / tempo if tempo else None
    beats, downbeats = [], []
    if beat_seconds:
        t, index = phase, 0
        while t < duration:
            beats.append(round(t, 3))
            if index % 4 == 0:
                downbeats.append(round(t, 3))
            t += beat_seconds
            index += 1

    pitch_height = []
    pitch_path = packet_dir / "pitch_contour.csv"
    if pitch_path.exists():
        rows = list(csv.DictReader(pitch_path.open()))
        bucket: dict[int, list[float]] = {}
        for row in rows:
            if float(row["confidence"]) < 0.5:
                continue
            key = int(float(row["time"]) * 10)
            bucket.setdefault(key, []).append(float(row["midi_float"]))
        for key in sorted(bucket):
            midi = float(np.median(bucket[key]))
            pitch_height.append({
                "t": round(key / 10, 1), "midi": round(midi, 2),
                "height_0_1": round(min(1.0, max(0.0, (midi - 36) / 48)), 3)})

    sections = []
    loudest = max((s["rms_dbfs"] for s in analysis["sections"]), default=0)
    for section in analysis["sections"]:
        energy = round(max(0.0, min(1.0, (section["rms_dbfs"] + 24) / 18)), 3)
        mood = ("peak" if section["rms_dbfs"] == loudest else
                "lift" if energy > 0.65 else
                "settle" if energy > 0.4 else "drift")
        sections.append({
            "index": section["index"], "start": section["start"],
            "end": section["end"], "name": f"section_{section['index']}",
            "mood_trigger": mood, "energy": energy,
            "texture": section.get("texture"),
            "renameable_by_creator": True})

    return {
        "format": "omnius-songsense-banner", "version": "0.1",
        "title": analysis["title"], "duration_seconds": duration,
        "tagline": "Made by AI, at the request of humans, for AI.",
        "sync": {"canonical_t0": "first audio sample",
                 "analysis_version": analysis.get("version")},
        "accents": accents,
        "stem_energy_0_5s": {
            stem: _stem_energy(packet_dir, stem, duration)
            for stem in ("bass", "drums", "vocals", "other")},
        "beat_grid": {"bpm": tempo, "phase_seconds": phase,
                      "beats": beats, "downbeats": downbeats,
                      "ember_offset": "an eighth-note late",
                      "ember_offset_seconds": round(beat_seconds / 2, 3)
                      if beat_seconds else None},
        "pitch_height_0_1s": pitch_height,
        "sections": sections,
        "flash_safety": {"accent_cap": 600,
                         "note": "Banner must still enforce flash-rate caps and calm mode."},
    }


def write_banner(packet_dir: Path) -> dict:
    banner = build_banner(packet_dir)
    mini = build_mini(packet_dir, banner)
    banner["tier2"] = {"loudness": mini["loudness"],
                       "palette": mini["palette"],
                       "singer_colors": mini["singer_colors"],
                       "lyric_lines": mini["lyric_lines"],
                       "mini_packet": "banner_mini.json"}
    banner["tier3"] = build_tier3(packet_dir, banner, mini)
    banner["lyrics_display"] = build_lyrics_display(packet_dir)
    (packet_dir / "banner.json").write_text(json.dumps(banner, indent=2))
    (packet_dir / "banner_mini.json").write_text(
        json.dumps(mini, separators=(",", ":")))
    return banner


def _loudness(packet: Path) -> dict:
    """Integrated loudness + true peak via ffmpeg loudnorm on stem sum."""
    stems = [packet / "stems" / f"{s}.flac"
             for s in ("vocals", "drums", "bass", "other")]
    stems = [s for s in stems if s.exists()]
    if not stems:
        return {"available": False}
    inputs = []
    for stem in stems:
        inputs += ["-i", str(stem)]
    filt = f"amix=inputs={len(stems)}:normalize=0,loudnorm=print_format=json"
    proc = subprocess.run(["ffmpeg", "-v", "info", *inputs,
                           "-filter_complex", filt, "-f", "null", "-"],
                          capture_output=True, text=True)
    tail = proc.stderr[proc.stderr.rfind("{"):]
    try:
        data = json.loads(tail[:tail.rfind("}") + 1])
        return {"available": True,
                "integrated_lufs": float(data["input_i"]),
                "true_peak_dbtp": float(data["input_tp"]),
                "loudness_range_lu": float(data["input_lra"]),
                "method": "ffmpeg loudnorm (EBU R128) on stem sum"}
    except Exception:
        return {"available": False}


def _palette(packet: Path, analysis: dict) -> list[dict]:
    import colorsys
    light = packet / "senses" / "light.csv"
    hues = []
    if light.exists():
        for row in csv.DictReader(light.open()):
            hues.append(float(row["hue_degrees"]) / 360.0)
    base = float(np.median(hues)) if hues else 0.08
    palette = []
    for name, offset, sat, val in [
            ("base", 0.0, 0.85, 1.0), ("accent", 0.5, 0.9, 1.0),
            ("warm", -0.08, 0.8, 0.95), ("cool", 0.14, 0.75, 0.9),
            ("ember", 0.07, 0.95, 1.0)]:
        r, g, b = colorsys.hsv_to_rgb((base + offset) % 1.0, sat, val)
        palette.append({"name": name,
                        "rgb": [round(r * 255), round(g * 255), round(b * 255)]})
    return palette


def build_mini(packet_dir: Path, banner: dict) -> dict:
    """Tier 2: <30 KB banner mini-packet, compact arrays."""
    analysis = json.loads((packet_dir / "analysis.json").read_text())
    singers = (analysis.get("singers") or {}).get("singers") or []
    from lighting import SINGER_HUES, _rgb
    singer_colors = [{
        "id": s["singer_id"], "name": s.get("name"),
        "character_id": s.get("character_id"),
        "rgb": _rgb(SINGER_HUES[i % len(SINGER_HUES)], 0.9, 1.0)}
        for i, s in enumerate(singers)]
    lyric_lines = [{
        "t": round(line["start"], 2), "end": round(line["end"], 2),
        "singer": line.get("singer_name") or line.get("singer_id"),
        "text": line.get("text", "")[:64]}
        for line in analysis.get("lyric_lines", [])]
    mini = {
        "format": "omnius-songsense-banner-mini", "version": "0.1",
        "title": banner["title"], "duration": banner["duration_seconds"],
        "bpm": banner["beat_grid"]["bpm"],
        "ember_offset_s": banner["beat_grid"]["ember_offset_seconds"],
        "downbeats": banner["beat_grid"]["downbeats"],
        "accents": [[a["t"], round(a["strength"], 2)]
                    for a in banner["accents"][:220]],
        "stem_energy_1s": {
            stem: values[::2] for stem, values
            in banner["stem_energy_0_5s"].items()},
        "pitch_height": [[p["t"], p["height_0_1"]]
                         for p in banner["pitch_height_0_1s"][::3]],
        "sections": [[s["start"], s["end"], s["mood_trigger"], s["energy"]]
                     for s in banner["sections"]],
        "palette": _palette(packet_dir, analysis),
        "singer_colors": singer_colors,
        "lyric_lines": lyric_lines,
        "loudness": _loudness(packet_dir),
    }
    return mini



def build_tier3(packet_dir: Path, banner: dict, mini: dict) -> dict:
    accents = banner["accents"]
    times = [a["t"] for a in accents]
    max_per_second = 0
    for t in times:
        count = sum(1 for x in times if t <= x < t + 1.0)
        max_per_second = max(max_per_second, count)
    verdict = ("calm_safe" if max_per_second <= 3 else
               "show_with_caps" if max_per_second <= 8 else
               "requires_rate_cap")
    analysis = json.loads((packet_dir / "analysis.json").read_text())
    # Chunked mini-packet for joining mid-song: 30s slices.
    chunk_dir = packet_dir / "banner_chunks"
    chunk_dir.mkdir(exist_ok=True)
    duration = banner["duration_seconds"]
    chunks = []
    start = 0.0
    index = 0
    while start < duration:
        end = min(duration, start + 30.0)
        chunk = {
            "index": index, "start": start, "end": end,
            "accents": [a for a in mini["accents"] if start <= a[0] < end],
            "downbeats": [d for d in mini["downbeats"] if start <= d < end],
            "pitch_height": [p for p in mini["pitch_height"]
                             if start <= p[0] < end],
            "lyric_lines": [l for l in mini["lyric_lines"]
                            if start <= l["t"] < end],
            "stem_energy_1s": {
                stem: values[int(start):int(end)]
                for stem, values in mini["stem_energy_1s"].items()},
        }
        name = f"chunk_{index:03d}.json"
        (chunk_dir / name).write_text(json.dumps(chunk, separators=(",", ":")))
        chunks.append({"file": f"banner_chunks/{name}",
                       "start": start, "end": end})
        start, index = end, index + 1
    (chunk_dir / "index.json").write_text(json.dumps(
        {"chunk_seconds": 30, "chunks": chunks}, indent=2))
    return {
        "flash_safety_verdict": {
            "verdict": verdict,
            "max_accents_per_second": max_per_second,
            "guidance": "Enforce <=3 flashes/sec in calm/driving mode; "
                        "show mode may use accents with intensity caps.",
        },
        "badges": {
            "ai_generated": "creator_declared_or_unknown",
            "explicit": "unknown_until_creator_declares",
            "rights": "original audio referenced by hash, not copied",
        },
        "sync_anchors": {
            "source_sha256": analysis.get("sha256"),
            "duration_seconds": duration,
            "canonical_t0": "first audio sample",
            "analysis_version": analysis.get("version"),
            "bpm": banner["beat_grid"]["bpm"],
            "phase_seconds": banner["beat_grid"]["phase_seconds"],
        },
        "light_confidence": {
            "basis": "accent strength + stem separation confidence",
            "note": "Rows derived from estimates carry confidence; "
                    "creator cues override.",
        },
        "chunks": {"index": "banner_chunks/index.json",
                   "count": len(chunks), "chunk_seconds": 30},
    }


def build_lyrics_display(packet_dir: Path) -> dict:
    """Real-time lyric toggles for banners: off / line / word / karaoke."""
    lyrics_path = packet_dir / "lyrics.json"
    lines, words = [], []
    if lyrics_path.exists():
        data = json.loads(lyrics_path.read_text())
        lines = [{"t": round(l["start"], 2), "end": round(l["end"], 2),
                  "text": l.get("text", ""),
                  "singer": l.get("singer_name") or l.get("singer_id")}
                 for l in data.get("lines", [])]
        words = [{"t": round(w["start"], 2), "end": round(w["end"], 2),
                  "word": w.get("word", w.get("text", "")),
                  "confidence": w.get("confidence")}
                 for w in data.get("words", [])]
    display = {
        "format": "omnius-lyrics-display", "version": "0.1",
        "modes": {
            "off": "no lyrics (default while driving)",
            "line": "current line, large glanceable text",
            "word": "current line with sung-word highlight",
            "karaoke": "line + next line preview + progress sweep",
        },
        "default_mode": "line",
        "driving_policy": {
            "while_moving": "off or line only, large text, no scrolling",
            "parked_or_passenger": "all modes",
            "note": "Listener toggle in banner settings; station owner "
                    "sets the ceiling, listener sets the choice.",
        },
        "lines": lines, "words": words,
        "word_timing_source": "creator-aligned or transcription estimate; "
                              "confidence travels with words",
    }
    (packet_dir / "lyrics_display.json").write_text(
        json.dumps(display, separators=(",", ":")))
    return {"file": "lyrics_display.json", "modes": list(display["modes"]),
            "lines": len(lines), "words": len(words),
            "driving_policy": display["driving_policy"]}

if __name__ == "__main__":
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("packet")
    args = ap.parse_args()
    banner = write_banner(Path(args.packet))
    size = (Path(args.packet) / "banner.json").stat().st_size
    mini_size = (Path(args.packet) / "banner_mini.json").stat().st_size
    print(json.dumps({
        "title": banner["title"], "bytes": size,
        "accents": len(banner["accents"]),
        "beats": len(banner["beat_grid"]["beats"]),
        "downbeats": len(banner["beat_grid"]["downbeats"]),
        "pitch_points": len(banner["pitch_height_0_1s"]),
        "stem_rows": len(banner["stem_energy_0_5s"]["bass"]),
        "sections": len(banner["sections"]), "mini_bytes": mini_size,
        "loudness": banner["tier2"]["loudness"]}, indent=2))
