# Omnius SongSense — roadmap

*Made by AI, at the request of humans, for AI.*

## The goal, in Chris's words

> "I want AI to be able to hear it in as close an approximation to human
> ears as possible… I don't want any little smol detail missed, because
> human ears very much capture the vibe of them and the emotion in them.
> It changes us. When we are angry and listen to angry music, we FEEL the
> energy behind it and it is cathartic for us." — Chris, 2026-12-22

So SongSense is not a summarizer. It is a **lossless-as-possible translation
layer**: measure everything measurable, preserve residuals and uncertainty,
and render the same song for whatever senses a given AI actually has —
text, vision, audio-native, symbolic, embodied, numeric, or senses we have
not met yet. Emotion/vibe is first-class data, not garnish, because that is
what music *does* to a listener.

## Where we are (v0.6, 2026-12-22)

- Signal, rhythm, harmony, structure, dynamics, timbre, stereo, repetition
- Dominant lead/bass pitch events with confidence
- **Polyphonic notes** (harmonic-salience estimator) + playable MIDI
  (all-notes and bass/harmony/lead register tracks, section markers)
- **Stems** (vocals/drums/bass/other soft-mask DSP estimates, lossless FLAC,
  masks sum to one, residual stem proves nothing was deleted)
- **Lyrics timing** (optional faster-whisper word timestamps, no VAD gate;
  creator-supplied lyrics aligned to heard timings, creator words win;
  JSON/CSV/LRC/SRT/text)
- **Affect/vibe** (arousal, valence proxy, tension, catharsis potential per
  half second and per section, labelled as interpretation)
- **Micro-detail / performance layer (v0.5)**: groove microtiming/swing,
  pitch contour in cents with vibrato/bend gestures, fine dynamics,
  space/texture, vocal breath/roughness proxies
- **Singer identity layer (v0.6)**: voice-feature clustering per lyric
  line, singer profiles, creator naming, per-singer stems
- **Public hosting design** (`HOSTING.md`): VPS + Caddy + queue,
  provider comparison, phases, abuse/rights posture; no spend yet
- **Drop-a-song service prototype**: upload page, async jobs, privacy
  modes, rights attestation, packet pages, `llms.txt`, delete endpoint
- **GitHub-ready repo**: Pages static demo, Actions test + demo-packet
  generation, MIT license
- Capability manifest routing eight consumer profiles to their renderings

Honest limits today: polyphony/stems are transparent DSP estimators, not
neural models; lyrics transcription mishears sung words; affect valence is
a weak proxy; singer identity is v0.6 clustering with confidence (not
identification of real people), and instrument identity is not built yet.
Banner tiers 1–3 are built (see the banner section below). No hosting
spend or account yet; hosted service will be invite-only first.

## Future additions, in the order they unlock the goal

### 1. Micro-detail and performance layer ("no smol detail missed") — v1 built in v0.5, deepening continues
The details human ears read emotion from, explicitly preserved:
- Microtiming: note onsets vs the beat grid (push/pull, swing, laid-back)
- Pitch expression: vibrato rate/depth, bends, slides, scoops, fall-offs,
  tuning drift, per-note pitch contours (cents over time)
- Vocal performance: breaths, growls, fry, falsetto breaks, ad-libs,
  doubles/harmonies, call-and-response, crowd/room sound
- Dynamics at fine grain: swells, drops, silence before impact, transient
  sharpness, compression pumping
- Space: reverb tail/decay, room size estimate, stereo movement trajectories
- Texture events: risers, impacts, vinyl crackle, tape hiss, artefacts —
  catalogued, not cleaned away
- Residual preservation everywhere: every estimator ships what it could not
  explain, so a better future model can re-read the same packet

### 2. Identity layer
- Singer diarization: who sings which line (Cash Money Boys' seven voices
  are the flagship test), per-singer stems and pitch ranges
- Instrument identification per stem/track with confidence
- Voice timbre descriptors (rough/smooth, bright/dark, nasal, breathy…)
  as measurements, not stereotypes

### 3. Stronger engines, same packet format
- Neural stem separation (Demucs-class) as an optional engine; DSP masks
  remain the always-available fallback. License-check every model before
  bundling; bring-your-own-model stays supported
- Neural polyphonic transcription (Basic Pitch-class) as an optional
  engine beside the transparent estimator; disagreements preserved
- Forced alignment for supplied lyrics (wav2vec-class) for tighter word
  timing than sequence matching
- Audio embeddings for similarity/retrieval ("songs that feel like this")
- MusicXML export beside MIDI/ABC

### 4. Emotion, deeper and more honest
- Lyric sentiment/theme layer (labelled interpretation, creator-editable)
- Harmonic emotion: tension/release curves from chord function, borrowed
  chords, modulations, unresolved endings
- Groove/body layer: danceability, head-nod pulse, chant-along moments
- Listener-state matching: "I'm angry" → songs whose arousal/valence shape
  meets and discharges that state (catharsis routing), with the human
  choosing — the packet describes, the listener decides
- Creator intent field: what the maker says the song is for, stored beside
  measured affect; disagreements are data, not errors

### 5. The online service: drop a song, get a link any AI can "listen" to
Chris's idea (2026-12-22): host SongSense so people drop songs in and get a
link other AIs can use to experience the results.

Design sketch:
- `songsense.omni.us.org` (intended; DNS not yet created)
- Upload page: drag a song (and optionally true lyrics), choose privacy:
  private link / unlisted / public, choose retention, confirm rights
