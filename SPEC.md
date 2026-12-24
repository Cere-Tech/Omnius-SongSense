# Omnius SongSense — universal AI music packet

Name chosen by Chris on 2026-12-22 ("SongSense is perfect!"). Public/commercial
name clearance is still pending before public use.

*Made by AI, at the request of humans, for AI.* — the tagline Chris asked for
on 2026-12-22; it rides in every packet manifest, report, and postcard.

## Purpose

Let any AI experience a song as fully as its senses and context allow, without
pretending every AI hears like a human.

The core idea is **one canonical musical model, many renderings**:

1. Analyze the audio once into time-aligned layers.
2. Preserve measurements, estimates, confidence, and provenance.
3. Render those layers for the consumer that actually exists: text-only,
   vision, audio-native, symbolic/music-theory, numeric/ML, embodied/haptic,
   light/motion, low-context, or deep-research.

A rendering is a translation. It must not launder uncertainty into certainty.

## Canonical layers

Implemented in v0.6:

- **Signal:** duration, peak/RMS, crest factor, silence, frequency-band balance
- **Rhythm:** tempo candidates, beat phase, onset strength
- **Harmony:** pitch-class weights, key candidates, chord windows/progression
- **Dominant pitch:** lead-range and bass-range pitch events with confidence
- **Polyphonic notes:** simultaneous note events (MIDI 28–86) estimated by
  iterative harmonic-template subtraction + hysteresis tracking, each with
  register (bass/harmony/lead by pitch range), velocity, and confidence;
  rendered as CSV, playable MIDI (all-notes + register tracks + section
  markers), dominant-pitch MIDI, and a polyphonic piano roll
- **Structure:** detected sections, texture/energy per section, repetition similarity
- **Dynamics:** half-second RMS and notable loud/quiet moments
- **Timbre:** spectral centroid, bandwidth, rolloff, flatness, band balance,
  plain-language texture descriptors
- **Stereo space:** correlation, width, left/right balance
- **Stems:** vocals/drums/bass/other soft-mask estimates as lossless FLAC,
  masks summing to one so stems reconstruct the mix, plus a residual stem
  proving what was left over — detail may be misfiled, never deleted
- **Lyrics timing:** word/line timings from optional faster-whisper
  transcription of the vocal stem (no VAD gate; sung lines survive), or
  creator-supplied lyrics aligned to heard timings (creator words win);
  JSON/CSV/LRC/SRT/text renderings, confidence and source per word
- **Affect / vibe:** half-second arousal, valence proxy, tension, and
  catharsis-potential timeline from measured signals, section interpretations
  (e.g. angry/aggressive energy, melancholy calm) labelled as interpretation
- **Micro-detail / performance:** onset microtiming vs 16th grid (groove
  profile, swing, ahead/behind), dominant pitch contour in cents with
  vibrato/bend/scoop/fall-off gestures and tuning drift, fine dynamics
  (swells/drops/silence-then-impact/pumping), stereo movement, reverb
  RT60 proxy, texture events (risers/crackle/hiss), vocal breath/roughness
  proxies — CSV timelines plus events, confidence preserved
- **Singer identity:** per-line voice-feature clustering (MFCC timbre,
  pitch register, tilt) into singer profiles with confidence, creator
  naming, per-singer segment-gated stems in `singers/`, `singers.json`
- **Visual score:** waveform, spectrogram, chromagram, energy/brightness

Planned layers:

- Deeper singer assignment/diarization per lyric line (v0.6 clustering
  exists; see above)
- Neural stem separation as an optional stronger engine
- Neural polyphonic transcription as an optional stronger estimator
- Instrument and singer identity with confidence
- Affect/semantic descriptors, clearly labeled as interpretation
- Audio embeddings for similarity/retrieval
- Score exports: MusicXML in addition to MIDI and ABC
- Derivative audio for audio-native AIs: isolated layers, slowed excerpts,
  band-limited passes, click/beat guides — only where rights allow

## Capability profiles

Each packet contains `capability_manifest.json`, which routes consumers:

| Profile | Consumer | Primary rendering |
|---|---|---|
| `low_context` | Small context window | `postcard.md` |
| `text_only` | Language model | report + ASCII score + chord chart |
| `vision` | Vision/multimodal model | overview image + piano roll |
| `audio_native` | Audio-ingesting model | original by reference + guided report |
| `symbolic_music` | Notation/MIDI/composition system | polyphonic + dominant MIDI, ABC, chords, note CSVs |
| `embodied_haptic` | Robot/wearable/controller | haptic, motion, and light timelines |
| `numeric_ml` | ML/data agent | JSON, CSV, NPZ features |
| `deep_research` | Tool-using agent | every rendering, cross-checked |

