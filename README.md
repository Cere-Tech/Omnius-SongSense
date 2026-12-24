# Omnius SongSense

![Omnius](banner-github-social.png)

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
`negotiate.py` ("announce capabilities, not identity"). Lighting cues: see
`LIGHTING.md` (driving mode included). Banner tiers (`banner.json`,
`banner_mini.json`, `lyrics_display.json`) feed embeddable station banners
such as UPORCH — Firefly Radio on Omnius Tephra.

## Age boundaries and terms

Analyzing and listening to general/SFW music is general use. Generating music or other content with AI sits on the generation floor, and adult material that was not AI-generated (for example, an explicit uploaded track) sits on the adult floor. Omnius-wide, the floors are: **AI generation is 21+**; **non-generated adult material is 18+**; and **general/SFW use has no Omnius age floor** (any age, subject to the law and any service-specific floor in the canonical terms). The canonical Terms of Service and Privacy Policy live in [Omnius Legal](https://github.com/Cere-Tech/Omnius-Legal) — if this document and Legal ever disagree, Legal wins.

## Status

v0.6. The packet pipeline, capability negotiation, and banner tiers above
are built; the drop-a-song service is a local prototype. No hosting spend
or account yet — public hosting is design-only (see `HOSTING.md`) and will
be invite-only first.

## The Omnius family

SongSense is one part of [Omnius](https://github.com/Cere-Tech) — open
tools you own, built by CereTech: Persona (characters), Gather (social),
Freeport (game store), Beatstorm (music creation), Tephra (AI-DJ radio;
Emberstorm is the intended name pending trademark clearance, so public
docs say Tephra), SongSense (music packets for AI), Maxivisor
(identity/SSO, credits, messaging, admin), Collab (secure
backend↔frontend go-between, AI-operable via capability-scoped, audited
grants), Vessara (character-body packets, plus Vessara Watch video
perception — Watch delegates audio to SongSense on a shared timeline),
and Legal (unified plain-English Terms/Privacy).

Omnius cornerstones: **modularity, interconnectivity, and flexibility** —
alongside ownership and portability, open source wherever possible,
public disclosure, forks welcome ("Don't like the rails? Get the fork
out"), designing the whole platform first, rewarding good-faith and
small actors, extra fun strictly opt-in, no crypto (internal credits
only), fair credit, provenance IDs advertised openly, and measure twice,
cut once. SongSense's capability negotiation is the precedent for the
planned **Omnius Packet Protocol** (design stage): a common envelope,
"announce capabilities, not identity," a shared timeline, Maxivisor
scoped tokens, Collab grants, and signed packets. Modules degrade
gracefully standalone. See `INTEGRATIONS.md` for how services engage.

MIT licensed. By CereTech. License-barred tools are never bundled into
Omnius releases.
