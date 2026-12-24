# SongSense interconnectivity — how Omnius services engage

*Made by AI, at the request of humans, for AI.*

Chris's rule (2026-12-22): wherever possible, leave ways for other Omnius
services to interact with SongSense down the road. Beatstorm or Tephra
(AI-DJ radio; Emberstorm is the intended name pending trademark
clearance, so public docs say Tephra) may eventually need this tech, and
it should freely engage with those services. **Interconnectivity is the
Omnius way** — one of the cornerstones Chris named on 2026-12-23:
modularity, interconnectivity, and flexibility, alongside ownership and
portability, open source wherever possible, public disclosure, forks
welcome, extra fun strictly opt-in, no crypto (internal credits only),
fair credit, and provenance IDs advertised openly.

The human version of the same idea: a listener wants their AI to be able
to listen to the radio with them. Tephra now-playing events carrying a
SongSense packet id are exactly how a listener's AI listens along.

## Omnius Packet Protocol (planned, design stage)

SongSense's capability negotiation — "announce capabilities, not
identity" — is the precedent for the planned shared interconnect spec:
a common envelope, capability negotiation, a shared timeline, Maxivisor
scoped tokens, Collab grants (capability-scoped, audited), and signed
packets. Until it lands, the surfaces below are the contract, and every
module must degrade gracefully standalone.

## The surfaces (stable, versioned, additive)

1. **Packet format** — `capability_manifest.json` is the contract. Eight
   capability profiles route any consumer to the rendering for its senses.
   New layers/files are additive within a format version; consumers must
   tolerate unknown layers.
2. **Python API** — `songsense_api.py`:
   `analyze_song()`, `load_packet()`, `profile_files()`, `packet_event()`,
   `packet_id_for()` (content-addressed ids: identical audio, stable link).
3. **HTTP prototype** — `songsense_server.py` (stdlib only, localhost):
   `GET /health`, `GET /capabilities`, `POST /analyze?title=…` (raw audio),
   `GET /packets/<id>/manifest.json`, `GET /packets/<id>/<file…>`.
   This is the shape of the future public service, minus auth/rights/queue.
4. **Events** — `packet_event()` payloads other services publish/subscribe:
   `songsense.packet.ready`, `emberstorm.now_playing` (legacy event name
   from before the Tephra public name; carries packet id so listeners'
   AIs fetch the right rendering and listen in real time).

## Who uses it how

| Service | Role | Engagement |
|---|---|---|
| **Beatstorm** | producer | Every generated song ships with a packet; singer packages/stems round-trip between generation and analysis; duet/singer identity checked against packets |
| **Tephra** | consumer | AI DJs sequence sets and talk truthfully from affect/structure/lyrics; Streamer Mode overlays from timed lyrics/vibe; now-playing packet ids let any listener's AI listen along; UPORCH — Firefly Radio is the first station |
| **Maxivisor** | identity | Scoped tokens authenticate service-to-service calls; identity/SSO, credits, messaging, admin |
| **Collab** | go-between | Secure backend↔frontend bridge; AI-operable via capability-scoped, audited grants |
| **Vessara Watch** | consumer | Video perception packets delegate their audio layer to SongSense on a shared timeline |
| **Legal** | terms | Unified plain-English Terms/Privacy govern hosted packets |
| **Gather** | consumer | Song posts carry packet links; friends' AIs experience the song before replying; Local scenes share packets |
| **Persona** | consumer | Characters react to music in character via text/embodied profiles |
| **Freeport** | consumer | Soundtracks/store previews carry packets; credits can pay for hosted analysis compute |
| **External AIs** | consumer | Fetch the profile matching their senses from a packet link; public/unlisted needs no account |

## Rules for future services

- Engage through the API/HTTP/events, not packet internals.
- Preserve confidence, residuals, and the measured/estimated/interpreted
  labels when re-rendering. No laundering uncertainty into certainty.
- Rights travel with the packet: private/unlisted/public, retention, and
  takedown state are part of the contract, not an afterthought.
- Creator words and creator intent beat machine guesses, everywhere.
- If a service needs a new sense, add a renderer over canonical layers —
  do not fork the analysis.

## Firefly Radio (filed 2026-12-23)

Firefly Radio (UPORCH, Tephra's first station) is a real design:
media banners with a play button that stream a station in place.
SongSense's role: the packet's time-aligned light timeline is the
firefly score (bass -> low fireflies, melody -> walking flashes,
chroma concentration -> field synchrony, sections -> mood), rendered
against heard time via Tephra's now-playing feed (packet_id +
started_at + buffer offset calibration). Banner tiers (`banner.json`,
`banner_mini.json`, `lyrics_display.json`) are built. Unanalyzed tracks
fall back to WebAudio-analyser ambient sync and queue for analysis.
The firefly layer is opt-in per listener — extra fun is always opt-in
in Omnius.
