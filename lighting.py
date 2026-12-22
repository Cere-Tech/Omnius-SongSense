#!/usr/bin/env python3
"""Omnius lighting cues from a SongSense packet.

Reactive strips hear loudness. A SongSense packet knows structure,
vibe, singers, and micro-detail — so the light show can be choreographed
ahead of playback instead of chasing a microphone.

Exports:
  lighting/cues.json     canonical cue list (time, color, intensity, why)
  lighting/cues.csv      same, spreadsheet/sequencer friendly
  lighting/wled.json     WLED state payloads per section cue
Safety: flash rate capped, intensity capped, driving mode = slow fades.
"""
from __future__ import annotations

import colorsys
import csv
import json
from pathlib import Path

# Singer colors: stable per character so a voice keeps its color.
SINGER_HUES = [0.0, 0.08, 0.16, 0.78, 0.55, 0.38, 0.66, 0.25]


def _rgb(hue, saturation, value):
    r, g, b = colorsys.hsv_to_rgb(hue % 1.0, saturation, value)
    return [round(r * 255), round(g * 255), round(b * 255)]


def build_cues(packet_dir: Path, mode: str = "show") -> dict:
    packet = json.loads((packet_dir / "packet.json").read_text())
    layers = packet["layers"]
    sections = layers.get("sections") or []
    affect = layers.get("affect") or {}
    singers = (layers.get("singers") or {}).get("singers") or []
    events = [json.loads(line) for line in
              (packet_dir / "events.jsonl").read_text().splitlines() if line]
    driving = mode == "driving"
    max_intensity = 0.45 if driving else 1.0
    min_gap = 1.0 if driving else 0.25  # flash-rate cap (photosensitivity)

    cues = []
    # Section scenes: hue from affect valence, intensity from loudness.
    valence = affect.get("mean_valence_proxy", 0.5)
    for section in sections:
        hue = 0.72 - 0.62 * valence  # blue-violet (low) -> amber (high)
        loud = max(0.15, min(1.0, (section["rms_dbfs"] + 24) / 18))
        cues.append({
            "t": section["start"], "end": section["end"],
            "type": "scene", "rgb": _rgb(hue, 0.85, 1.0),
            "intensity": round(min(max_intensity, loud), 3),
            "fade_ms": 1200 if driving else 350,
            "why": f"section {section['index']} {section.get('texture','')}",
        })
    # Singer entrances: the voice's color washes in.
    singer_index = {s["singer_id"]: i for i, s in enumerate(singers)}
    last_singer = None
    for event in events:
        if event["type"] != "lyric_line" or not event.get("singer_id"):
            continue
        if event["singer_id"] == last_singer:
            continue
        last_singer = event["singer_id"]
        hue = SINGER_HUES[singer_index.get(event["singer_id"], 0) % len(SINGER_HUES)]
        cues.append({
            "t": event["t"], "end": event["end"], "type": "singer",
            "rgb": _rgb(hue, 0.9, 1.0),
            "intensity": round(0.7 * max_intensity, 3),
            "fade_ms": 900 if driving else 250,
            "singer": event.get("singer_name") or next((x.get("name") for x in singers if x["singer_id"] == event["singer_id"]), event["singer_id"]),
            "character_id": event.get("character_id"),
            "why": "singer entrance",
        })
    # Dynamics impacts: brief accents, rate-capped.
    last_accent = -10.0
    for event in events:
        if event["type"] != "dynamics_event":
            continue
        if event["t"] - last_accent < min_gap:
            continue
        last_accent = event["t"]
        cues.append({
            "t": event["t"], "end": round(event["t"] + 0.18, 3),
            "type": "accent", "rgb": [255, 240, 220],
            "intensity": round(max_intensity, 3),
            "fade_ms": 600 if driving else 60,
            "why": event.get("event", "dynamics"),
        })
    cues.sort(key=lambda c: (c["t"], c["type"]))
    return {
        "format": "omnius-lighting-cues", "version": "0.1",
        "title": packet["title"], "mode": mode,
        "safety": {"max_intensity": max_intensity,
                   "min_accent_gap_seconds": min_gap,
                   "driving_mode": "slow fades, capped brightness, no strobe"
                   if driving else "show mode; still flash-rate capped"},
        "cue_count": len(cues), "cues": cues,
    }


def write_lighting(packet_dir: Path, mode: str = "show") -> dict:
    result = build_cues(packet_dir, mode=mode)
    out = packet_dir / "lighting"
    out.mkdir(exist_ok=True)
    (out / "cues.json").write_text(json.dumps(result, indent=2))
    with (out / "cues.csv").open("w", newline="") as fh:
        writer = csv.writer(fh)
        writer.writerow(["t", "end", "type", "r", "g", "b", "intensity",
                         "fade_ms", "singer", "why"])
        for cue in result["cues"]:
            writer.writerow([cue["t"], cue["end"], cue["type"], *cue["rgb"],
                             cue["intensity"], cue["fade_ms"],
                             cue.get("singer", ""), cue["why"]])
    wled = [{"t": cue["t"], "state": {
        "on": True, "bri": round(255 * cue["intensity"]),
        "transition": max(1, round(cue["fade_ms"] / 100)),
        "seg": [{"id": 0, "col": [cue["rgb"]]}]}}
        for cue in result["cues"] if cue["type"] in ("scene", "singer")]
    (out / "wled.json").write_text(json.dumps(
        {"note": "POST each state to http://<wled-device>/json/state at time t",
         "payloads": wled}, indent=2))
    return result


if __name__ == "__main__":
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("packet")
    ap.add_argument("--mode", choices=["show", "driving"], default="show")
    args = ap.parse_args()
    result = write_lighting(Path(args.packet), mode=args.mode)
    print(json.dumps({k: result[k] for k in
                      ("title", "mode", "cue_count", "safety")}, indent=2))
