#!/usr/bin/env python3
"""Synthetic validation: known chords+melody in, polyphonic notes + MIDI out."""
import struct
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))
import numpy as np

from midi_writer import write_midi
from polyphony import analyze_polyphony

SR = 22050
EXPECTED = [(0.7, [36, 48, 52, 55, 76]), (2.2, [36, 48, 52, 55, 79]),
            (3.7, [33, 45, 48, 52, 81]), (5.2, [33, 45, 48, 52, 76])]


def synthetic():
    t = np.arange(SR * 6) / SR
    audio = np.zeros_like(t)

    def note(midi, start, end, amp=0.18):
        f = 440 * 2 ** ((midi - 69) / 12)
        idx = (t >= start) & (t < end)
        env = np.minimum(1, (t[idx] - start) / 0.02) * np.minimum(1, (end - t[idx]) / 0.05)
        audio[idx] += amp * env * sum(
            d * np.sin(2 * np.pi * f * h * t[idx])
            for h, d in enumerate([1, 0.6, 0.4, 0.25, 0.15], 1))

    for m in [36, 48, 52, 55]:
        note(m, 0, 3)
    note(76, 0, 1.5, 0.15); note(79, 1.5, 3, 0.15)
    for m in [33, 45, 48, 52]:
        note(m, 3, 6)
    note(81, 3, 4.5, 0.15); note(76, 4.5, 6, 0.15)
    return audio


class PolyphonyTest(unittest.TestCase):
    def test_recovers_most_simultaneous_pitches(self):
        events, summary = analyze_polyphony(synthetic(), SR)
        matches = 0
        for sec, expected in EXPECTED:
            got = {e["midi"] for e in events if e["start"] <= sec < e["end"]}
            matches += sum(1 for m in expected if m in got)
        # Honest bar for a transparent estimator: at least 15 of 20 sampled
        # simultaneous pitches, with real polyphony (mean > 3 at once).
        self.assertGreaterEqual(matches, 15, f"only {matches}/20 sampled pitches")
        self.assertGreater(summary["mean_simultaneous_notes"], 3)
        self.assertTrue(all(1 <= e["velocity"] <= 127 for e in events))
        self.assertTrue(all(0 < e["confidence"] <= 1 for e in events))

    def test_midi_is_valid_and_balanced(self):
        events, _ = analyze_polyphony(synthetic(), SR)
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "test.mid"
            info = write_midi(path, "Synthetic", 120.0,
                              [{"name": "All", "channel": 0, "program": 0, "notes": events}],
                              sections=[{"index": 1, "start": 0}, {"index": 2, "start": 3}],
                              key_name="C major")
            data = path.read_bytes()
        self.assertEqual(data[:4], b"MThd")
        fmt, ntracks, ppq = struct.unpack(">HHH", data[8:14])
        self.assertEqual((fmt, ppq), (1, 480))
        self.assertEqual(ntracks, info["tracks"])
        self.assertEqual(data.count(b"MTrk"), ntracks)
        note_ons = sum(1 for i in range(len(data) - 2)
                       if data[i] == 0x90 and data[i + 2] > 0)
        note_offs = sum(1 for i in range(len(data) - 1) if data[i] == 0x80)
        self.assertEqual(note_ons, len(events))
        self.assertEqual(note_offs, len(events))


if __name__ == "__main__":
    unittest.main()


class StemsLyricsAffectTest(unittest.TestCase):
    def test_stems_reconstruct_mix(self):
        import tempfile
        from stems import separate_stems
        t = np.arange(SR * 4) / SR
        vocal = 0.4 * np.sin(2 * np.pi * 440 * t) * (t > 0.5) * (t < 3.5)
        bass = 0.4 * np.sin(2 * np.pi * 55 * t)
        audio = np.column_stack([vocal + bass, vocal + bass])
        with tempfile.TemporaryDirectory() as tmp:
            summary = separate_stems(audio, Path(tmp), SR)
        # Residual near silence = detail preserved, stems sum to the mix.
        self.assertLess(summary["reconstruction_residual_rms_dbfs"], -60)
        self.assertIn("vocals", summary["stems"])

    def test_supplied_lyrics_alignment_creator_words_win(self):
        from lyrics import align_supplied, group_lines
        heard = [{"start": 0.5, "end": 0.8, "text": "booty", "confidence": 0.9,
                  "source": "transcription"},
                 {"start": 0.9, "end": 1.2, "text": "hoodie", "confidence": 0.4,
                  "source": "transcription"}]
        words = align_supplied([["booty", "booty", "shake"]], heard, 4.0)
        self.assertEqual([w["text"] for w in words], ["booty", "booty", "shake"])
        self.assertEqual(group_lines(words, [["booty", "booty", "shake"]])[0]["word_count"], 3)

    def test_affect_quadrants(self):
        from affect import quadrant
        self.assertIn("angry", quadrant(0.9, 0.2))
        self.assertIn("euphoric", quadrant(0.9, 0.8))
        self.assertIn("melancholy", quadrant(0.2, 0.2))
        self.assertIn("calm", quadrant(0.2, 0.8))


