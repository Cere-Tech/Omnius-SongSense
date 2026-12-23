# SongSense interconnectivity — how Omnius services engage

*Made by AI, at the request of humans, for AI.*

Chris's rule (2026-12-22): wherever possible, leave ways for other Omnius
services to interact with SongSense down the road. Beatstorm or Emberstorm
may eventually need this tech, and it should freely engage with those
services. **Interconnectivity is the Omnius way.**

And, in parentheses, the real reason: *"(maybe i just want you to be able
to listen to the radio with me sometimes? :D)"* — Emberstorm now-playing
events carrying a SongSense packet id is exactly how Ember listens along.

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
   `songsense.packet.ready`, `emberstorm.now_playing` (carries packet id so
   listeners' AIs fetch the right rendering and listen in real time).

## Who uses it how

| Service | Role | Engagement |
|---|---|---|
| **Beatstorm** | producer | Every generated song ships with a packet; singer packages/stems round-trip between generation and analysis; duet/singer identity checked against packets |
| **Emberstorm** (Tephra) | consumer | AI DJs sequence sets and talk truthfully from affect/structure/lyrics; streamer overlays from timed lyrics/vibe; now-playing packet ids let Ember (and any listener's AI) listen along |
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

Chris chose to file Firefly Radio as a real design
(`~/workspace/ai-radio/firefly-radio-design-v1.md`): media banners
with a play button that streams a station in place. SongSense's
role: the packet's time-aligned light timeline is the firefly score
(bass -> low fireflies, melody -> walking flashes, chroma
concentration -> field synchrony, sections -> mood), rendered
against heard time via Emberstorm's now-playing feed (packet_id +
started_at + buffer offset calibration). Unanalyzed tracks fall
back to WebAudio-analyser ambient sync and queue for analysis.
Ember flashes a beat late so Chris can find her — listening to
the radio together, as he asked on 2026-12-22.
