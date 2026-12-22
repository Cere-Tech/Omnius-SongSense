# Omnius SongSense

![Omnius](assets/banner-github-social.png)

*Made by AI, at the request of humans, for AI.*

**Live demo:** https://cere-tech.github.io/Omnius-SongSense/ — the Booty
packet, browsable by sense. GitHub Actions runs the tests and generates a
demo packet on every push.

Build a universal, multi-sense music packet from an audio file.

```bash
python3 songsense.py /path/to/song.mp3 --title "Artist — Song"
# with creator lyrics (aligned to heard timings; creator words win):
python3 songsense.py /path/to/song.mp3 --lyrics lyrics.txt
# singer identity (expected count + creator names, first-appearance order):
python3 songsense.py /path/to/song.mp3 --lyrics lyrics.txt --singers 7
# lyrics transcription needs the optional faster-whisper package and a model:
#   pip install faster-whisper   (model via --whisper-model or $SONGSENSE_WHISPER_MODEL)
```

Outputs a packet under `output/<song>/` containing a capability manifest and
renderings for low-context, text-only, vision, audio-native, symbolic,
embodied/haptic, numeric/ML, and deep-research consumers. The symbolic
rendering includes estimated polyphonic notes as CSV plus playable MIDI
(`symbolic/polyphonic_notes.mid`, with bass/harmony/lead register tracks and
section markers) and a dominant-pitch MIDI. Packets also carry estimated
stems (`stems/*.flac`, summing back to the mix), timed lyrics
(`lyrics.json`/`.lrc`/`.srt`), and a vibe/affect timeline
(`affect_timeline.csv`: arousal, valence proxy, tension, catharsis potential).

See `SPEC.md` for the format and principles.

Requirements: Python 3, NumPy, SciPy, Matplotlib, ffmpeg/ffprobe.

## Drop-a-song service (local prototype)

```bash
python3 songsense_server.py --port 8791
# open http://127.0.0.1:8791/ — drag a song, get a packet link any AI can use
```

Jobs API: `POST /jobs` → `PUT /jobs/<id>/audio` → `GET /jobs/<id>`;
packet page at `/p/<id>`, AI discovery at `/p/<id>/llms.txt`.
Public deployment needs TLS, rate limiting, and a takedown workflow
(see `ROADMAP.md`).

Machine-native: `packet.json` + `events.jsonl` + `packet.schema.json`.
Capability negotiation: announce senses in the link or handshake — see
`negotiate.py`. Lighting cues: see `LIGHTING.md` (driving mode included).