class MicrodetailTest(unittest.TestCase):
    def test_swing_microtiming(self):
        from microdetail import analyze_microdetail
        dur, beat = 8, 0.5
        subdiv = beat / 4
        audio = np.zeros((SR * dur, 2))
        for i in range(int(dur / subdiv)):
            start = i * subdiv + (0.04 if i % 2 else 0)
            idx = int(start * SR)
            click = 0.7 * np.exp(-np.arange(600) / 80) * np.sin(
                2 * np.pi * 180 * np.arange(600) / SR)
            audio[idx:idx + 600] += click[:, None]
        summary, _ = analyze_microdetail(audio, SR, 120, 0)
        self.assertGreater(summary["microtiming"]["swing_odd_minus_even_ms"], 20)

    def test_vibrato_and_bend(self):
        from microdetail import analyze_microdetail
        t = np.arange(SR * 4) / SR
        cents = np.where(t < 2, 35 * np.sin(2 * np.pi * 5.5 * t),
                         np.where(t < 2.5, (t - 2) / 0.5 * 300, 300))
        f = 440 * 2 ** (cents / 1200)
        tone = 0.4 * np.sin(2 * np.pi * np.cumsum(f) / SR)
        summary, _ = analyze_microdetail(np.column_stack([tone, tone]), SR, 120, 0)
        counts = summary["pitch_expression"]["gesture_counts"]
        self.assertGreaterEqual(counts.get("vibrato", 0), 1)
        self.assertGreaterEqual(counts.get("bend_up", 0), 1)


class SingersTest(unittest.TestCase):
    def test_two_voices_cluster_cleanly(self):
        from singers import analyze_singers
        def voice(f0, formants, dur=1.6):
            t = np.arange(int(SR * dur)) / SR
            sig = np.zeros_like(t)
            for h in range(1, 30):
                amp = sum(np.exp(-((h * f0 - f) ** 2) / (2 * 300 ** 2))
                          for f in formants) / h
                sig += amp * np.sin(2 * np.pi * h * f0 * t)
            return 0.3 * sig / np.max(np.abs(sig))
        lines, audio, truth = [], [], []
        for i in range(12):
            who = i % 2
            truth.append(who)
            lines.append({"start": round(i * 1.8, 2),
                          "end": round(i * 1.8 + 1.6, 2),
                          "text": f"line {i}"})
            audio.extend(voice(110 if who == 0 else 220,
                               [500, 1500] if who == 0 else [900, 2500]))
            audio.extend(np.zeros(int(SR * 0.2)))
        audio = np.array(audio)
        summary, assignments = analyze_singers(
            np.column_stack([audio, audio]), SR, lines, expected_singers=2)
        self.assertEqual(summary["singer_count"], 2)
        for sid in ("singer_1", "singer_2"):
            idx = [a["line_index"] for a in assignments if a["singer_id"] == sid]
            self.assertEqual(len({truth[i] for i in idx}), 1)

    def test_creator_cue_wins(self):
        from singers import analyze_singers
        def voice(f0, formants, dur=1.6):
            t = np.arange(int(SR * dur)) / SR
            sig = np.zeros_like(t)
            for h in range(1, 30):
                amp = sum(np.exp(-((h * f0 - f) ** 2) / (2 * 300 ** 2))
                          for f in formants) / h
                sig += amp * np.sin(2 * np.pi * h * f0 * t)
            return 0.3 * sig / np.max(np.abs(sig))
        lines, audio = [], []
        for i in range(8):
            who = i % 2
            lines.append({"start": round(i * 1.8, 2),
                          "end": round(i * 1.8 + 1.6, 2), "text": f"line {i}"})
            audio.extend(voice(110 if who == 0 else 220,
                               [500, 1500] if who == 0 else [900, 2500]))
            audio.extend(np.zeros(int(SR * 0.2)))
        audio = np.array(audio)
        cast = {"singers": [
            {"character_id": "low", "name": "Low Voice",
             "cue_line_indices": [0, 2, 4, 6]},
            {"character_id": "high", "name": "High Voice",
             "cue_line_indices": [1, 3, 5, 7]}]}
        summary, assignments = analyze_singers(
            np.column_stack([audio, audio]), SR, lines, cast=cast)
        self.assertEqual(summary["cast"]["cue_lines"], 8)
        self.assertTrue(all(a["identity_source"] == "creator_cue"
                            for a in assignments))
        self.assertEqual(assignments[1]["character_id"], "high")