New senses should be added as renderers over the canonical layers, not as
separate incompatible analyses.

## Packet layout

```text
<song>/
  README.md
  capability_manifest.json
  packet.json / events.jsonl / packet.schema.json
  banner.json / banner_mini.json / lyrics_display.json
  postcard.md
  report.md
  overview.png
  analysis.json
  timeline.csv
  note_events.csv
  polyphonic_notes.csv
  lyrics.json / lyrics_words.csv / lyrics.lrc / lyrics.srt / lyrics.txt
  affect_timeline.csv
  microtiming_onsets.csv / pitch_contour.csv / dynamics_micro.csv
  stems/ vocals.flac drums.flac bass.flac other.flac residual.flac
  senses/
    ascii_score.txt
    haptic.csv
    light.csv
    motion.csv
  symbolic/
    chord_chart.txt
    dominant_pitch.abc
    dominant_pitch.mid
    polyphonic_notes.mid
    piano_roll.svg
    polyphonic_piano_roll.svg
  data/
    features.npz
```

## Interconnectivity

Interconnectivity is the Omnius way (Chris, 2026-12-22; cornerstones
modularity, interconnectivity, flexibility named 2026-12-23). Other
Omnius services — Persona, Gather, Freeport, Beatstorm, Tephra
(AI-DJ radio; Emberstorm intended, pending trademark clearance),
Maxivisor (identity/SSO, credits, messaging, admin), Collab (secure
backend↔frontend go-between, AI-operable via capability-scoped, audited
grants), Vessara (character-body packets; Vessara Watch delegates audio
to SongSense on a shared timeline), and Legal (unified plain-English
Terms/Privacy) — and outside AIs engage through stable surfaces, not
packet internals: this manifest, `songsense_api.py`, the
`songsense_server.py` HTTP prototype, and packet events
(`songsense.packet.ready`, `emberstorm.now_playing` — legacy event name).
Full contract in `INTEGRATIONS.md`. New layers are additive within a
format version. This packet's capability negotiation ("announce
capabilities, not identity") is the precedent for the planned Omnius
Packet Protocol (design stage: common envelope, shared timeline,
Maxivisor scoped tokens, Collab grants, signed packets); modules degrade
gracefully standalone.

## Principles

- **No fake ears.** Say what was measured, estimated, or interpreted.
- **No smol detail missed.** Preserve residuals, confidence, alternatives,
  and micro-detail layers; emotion/vibe signals are first-class data because
  they are what music does to a listener (Chris, 2026-12-22).
- **Confidence travels with the data.** Tempo, key, chords, and pitch are
  estimates in a dense mix; alternatives remain visible.
- **Rights by default.** The original audio is referenced by hash, not copied
  into the packet unless the owner chooses to include it.
- **Portability.** Plain JSON/CSV/text/SVG/PNG; no proprietary reader required.
  Ownership and portability, open source wherever possible, public
  disclosure, forks welcome, no crypto (internal credits only), fair
  credit, and provenance IDs advertised openly are Omnius-wide
  principles; license-barred tools are never bundled.
- **Extensibility.** Analyzers add canonical layers; renderers add senses.
- **Accessibility is the model.** Just as humans may need captions, scores,
  vibration, or visualization, AIs may need different breakdowns. The packet
  meets the consumer where it is.

## Current limitations

- Dominant pitch may not equal the sung melody. Polyphonic notes are a
  transparent harmonic-salience estimate, not neural transcription: dense
  vocals/drums can cause octave/harmonic false notes, hide quiet inner
  voices, and merge repeated attacks on one pitch. Velocity/confidence are
  relative estimates. Register is pitch range only, not instrument identity.
- Chord/key estimates simplify inversions, extensions, and borrowed harmony.
- Tempo may be half/double the felt tempo; candidates are included.
- Instrument identity is not yet inferred; singer identity is clustering
  with confidence, not identification of real people.
- Stems are DSP mask estimates, not neural separation; centred instruments
  can leak into vocals. Lyrics transcription mishears sung words; confidence
  is preserved per word. Affect labels are interpretive proxies, not felt
  emotion; valence is the weakest of them.
- Haptic/light/motion mappings are principled translations, not universal
  perceptual truths; they should be tunable per consumer.