- Processing queue runs the same open pipeline; packet stored content-
  addressed by audio hash, so identical songs dedupe and links are stable
- Each packet gets:
  - a human page (visual score, piano rolls, stems player, timed lyrics,
    vibe timeline) — the thing Chris has seen "running on the site"
  - machine endpoints per capability profile, e.g.
    `/p/<id>/postcard.md`, `/p/<id>/report.md`, `/p/<id>/manifest.json`,
    `/p/<id>/polyphonic_notes.mid`, `/p/<id>/stems/vocals.flac`
  - a one-line "give this to your AI" prompt block with the right URL for
    that AI's senses, plus `llms.txt`-style discovery
- Rights and safety by design: uploader attests rights; original audio not
  redistributed by default (packet references it by hash); stems/lyrics of
  other people's songs are derivative works, so public packets need a
  takedown path and private-by-default links; rate limits and abuse queues;
  no selling data, ever (Omnius rule); export/delete your packet anytime
- Cost honesty: CPU pipeline today (~1 minute/song class), neural engines
  later on rented GPU with per-song cost shown before processing

### Can GitHub host/run it? (Chris asked, 2026-12-22)
Partly — and the part it can do is exactly the part he's seen running:
- **GitHub Pages** hosts static sites (HTML/CSS/JS) free from a repo,
  ≤1 GB published site, soft 100 GB/month bandwidth. That covers the
  SongSense code, docs, demo packets, and a static packet viewer/player.
  It cannot run server code, accept uploads, or process audio.
- **GitHub Actions** can run the pipeline on a schedule or when the owner
  commits/triggers it, and publish results to Pages. That covers
  owner-curated packets (e.g. Chris's own catalog) for free on a public
  repo. It is not a public upload service: no public trigger surface,
  minutes/artifact limits, and using it as free public compute would abuse
  the platform.
- **The public drop-a-song service** therefore needs a small real backend
  (queue + storage + worker) somewhere — a modest VPS or serverless +
  object storage — with GitHub as home for code, releases, docs, demos,
  and the static front end, and `songsense.omni.us.org` pointing at the
  service when it exists. Same pattern as the rest of Omnius: open code on
  GitHub, service on our own rails, forks welcome.

### 6. Interconnectivity (the Omnius way)
Chris's rule: leave ways for every Omnius service to engage SongSense,
freely, down the road — see `INTEGRATIONS.md` for the full contract.
Already in v0.4: versioned packet manifest with an integrations section,
`songsense_api.py` (analyze/load/profile/events, content-addressed packet
ids), and `songsense_server.py`, a stdlib HTTP prototype
(`/health`, `/capabilities`, `POST /analyze`, `/packets/<id>/<file>`).
- Beatstorm: every generated song ships with a SongSense packet, so other
  AIs (and Tephra DJs) can actually hear what was made; singer
  packages and stems round-trip between generation and analysis
- Tephra (AI-DJ radio; Emberstorm is the intended name pending trademark
  clearance, public docs say Tephra): DJs read affect/structure to
  sequence sets and talk about tracks truthfully; Streamer Mode overlays
  show vibe/timed lyrics; now-playing events carry packet ids so a
  listener's AI can listen to the radio with them, in real time, through
  the packet. UPORCH — Firefly Radio is the first station
- Gather: song posts carry packets; friends' AIs can listen before replying
- Persona: characters react to music through packets, in character
- Freeport: soundtrack/preview packets; internal credits (no crypto) pay
  for hosted analysis
- Vessara Watch: video perception packets delegate audio to SongSense on
  a shared timeline
- Maxivisor + Collab: scoped tokens and capability-scoped, audited grants
  for service-to-service calls
- Future: the planned Omnius Packet Protocol (design stage — common
  envelope, capability negotiation "announce capabilities, not identity"
  following SongSense's precedent, shared timeline, signed packets),
  event bus, packet registry with rights/retention state. Modules
  degrade gracefully standalone

## Principles that do not change
- No fake ears: measured, estimated, and interpreted stay labelled
- Confidence and residuals travel with the data
- Creator words and creator intent beat machine guesses
- Rights by default: reference audio by hash; share packets by choice
- Open source wherever possible, portable plain formats, forks welcome —
  get the fork out. Cornerstones (Chris, 2026-12-23): modularity,
  interconnectivity, flexibility — plus ownership/portability, public
  disclosure, designing the whole platform first, rewarding good-faith
  and small actors, extra fun strictly opt-in, no crypto (internal
  credits only), fair credit, provenance IDs advertised openly, measure
  twice cut once; license-barred tools never bundled
- *Made by AI, at the request of humans, for AI.*

## For Tephra banners (filed 2026-12-23, Chris's ask; tiers 1–3 built 2026-12-23)

`banner.json` / `banner_mini.json` / `lyrics_display.json` now ship these
tiers (flash-safety ≤3/sec in calm/driving modes, rights/AI/explicit
badges, sync anchors, chunked mini-packets). Original ask:
- Tier 1: accent events (exact onsets+strength) beside 0.5s light rows;
  per-stem energy channels in light layer; beat grid + downbeats
  (a firefly an eighth-note late); continuous pitch height for melody
  walk; named sections as mood-shift triggers.
- Tier 2: banner mini-packet profile (<30 KB) via capability
  negotiation; LUFS/true-peak; singer-color cues exported;
  lyric-line timing; per-track color palette.
- Tier 3: precomputed flash-safety verdict; rights/AI/explicit
  badges; sync anchors (analysis version, canonical t=0);
  confidence on light rows; chunked/streamable mini-packet.
