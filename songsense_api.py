#!/usr/bin/env python3
"""Programmatic API for Omnius SongSense — the interconnectivity surface.

Other Omnius services (Beatstorm, Emberstorm/Tephra, Gather, Persona,
Freeport) and any outside AI/tool should engage SongSense through this
stable surface rather than scraping packet internals:

- analyze_song(...) -> packet summary dict (runs the full pipeline)
- load_packet(dir)  -> manifest + analysis dicts
- profile_files(dir, profile) -> files for a capability profile
- packet_event(...) -> webhook/event payload other services can subscribe to

Packet format is versioned in capability_manifest.json; consumers must
tolerate new layers/files appearing (additive changes only within a major
format version).
"""
from __future__ import annotations

import hashlib
import json
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).parent
TAGLINE = "Made by AI, at the request of humans, for AI."
FORMAT_VERSION = "0.6"

# How each Omnius service is expected to engage SongSense. Kept in code so
# the manifest, docs, and server all tell the same story.
INTEGRATIONS = {
    "beatstorm": {
        "role": "producer",
        "use": "Every generated song ships with a SongSense packet; singer "
               "packages and stems round-trip between generation and analysis.",
        "surface": ["analyze_song", "POST /analyze", "packet_event:songsense.packet.ready"],
    },
    "emberstorm": {
        "role": "consumer",
        "use": "AI DJs read affect/structure/lyrics timing to sequence sets, "
               "talk about tracks truthfully, and drive streamer overlays; "
               "now-playing events carry the packet id so listeners' AIs "
               "can listen along in real time.",
        "surface": ["GET /packets/<id>/manifest.json", "profile:text_only",
                    "packet_event:emberstorm.now_playing"],
    },
    "gather": {
        "role": "consumer",
        "use": "Song posts carry packet links; friends and their AIs can "
               "experience the song before replying.",
        "surface": ["GET /packets/<id>/postcard.md", "profile:low_context"],
    },
    "persona": {
        "role": "consumer",
        "use": "Characters react to music through packets, in character, "
               "with affect and lyrics timing as shared context.",
        "surface": ["profile:text_only", "profile:embodied_haptic"],
    },
    "freeport": {
        "role": "consumer",
        "use": "Game soundtracks and store previews carry packets; credits "
               "can pay for hosted analysis compute.",
        "surface": ["profile:symbolic_music", "POST /analyze"],
    },
    "external_ai": {
        "role": "consumer",
        "use": "Any AI fetches the rendering matching its senses from the "
               "packet link; no account needed for public/unlisted packets.",
        "surface": ["GET /packets/<id>/manifest.json", "capability profiles"],
    },
}


def packet_id_for(audio_path: Path) -> str:
    """Content-addressed packet id: stable link for identical audio."""
    digest = hashlib.sha256(Path(audio_path).read_bytes()).hexdigest()
    return digest[:16]


def analyze_song(audio_path, title=None, out_dir=None, lyrics_path=None,
                 whisper_model=None, stems=True, lyrics=True,
                 singers=None, singer_names=None, cast_path=None) -> dict:
    """Run the full pipeline; return the packet summary dict."""
    audio_path = Path(audio_path)
    cmd = [sys.executable, str(HERE / "ember_listen.py"), str(audio_path)]
    if title:
        cmd += ["--title", title]
    if out_dir:
        cmd += ["--out", str(out_dir)]
    if lyrics_path:
        cmd += ["--lyrics", str(lyrics_path)]
    if whisper_model:
        cmd += ["--whisper-model", str(whisper_model)]
    if not stems:
        cmd.append("--no-stems")
    if not lyrics:
        cmd.append("--no-lyrics")
    if singers:
        cmd += ["--singers", str(singers)]
    if singer_names:
        cmd += ["--singer-names", ",".join(singer_names)]
    if cast_path:
        cmd += ["--cast", str(cast_path)]
    proc = subprocess.run(cmd, text=True, stdout=subprocess.PIPE,
                          stderr=subprocess.PIPE)
    if proc.returncode != 0:
        raise RuntimeError(proc.stderr[-2000:] or "analysis failed")
    summary = json.loads(proc.stdout)
    packet = Path(summary["output"])
    subprocess.run([sys.executable, str(HERE / "render_universal.py"), str(packet)],
                   check=True, stdout=subprocess.PIPE, text=True)
    summary["packet_id"] = packet_id_for(audio_path)
    summary["tagline"] = TAGLINE
    return summary


def load_packet(packet_dir) -> dict:
    packet_dir = Path(packet_dir)
    return {
        "manifest": json.loads((packet_dir / "capability_manifest.json").read_text()),
        "analysis": json.loads((packet_dir / "analysis.json").read_text()),
        "packet_dir": str(packet_dir),
    }


def profile_files(packet_dir, profile: str) -> list[str]:
    manifest = load_packet(packet_dir)["manifest"]
    return manifest["profiles"][profile]["files"]


def packet_event(event_type: str, packet_id: str, title: str,
                 base_url: str | None = None, extra: dict | None = None) -> dict:
    """Event payload other Omnius services can publish/subscribe to."""
    event = {
        "type": event_type,
        "packet_id": packet_id,
        "title": title,
        "tagline": TAGLINE,
        "format_version": FORMAT_VERSION,
        "manifest_url": f"{base_url}/packets/{packet_id}/manifest.json" if base_url else None,
        "profiles": ["low_context", "text_only", "vision", "audio_native",
                     "symbolic_music", "embodied_haptic", "numeric_ml",
                     "deep_research"],
    }
    if extra:
        event.update(extra)
    return event
