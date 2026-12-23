#!/usr/bin/env python3
"""Render universal, multi-sense views from an Ember Listen analysis packet.

The canonical packet is not tied to one model or one sense. Renderers translate
the same time-aligned musical measurements for text, vision, symbolic,
numeric/ML, haptic, light, and motion consumers.
"""
from __future__ import annotations

import argparse
import csv
import json
import math
from pathlib import Path

import numpy as np

from midi_writer import write_midi

NOTES = ["C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B"]


def fmt_time(s: float) -> str:
    m = int(s // 60)
    return f"{m}:{s - 60*m:05.2f}"


def norm(x: np.ndarray, lo=None, hi=None) -> np.ndarray:
    lo = np.percentile(x, 5) if lo is None else lo
    hi = np.percentile(x, 95) if hi is None else hi
    return np.clip((x - lo) / max(hi - lo, 1e-9), 0, 1)


def write_csv(path: Path, header, rows):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(header)
        w.writerows(rows)


def abc_note(midi: int) -> str:
    names = ["C", "^C", "D", "^D", "E", "F", "^F", "G", "^G", "A", "^A", "B"]
    name = names[midi % 12]
    octave = midi // 12 - 1
    if octave < 4:
        return name + "," * (4 - octave)
    if octave == 4:
        return name
    return name.lower() + "'" * max(0, octave - 5)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("packet", type=Path)
    args = ap.parse_args()
    packet = args.packet
    analysis = json.loads((packet / "analysis.json").read_text(encoding="utf-8"))
    with (packet / "timeline.csv").open(newline="", encoding="utf-8") as fh:
        rows = list(csv.DictReader(fh))
    timeline = {k: np.array([float(r[k]) for r in rows]) for k in rows[0]}
    title = analysis["title"]
    duration = analysis["duration_seconds"]
    g = analysis["global"]
    tempo = g["tempo"].get("bpm") or 120
    beat = 60 / tempo

    t = timeline["start"]
    rms_db = timeline["rms_dbfs"]
    energy = norm(rms_db, -35, -6)
    centroid = timeline["centroid_hz"]
    brightness = norm(np.log(np.maximum(centroid, 1)), math.log(300), math.log(5000))
    onset = np.clip(timeline["onset_strength"], 0, 1.5) / 1.5
    bass = timeline["band_sub"] + timeline["band_bass"]
    presence = timeline["band_presence"] + timeline["band_air"]
    width = np.clip(timeline["stereo_width"], 0, 1)
    balance = timeline["balance"]
    flatness = np.clip(timeline["flatness"], 0, 1)
    chroma = np.column_stack([timeline[f"chroma_{n}"] for n in NOTES])
    dominant_pc = np.argmax(chroma, axis=1)
    chroma_concentration = np.max(chroma, axis=1) / (np.mean(chroma, axis=1) + 1e-9)
    saturation = norm(chroma_concentration, 1.0, 2.2)

    senses = packet / "senses"
    symbolic = packet / "symbolic"
    data = packet / "data"

    # Haptic: what a body/robot could feel as pulse, pressure, roughness.
    pulse = np.clip(0.65 * onset + 0.35 * norm(bass), 0, 1)
    vibration_hz = 30 + 150 * norm(bass)  # felt-bass proxy, not literal pitch
    write_csv(senses / "haptic.csv",
              ["time", "pulse_intensity_0_1", "sustain_pressure_0_1", "vibration_hz_proxy", "roughness_0_1", "left_right_balance"],
              [[round(float(t[i]), 3), round(float(pulse[i]), 4), round(float(energy[i]), 4),
                round(float(vibration_hz[i]), 1), round(float(flatness[i]), 4), round(float(balance[i]), 4)]
               for i in range(len(t))])

    # Light: pitch class -> hue by circle of fifths; energy -> brightness.
    fifth_order = {pc: (pc * 7) % 12 for pc in range(12)}
    hue = np.array([fifth_order[int(pc)] * 30 for pc in dominant_pc], dtype=float)
    write_csv(senses / "light.csv",
              ["time", "hue_degrees", "saturation_0_1", "brightness_0_1", "warmth_0_1", "flash_0_1", "dominant_pitch_class"],
              [[round(float(t[i]), 3), round(float(hue[i]), 1), round(float(saturation[i]), 4),
                round(float(energy[i]), 4), round(float(1 - brightness[i]), 4), round(float(onset[i]), 4),
                NOTES[int(dominant_pc[i])]] for i in range(len(t))])

    # Motion: beat bounce, sway, expansion, lift.
    phase = ((t - g.get("beat_phase_seconds", 0)) / beat) % 1.0
    beat_pulse = np.exp(-phase * 5)
    write_csv(senses / "motion.csv",
              ["time", "beat_pulse_0_1", "bounce_0_1", "sway_left_right", "expansion_0_1", "lift_brightness_0_1", "stillness_0_1"],
              [[round(float(t[i]), 3), round(float(beat_pulse[i]), 4),
                round(float(np.clip(0.6*beat_pulse[i] + 0.4*pulse[i], 0, 1)), 4),
                round(float(balance[i]), 4), round(float(width[i]), 4),
                round(float(brightness[i]), 4), round(float(1-energy[i]), 4)] for i in range(len(t))])

    # Numeric/ML bundle.
    data.mkdir(parents=True, exist_ok=True)
    np.savez_compressed(data / "features.npz",
                        time=t, energy=energy, brightness=brightness, onset=onset,
                        bass=bass, presence=presence, stereo_width=width, balance=balance,
                        flatness=flatness, chroma=chroma, dominant_pitch_class=dominant_pc)

    # ASCII score: readable by text-only systems and printable/tactile workflows.
    def bar(v, width_chars=18):
        filled = int(round(float(np.clip(v, 0, 1)) * width_chars))
        return "█" * filled + "·" * (width_chars - filled)
    lines = [f"ASCII SCORE — {title}", f"Duration {fmt_time(duration)} · tempo ≈ {tempo:.1f} BPM · key candidates: " +
             ", ".join(k["key"] for k in g["key_candidates"][:3]), ""]
    for s in analysis["sections"]:
        idx = np.where((t >= s["start"]) & (t < s["end"]))[0]
        if len(idx) == 0:
            continue
        chords = ", ".join(c for c, _ in s["common_chords"][:3]) or "—"
        pcs = ", ".join(x["note"] for x in s["top_pitch_classes"][:3])
        lines += [
            f"{s['index']:>2} {fmt_time(s['start'])}–{fmt_time(s['end'])}  {s['texture']}",
            f"   energy     {bar(np.mean(energy[idx]))}",
            f"   bass       {bar(np.mean(norm(bass)[idx]))}",
            f"   brightness {bar(np.mean(brightness[idx]))}",
            f"   width      {bar(np.mean(width[idx]))}",
            f"   pitch {pcs} · chords {chords}",
        ]
    (senses / "ascii_score.txt").write_text("\n".join(lines) + "\n", encoding="utf-8")

    # Chord chart.
    chord_lines = [f"CHORD CHART (estimated) — {title}", f"Tempo ≈ {tempo:.1f} BPM", ""]
    for p in analysis["chord_progression_estimate"]:
        chord_lines.append(f"{fmt_time(p['start'])}–{fmt_time(p['end'])}  {p['chord']}  ({p['bars']} bar(s), score {p['score']})")
    symbolic.mkdir(parents=True, exist_ok=True)
    (symbolic / "chord_chart.txt").write_text("\n".join(chord_lines) + "\n", encoding="utf-8")

    # ABC notation from dominant pitch events. Approximate by design.
    abc = ["X:1", f"T:{title} (dominant-pitch estimate)", "M:4/4", "L:1/8", f"Q:1/4={int(round(tempo))}",
           f"K:{g['key_candidates'][0]['key'].replace(' major','').replace(' minor','m') if g['key_candidates'] else 'C'}"]
    for label, events in [("Lead", analysis["dominant_lead_note_events"]), ("Bass", analysis["dominant_bass_note_events"])]:
        abc.append(f"%% {label} dominant pitch estimate; confidence in note_events.csv")
        tokens = []
        for e in events[:240]:
            units = max(1, min(16, int(round(e["duration"] / (beat / 2)))))
            tokens.append(f"{abc_note(e['midi'])}{units if units != 1 else ''}")
        for i in range(0, len(tokens), 16):
            abc.append(" ".join(tokens[i:i+16]) + " |")
    (symbolic / "dominant_pitch.abc").write_text("\n".join(abc) + "\n", encoding="utf-8")

    # Piano-roll SVG.
    events = [("lead", e) for e in analysis["dominant_lead_note_events"]] + \
             [("bass", e) for e in analysis["dominant_bass_note_events"]]
    width_px, height_px = 1600, 520
    lo, hi = 28, 88
    rects = []
    for track, e in events:
        x = e["start"] / duration * width_px
        w = max(2, e["duration"] / duration * width_px)
        y = height_px - (e["midi"] - lo) / (hi - lo) * height_px
        color = "#d97706" if track == "lead" else "#0f766e"
        opacity = 0.25 + 0.75 * e["confidence"]
        rects.append(f'<rect x="{x:.1f}" y="{y:.1f}" width="{w:.1f}" height="5" fill="{color}" opacity="{opacity:.2f}"/>')
    section_lines = "".join(
        f'<line x1="{s["start"]/duration*width_px:.1f}" y1="0" x2="{s["start"]/duration*width_px:.1f}" y2="{height_px}" stroke="#fff" opacity="0.25"/>'
        for s in analysis["sections"])
    svg = f'''<svg xmlns="http://www.w3.org/2000/svg" width="{width_px}" height="{height_px}" viewBox="0 0 {width_px} {height_px}">
<rect width="100%" height="100%" fill="#111827"/>{section_lines}{''.join(rects)}
<text x="16" y="28" fill="#f9fafb" font-family="sans-serif" font-size="22">{title} — dominant pitch piano roll</text>
<text x="16" y="52" fill="#fbbf24" font-family="sans-serif" font-size="15">amber = lead range · teal = bass range · opacity = confidence</text></svg>'''
    (symbolic / "piano_roll.svg").write_text(svg, encoding="utf-8")

    # MIDI renderings: polyphonic (all + register tracks) and dominant pitch.
    poly_events = analysis.get("polyphonic_note_events", [])
    key_name = g["key_candidates"][0]["key"] if g.get("key_candidates") else None
    if poly_events:
        register_tracks = []
        for i, register in enumerate(["bass", "harmony", "lead"]):
            register_tracks.append({
                "name": f"Polyphonic {register} (pitch-range estimate)",
                "channel": i + 1, "program": 0,
                "notes": [e for e in poly_events if e.get("register") == register],
            })
        write_midi(symbolic / "polyphonic_notes.mid", f"{title} — SongSense polyphonic estimate",
                   tempo, [{"name": "Polyphonic notes (all)", "channel": 0,
                            "program": 0, "notes": poly_events}] + register_tracks,
                   sections=analysis["sections"], key_name=key_name)
        # Polyphonic piano-roll SVG, coloured by register.
        colors = {"bass": "#0f766e", "harmony": "#7c3aed", "lead": "#d97706"}
        rects = []
        for e in poly_events:
            x = e["start"] / duration * width_px
            w = max(2, e["duration"] / duration * width_px)
            y = height_px - (e["midi"] - lo) / (hi - lo) * height_px
            opacity = 0.25 + 0.75 * e.get("confidence", 0.5)
            rects.append(f'<rect x="{x:.1f}" y="{y:.1f}" width="{w:.1f}" height="5" '
                         f'fill="{colors.get(e.get("register"), "#f9fafb")}" opacity="{opacity:.2f}"/>')
        svg = f"""<svg xmlns="http://www.w3.org/2000/svg" width="{width_px}" height="{height_px}" viewBox="0 0 {width_px} {height_px}">
<rect width="100%" height="100%" fill="#111827"/>{section_lines}{''.join(rects)}
<text x="16" y="28" fill="#f9fafb" font-family="sans-serif" font-size="22">{title} — polyphonic note estimate</text>
<text x="16" y="52" fill="#fbbf24" font-family="sans-serif" font-size="15">teal = bass · violet = harmony · amber = lead · opacity = confidence</text></svg>"""
        (symbolic / "polyphonic_piano_roll.svg").write_text(svg, encoding="utf-8")
    dominant_tracks = [
        {"name": "Dominant lead pitch (estimate)", "channel": 0, "program": 0,
         "notes": [{**e, "velocity": int(40 + 70 * e.get("confidence", 0.5))}
                   for e in analysis["dominant_lead_note_events"]]},
        {"name": "Dominant bass pitch (estimate)", "channel": 1, "program": 0,
         "notes": [{**e, "velocity": int(40 + 70 * e.get("confidence", 0.5))}
                   for e in analysis["dominant_bass_note_events"]]},
    ]
    write_midi(symbolic / "dominant_pitch.mid", f"{title} — SongSense dominant pitch estimate",
               tempo, dominant_tracks, sections=analysis["sections"], key_name=key_name)

    # Postcard summary for low-context consumers.
    sections = analysis["sections"]
    loudest = max(sections, key=lambda s: s["rms_dbfs"])
    brightest = max(sections, key=lambda s: s["centroid_hz"])
    postcard = f"""# Song postcard — {title}

*Made by AI, at the request of humans, for AI.*

{fmt_time(duration)} · ≈{tempo:.1f} BPM · key candidates {', '.join(k['key'] for k in g['key_candidates'][:3])}.
Frequency balance is {max(g['band_energy_fractions'], key=g['band_energy_fractions'].get)}-led;
average texture is {sections[len(sections)//2]['texture'] if sections else 'unknown'}.
The structure breaks into {len(sections)} detected sections. The loudest is section {loudest['index']}
({fmt_time(loudest['start'])}–{fmt_time(loudest['end'])}); the brightest is section {brightest['index']}
({fmt_time(brightest['start'])}–{fmt_time(brightest['end'])}). Harmony is estimated mainly around
{', '.join(dict.fromkeys(p['chord'] for p in analysis['chord_progression_estimate'][:12]))}.
{f"An estimated {analysis['polyphony']['note_count']} polyphonic notes sound a mean of {analysis['polyphony']['mean_simultaneous_notes']} at once; hear them as `symbolic/polyphonic_notes.mid`." if analysis.get('polyphony') else ""}
{f"Vibe read (interpretive): {analysis['affect']['overall_interpretation']}, peak catharsis potential at {fmt_time(analysis['affect']['peak_catharsis_at'])}." if analysis.get('affect') else ""}
{f"Timed lyrics: {analysis['lyrics']['word_count']} words; stems in `stems/`." if analysis.get('lyrics') and analysis['lyrics'].get('word_count') else ""}
{f"Singers: {analysis['singers']['singer_count']} estimated, " + ", ".join(s['name'] + ' (' + str(s['line_count']) + ' lines)' for s in analysis['singers']['singers']) + "." if analysis.get('singers') and analysis['singers'].get('available') else ""}
{f"Groove: {analysis['microdetail']['microtiming'].get('feel_read')}, swing {analysis['microdetail']['microtiming'].get('swing_odd_minus_even_ms')} ms; pitch gestures {analysis['microdetail']['pitch_expression'].get('gesture_counts', {})}." if analysis.get('microdetail') else ""}
Read `report.md` for the full narrative, `overview.png` for the visual score, or
`capability_manifest.json` to choose a rendering for your senses.
"""
    (packet / "postcard.md").write_text(postcard, encoding="utf-8")

    # Machine-native layer: canonical packet.json + time-aligned events.jsonl.
    # Report.md is a human/AI-readable rendering; these are the files other
    # software should parse. JSON/JSONL first (universal), binary optional.
    events = []
    for section in analysis.get("sections", []):
        events.append({"t": section["start"], "end": section["end"],
                       "type": "section", "index": section["index"],
                       "rms_dbfs": section["rms_dbfs"],
                       "texture": section.get("texture")})
    for chord in analysis.get("chord_progression_estimate", []):
        events.append({"t": chord.get("start"), "end": chord.get("end"),
                       "type": "chord", "chord": chord.get("chord"),
                       "confidence": chord.get("confidence")})
    for note in analysis.get("polyphonic_note_events", []):
        events.append({"t": note["start"], "end": note["end"],
                       "type": "note", "midi": note["midi"],
                       "note": note.get("note"), "register": note.get("register"),
                       "velocity": note.get("velocity"),
                       "confidence": note.get("confidence")})
    for line in analysis.get("lyric_lines", []):
        events.append({"t": line["start"], "end": line["end"],
                       "type": "lyric_line", "text": line.get("text"),
                       "singer_id": line.get("singer_id"),
                       "character_id": line.get("character_id"),
                       "singer_name": line.get("singer_name"),
                       "confidence": line.get("singer_confidence")})
    micro = analysis.get("microdetail") or {}
    for gesture in (micro.get("pitch_expression") or {}).get("gestures", []):
        events.append({"t": gesture["start"], "end": gesture["end"],
                       "type": "pitch_gesture",
                       "gesture": gesture.get("type"), **{
                           k: v for k, v in gesture.items()
                           if k not in ("start", "end", "type")}})
    for event in (micro.get("dynamics") or {}).get("events", []):
        events.append({"t": event.get("time", event.get("start")),
                       "end": event.get("end"),
                       "type": "dynamics_event", **{
                           k: v for k, v in event.items()
                           if k not in ("time", "start", "end", "type")},
                       "event": event.get("type")})
    events = [e for e in events if e.get("t") is not None]
    events.sort(key=lambda e: (e["t"], e["type"]))
    with (packet / "events.jsonl").open("w", encoding="utf-8") as fh:
        for event in events:
            fh.write(json.dumps(event, separators=(",", ":")) + "\n")
    event_counts = {}
    for event in events:
        event_counts[event["type"]] = event_counts.get(event["type"], 0) + 1
    canonical = {
        "format": "omnius-songsense-packet",
        "version": analysis.get("version"),
        "tagline": "Made by AI, at the request of humans, for AI.",
        "title": title,
        "duration_seconds": duration,
        "source_sha256": analysis.get("sha256"),
        "global": analysis.get("global"),
        "layers": {
            "sections": analysis.get("sections"),
            "chords": analysis.get("chord_progression_estimate"),
            "polyphony": analysis.get("polyphony"),
            "stems": analysis.get("stems"),
            "lyrics": analysis.get("lyrics"),
            "affect": {k: v for k, v in (analysis.get("affect") or {}).items()
                       if k != "timeline"},
            "microdetail": {
                k: (v if k not in ("pitch_expression", "dynamics") else
                    {kk: vv for kk, vv in v.items()
                     if kk not in ("gestures", "events")})
                for k, v in micro.items()},
            "singers": analysis.get("singers"),
        },
        "event_stream": {"file": "events.jsonl", "format": "JSON Lines",
                         "counts": event_counts,
                         "ordering": "by t (seconds), then type"},
        "files": {
            "manifest": "capability_manifest.json",
            "report": "report.md",
            "postcard": "postcard.md",
            "analysis_full": "analysis.json",
            "events": "events.jsonl",
            "schema": "packet.schema.json",
        },
        "limitations": analysis.get("limitations"),
        "confidence_policy": "Measured, estimated, and interpreted values stay labelled; confidence travels with events.",
    }
    (packet / "packet.json").write_text(
        json.dumps(canonical, indent=2), encoding="utf-8")
    schema = {
        "$schema": "https://json-schema.org/draft/2020-12/schema",
        "title": "Omnius SongSense packet",
        "type": "object",
        "required": ["format", "version", "title", "duration_seconds",
                     "source_sha256", "layers", "event_stream"],
        "properties": {
            "format": {"const": "omnius-songsense-packet"},
            "version": {"type": "string"},
            "title": {"type": "string"},
            "duration_seconds": {"type": "number"},
            "source_sha256": {"type": ["string", "null"]},
            "layers": {"type": "object"},
            "event_stream": {"type": "object"},
        },
        "description": "events.jsonl: one JSON object per line, {t, end, type, ...} sorted by t seconds. Types: section, chord, note, lyric_line, pitch_gesture, dynamics_event.",
    }
    (packet / "packet.schema.json").write_text(
        json.dumps(schema, indent=2), encoding="utf-8")

    # Capability manifest: the routing layer.
    profiles = {
        "low_context": {
            "consumer": "Any AI with a small context window",
            "files": ["postcard.md"],
            "experience": "Identity, tempo, key, structure highlights, harmony center.",
        },
        "text_only": {
            "consumer": "Language model without audio or vision",
            "files": ["postcard.md", "report.md", "lyrics.txt", "senses/ascii_score.txt", "symbolic/chord_chart.txt"],
            "experience": "Narrative structure, timed lyrics, vibe/affect read, texture, harmony journey, section energy and pitch.",
        },
        "vision": {
            "consumer": "Vision or multimodal model",
            "files": ["overview.png", "symbolic/piano_roll.svg", "symbolic/polyphonic_piano_roll.svg", "report.md"],
            "experience": "Waveform, spectrogram, chromagram, dynamics/brightness, dominant and polyphonic piano rolls.",
        },
        "audio_native": {
            "consumer": "Model that can ingest audio",
            "files": ["report.md", "analysis.json", "stems/vocals.flac", "stems/drums.flac", "stems/bass.flac", "stems/other.flac"],
            "experience": "Use the original audio (referenced, not copied by default) plus estimated stems, guided by this packet. Isolated layers let an audio-native model attend one strand at a time.",
        },
        "symbolic_music": {
            "consumer": "Music-theory, notation, MIDI, or composition system",
            "files": ["symbolic/polyphonic_notes.mid", "symbolic/dominant_pitch.mid", "symbolic/dominant_pitch.abc", "symbolic/chord_chart.txt", "polyphonic_notes.csv", "note_events.csv", "analysis.json"],
            "experience": "Playable polyphonic MIDI with register tracks and section markers, dominant-pitch MIDI/ABC, chords, key candidates, tempo, confidence.",
        },
        "embodied_haptic": {
            "consumer": "Robot, wearable, game controller, tactile display, or embodied agent",
            "files": ["senses/haptic.csv", "senses/motion.csv", "senses/light.csv"],
            "experience": "Pulse, pressure, roughness, bounce, sway, expansion, color, warmth, and flash over time.",
        },
        "numeric_ml": {
            "consumer": "ML model, embedding pipeline, or data-analysis agent",
            "files": ["packet.json", "events.jsonl", "packet.schema.json", "analysis.json", "timeline.csv", "affect_timeline.csv", "microtiming_onsets.csv", "pitch_contour.csv", "dynamics_micro.csv", "data/features.npz", "polyphonic_notes.csv", "lyrics_words.csv", "note_events.csv"],
            "experience": "Time-aligned numerical features for retrieval, comparison, clustering, and downstream rendering.",
        },
        "banner": {
            "consumer": "Emberstorm station banner / Firefly Radio",
            "files": ["banner.json", "senses/light.csv"],
            "experience": "Accent events, per-stem energy, beat grid + downbeats, pitch height, named sections — the firefly score.",
        },
        "deep_research": {
            "consumer": "Agent with large context and tool use",
            "files": ["postcard.md", "report.md", "overview.png", "analysis.json", "timeline.csv",
                      "note_events.csv", "senses/ascii_score.txt", "senses/haptic.csv",
                      "senses/light.csv", "senses/motion.csv", "symbolic/chord_chart.txt",
                      "symbolic/dominant_pitch.abc", "symbolic/piano_roll.svg",
                      "symbolic/polyphonic_notes.mid", "symbolic/dominant_pitch.mid",
                      "symbolic/polyphonic_piano_roll.svg", "polyphonic_notes.csv",
                      "lyrics.json", "lyrics.lrc", "affect_timeline.csv", "microtiming_onsets.csv", "pitch_contour.csv", "dynamics_micro.csv", "data/features.npz"],
            "experience": "All currently available renderings, cross-checked against one another.",
        },
    }
    inventory = []
    for p in sorted(packet.rglob("*")):
        if p.is_file() and p.name != "capability_manifest.json":
            inventory.append({"path": str(p.relative_to(packet)), "bytes": p.stat().st_size})
    manifest = {
        "format": "omnius-songsense-packet",
        "version": "0.6",
        "title": title,
        "duration_seconds": duration,
        "source_sha256": analysis.get("sha256"),
        "tagline": "Made by AI, at the request of humans, for AI.",
        "principle": "One canonical, time-aligned musical model; many sense-specific renderings. No consumer must pretend to have human ears.",
        "canonical_layers": ["signal", "rhythm", "harmony", "dominant_pitch",
                             "polyphonic_notes", "stems", "lyrics_timing", "affect", "microdetail", "singer_identity",
                             "structure", "dynamics", "timbre", "stereo_space",
                             "repetition"],
        "future_layers": ["instrument_identity",
                          "neural_stem_separation", "neural_polyphonic_transcription",
                          "musicxml", "embeddings"],
        "profiles": profiles,
        "inventory": inventory,
        "confidence_policy": "Estimates carry scores/confidence where available; renderings must preserve uncertainty instead of laundering it into certainty.",
                "rights_policy": "Original audio is referenced by hash and not copied into the packet by default.",
        "integrations": {
            "principle": "Interconnectivity is the Omnius way: other services engage through the packet manifest, songsense_api.py, the HTTP prototype, and packet events — not packet internals.",
            "beatstorm": "producer: generated songs ship with packets; singer/stem round-trip",
            "emberstorm": "consumer: DJ sequencing/talk, overlays, now-playing packet ids so listeners' AIs listen along",
            "gather": "consumer: song posts carry packet links",
            "persona": "consumer: characters react via text/embodied profiles",
            "freeport": "consumer: soundtrack/preview packets; credits for hosted analysis",
            "external_ai": "consumer: fetch the capability profile matching your senses",
            "see": "INTEGRATIONS.md",
        },
    }
    (packet / "capability_manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")

    readme = f"""# SongSense packet — {title}

*Made by AI, at the request of humans, for AI.*

Start with `capability_manifest.json`. Choose the profile that matches the
consumer's senses and context budget; do not force every AI through the same
rendering.

- Small context: `postcard.md`
- Text only: `report.md` + `lyrics.txt` + `senses/ascii_score.txt`
- Vision: `overview.png` + `symbolic/piano_roll.svg`
- Symbolic/music system: `symbolic/polyphonic_notes.mid` + `polyphonic_notes.csv` + `symbolic/`
- Stems: `stems/*.flac` (vocals/drums/bass/other/residual, estimated)
- Lyrics: `lyrics.txt` / `lyrics.lrc` / `lyrics.json` (word timings)
- Vibe: `affect_timeline.csv` (arousal/valence/tension/catharsis proxies)
- Embodied/haptic/light/motion: `senses/*.csv`
- Machine-native: `packet.json` (canonical) + `events.jsonl` (time-aligned stream) + `packet.schema.json`\n- Numeric/ML: `analysis.json`, `timeline.csv`, `data/features.npz`
- Audio-native: original audio (by reference) + `stems/*.flac`, guided by `report.md`

All views describe the same time-aligned song. Estimates preserve confidence
and limitations; a rendering is a translation, not a claim of identical human
perception.
"""
    (packet / "README.md").write_text(readme, encoding="utf-8")
    print(json.dumps({"packet": str(packet), "profiles": list(profiles), "files": len(inventory) + 2}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
