#!/usr/bin/env python3
"""Minimal Standard MIDI File writer (stdlib only) for SongSense packets.

Writes format-1 files: a conductor track (title, tempo, time signature,
section markers) plus one track per named note list.  Note timing is in
seconds in the packet; conversion uses the packet's tempo estimate, so a
half/double tempo error stretches the score grid, not the sound.
"""
from __future__ import annotations

import struct
from pathlib import Path

PPQ = 480  # ticks per quarter note


def _vlq(value: int) -> bytes:
    value = max(0, int(value))
    chunks = [value & 0x7F]
    value >>= 7
    while value:
        chunks.append(0x80 | (value & 0x7F))
        value >>= 7
    return bytes(reversed(chunks))


def _meta(kind: int, data: bytes) -> bytes:
    return b"\xff" + bytes([kind]) + _vlq(len(data)) + data


def _track(events: list[tuple[int, int, bytes]]) -> bytes:
    """events: (tick, order, raw bytes without delta)."""
    out = bytearray()
    last = 0
    for tick, _order, raw in sorted(events, key=lambda e: (e[0], e[1])):
        out += _vlq(tick - last) + raw
        last = tick
    out += _vlq(0) + _meta(0x2F, b"")  # end of track
    return b"MTrk" + struct.pack(">I", len(out)) + bytes(out)


# Key signature: sharps positive, flats negative, for major and natural minor.
_MAJOR_FIFTHS = {"C": 0, "G": 1, "D": 2, "A": 3, "E": 4, "B": 5, "F#": 6,
                 "F": -1, "A#": -2, "D#": -3, "G#": -4, "C#": -5}
_MINOR_FIFTHS = {"A": 0, "E": 1, "B": 2, "F#": 3, "C#": 4, "G#": 5, "D#": 6,
                 "D": -1, "G": -2, "C": -3, "F": -4, "A#": -5}


def key_signature_meta(key_name: str | None) -> bytes | None:
    if not key_name:
        return None
    parts = key_name.rsplit(" ", 1)
    if len(parts) != 2:
        return None
    root, mode = parts
    table = _MAJOR_FIFTHS if mode == "major" else _MINOR_FIFTHS
    if root not in table:
        return None
    return _meta(0x59, struct.pack("bb", table[root], 0 if mode == "major" else 1))


def write_midi(path: Path, title: str, bpm: float | None,
               tracks: list[dict], sections: list[dict] | None = None,
               key_name: str | None = None) -> dict:
    """tracks: [{name, channel, program, notes:[{start,end,midi,velocity}]}]"""
    bpm = float(bpm) if bpm else 120.0
    ticks_per_second = bpm / 60.0 * PPQ

    def tick(seconds: float) -> int:
        return max(0, int(round(float(seconds) * ticks_per_second)))

    conductor: list[tuple[int, int, bytes]] = [
        (0, 0, _meta(0x03, title.encode("utf-8", "replace")[:120])),
        (0, 1, _meta(0x51, struct.pack(">I", int(round(60_000_000 / bpm)))[1:])),
        (0, 2, _meta(0x58, bytes([4, 2, 24, 8]))),  # 4/4
    ]
    key_meta = key_signature_meta(key_name)
    if key_meta:
        conductor.append((0, 3, key_meta))
    for section in sections or []:
        label = f"Section {section.get('index', '')}".strip()
        conductor.append((tick(section.get("start", 0)), 4,
                          _meta(0x06, label.encode("utf-8", "replace"))))

    midi_tracks = [_track(conductor)]
    total_notes = 0
    for spec in tracks:
        channel = int(spec.get("channel", 0)) & 0x0F
        events: list[tuple[int, int, bytes]] = [
            (0, 0, _meta(0x03, str(spec.get("name", "Track")).encode("utf-8", "replace")[:120])),
            (0, 1, bytes([0xC0 | channel, int(spec.get("program", 0)) & 0x7F])),
        ]
        # Resolve same-pitch overlaps: a new attack truncates the prior note.
        notes = sorted(spec.get("notes", []), key=lambda n: (n["start"], n["midi"]))
        open_until: dict[int, int] = {}
        cleaned = []
        for note in notes:
            start, end = tick(note["start"]), tick(note["end"])
            end = max(end, start + 30)  # minimum audible length on the grid
            midi = int(note["midi"])
            if midi in open_until and open_until[midi] > start:
                # Truncate the earlier note in the cleaned list.
                for prev in reversed(cleaned):
                    if prev[2] == midi and prev[1] > start:
                        prev[1] = max(prev[0] + 1, start)
                        break
            open_until[midi] = end
            velocity = int(note.get("velocity", 80))
            velocity = max(1, min(127, velocity))
            cleaned.append([start, end, midi, velocity])
        for start, end, midi, velocity in cleaned:
            events.append((start, 2, bytes([0x90 | channel, midi & 0x7F, velocity])))
            events.append((end, 1, bytes([0x80 | channel, midi & 0x7F, 64])))
            total_notes += 1
        midi_tracks.append(_track(events))

    header = b"MThd" + struct.pack(">IHHH", 6, 1, len(midi_tracks), PPQ)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(header + b"".join(midi_tracks))
    return {"path": str(path), "tracks": len(midi_tracks), "notes": total_notes,
            "bpm": bpm, "ppq": PPQ, "bytes": path.stat().st_size}
