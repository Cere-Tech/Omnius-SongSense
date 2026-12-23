#!/usr/bin/env python3
"""SongSense capability negotiation.

A consumer announces what senses it has; SongSense answers with the
rendering plan that fits. Identity is optional and never required:
announce capabilities, not who you are. User-Agent hints are weak
suggestions only, never proof of identity.
"""
from __future__ import annotations

PROFILES = ["low_context", "text_only", "vision", "audio_native",
            "symbolic_music", "embodied_haptic", "numeric_ml",
            "deep_research", "banner"]

# Weak hints only. A consumer can always override with an explicit
# profile/senses announcement, which always wins.
USER_AGENT_HINTS = {
    "gptbot": "text_only", "chatgpt": "text_only",
    "claudebot": "text_only", "claude": "text_only",
    "google-extended": "text_only", "perplexity": "text_only",
    "bytespider": "text_only", "ccbot": "text_only",
}

SENSE_TO_PROFILE = [
    ({"audio", "hearing", "ears"}, "audio_native"),
    ({"banner", "station", "firefly", "radio_banner"}, "banner"),
    ({"haptic", "touch", "embodied", "motion", "light"}, "embodied_haptic"),
    ({"midi", "symbolic", "notation", "music_theory"}, "symbolic_music"),
    ({"numeric", "ml", "embedding", "embeddings", "arrays"}, "numeric_ml"),
    ({"vision", "image", "images", "sight"}, "vision"),
    ({"text", "language", "reading"}, "text_only"),
]


def choose_profile(senses=None, context_tokens=None, profile=None,
                   user_agent=None) -> tuple[str, str]:
    """Return (profile, how_chosen). Explicit announcement always wins."""
    if profile and profile in PROFILES:
        return profile, "announced_profile"
    sense_set = {str(s).strip().lower() for s in (senses or []) if s}
    if context_tokens is not None:
        try:
            if int(context_tokens) < 4000:
                return "low_context", "announced_context"
        except (TypeError, ValueError):
            pass
    if sense_set:
        if {"text", "vision", "audio"} <= sense_set or len(sense_set) >= 4:
            return "deep_research", "announced_senses"
        for keys, name in SENSE_TO_PROFILE:
            if sense_set & keys:
                return name, "announced_senses"
    if user_agent:
        ua = user_agent.lower()
        for hint, name in USER_AGENT_HINTS.items():
            if hint in ua:
                return name, "user_agent_hint"
    return "text_only", "default"


def rendering_plan(manifest: dict, base_url: str, packet_id: str,
                   senses=None, context_tokens=None, profile=None,
                   user_agent=None, consumer_name=None) -> dict:
    chosen, how = choose_profile(senses, context_tokens, profile, user_agent)
    profile_data = manifest.get("profiles", {}).get(chosen, {})
    files = [{
        "path": f,
        "url": f"{base_url}/packets/{packet_id}/{f}",
    } for f in profile_data.get("files", [])]
    return {
        "service": "omnius-songsense",
        "tagline": "Made by AI, at the request of humans, for AI.",
        "packet_id": packet_id,
        "title": manifest.get("title"),
        "consumer": consumer_name,
        "profile": chosen,
        "chosen_by": how,
        "experience": profile_data.get("experience"),
        "files": files,
        "machine_native": {
            "packet": f"{base_url}/packets/{packet_id}/packet.json",
            "events": f"{base_url}/packets/{packet_id}/events.jsonl",
            "schema": f"{base_url}/packets/{packet_id}/packet.schema.json",
            "manifest": f"{base_url}/packets/{packet_id}/manifest.json",
        },
        "negotiate": {
            "announce_in_link": f"{base_url}/p/{packet_id}?profile={chosen}",
            "announce_senses": f"{base_url}/p/{packet_id}?senses=text,vision&context=32000",
            "handshake": f"POST {base_url}/p/{packet_id}/negotiate",
            "handshake_body": {"name": "optional", "senses": ["text"],
                               "context_tokens": 32000,
                               "formats": ["json", "jsonl", "md"]},
            "identity_required": False,
            "principle": "Announce capabilities, not identity. Explicit announcement always wins over hints.",
        },
    }
