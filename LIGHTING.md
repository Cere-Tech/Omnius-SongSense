# Omnius Lighting — music you can see in the room

*Made by AI, at the request of humans, for AI. Also for humans in SUVs.*

## The idea

Reactive LED strips listen with a microphone and chase loudness. A
SongSense packet already knows the song: sections, vibe, who is
singing, where the impacts land, how the groove leans. So Omnius
lighting is **choreographed ahead of playback**, not reactive:
the light show is a rendering of the packet, like the postcard is
for text and the piano roll is for vision.

## What exists now (prototype)

`lighting.py` turns any packet into cues:

- **Scene cues** per section — hue from affect valence, intensity
  from section loudness.
- **Singer cues** — each singer/character keeps a stable color;
  their entrance washes the room in it. Lil Lowbrowz gets her color
  every time she takes a line, in any song, once cast cues name her.
- **Accent cues** — dynamics impacts, flash-rate capped.

Exports: `lighting/cues.json` (canonical), `cues.csv`
(sequencer/spreadsheet), `wled.json` (WLED state payloads to POST
to `http://<device>/json/state` at cue times).

Booty proof: 191 cues (18 scenes, 67 singer entrances, 106 accents).

## Hardware landscape

- **WLED** (ESP8266/ESP32, open source): the DIY standard for
  addressable strips — car interiors, rooms, desks. JSON API over
  WiFi, segments, effects, palettes, presets, playlists, and an
  AudioReactive usermod for mic-chasing when no packet exists.
  Our first target: cheap, open, everywhere.
- **xLights / Vixen** (open source sequencers): frame-accurate
  shows for houses and venues; speak E1.31 (sACN), Art-Net, DDP,
  DMX. Our cues.csv is the bridge; timing tracks can be generated
  from packet sections/lyrics/beats.
- **DMX512 / Art-Net / sACN**: stage and venue fixtures, moving
  heads. A cue-to-DMX player is a small, well-understood build.
- **Consumer smart lighting** (Hue, Nanoleaf, Govee): friendly
  APIs, higher latency; fine for ambience scenes, not accents.
  Support as scene-only renderings, honestly labelled.
- **Car interiors**: 12V addressable strips + ESP32/WLED is the
  common build. Bluetooth-only strips are a dead end for sync.

## Platform fit

- **Tephra** (AI-DJ radio; Emberstorm is the intended name pending
  trademark clearance): the AI DJ runs the room — now-playing packet
  drives listener light shows in sync with the stream; Streamer Mode
  overlays and room lights share one cue clock. UPORCH — Firefly
  Radio's banner fireflies are this same idea, opt-in per listener.
- **Beatstorm**: every generated song ships with a light show;
  creators pick singer colors in the cast editor.
- **Gather**: listening parties where everyone's room breathes
  with the same song.
- **Persona**: a character's room/presence lighting reacts to
  music they are "hearing" through SongSense.
- **Freeport**: game soundtracks and store events with synced
  physical lighting; credits for hosted cue generation.
- **SongSense**: lighting is one more sense-specific rendering —
  the embodied profile, for rooms and vehicles instead of robots.

## Safety, non-negotiable

- **Driving mode**: slow fades only, brightness capped, no strobe,
  no accents chasing the beat in the driver's eyeline. Parked/show
  mode is where the party lives.
- **Photosensitivity**: flash-rate caps in every mode (banner tiers
  enforce ≤3 flashes/sec in calm/driving modes); cue generation
  enforces minimum accent gaps.
- **Local-first**: lights are controlled on the local network;
  no cloud account required to make a room glow.

## Roadmap

1. Cue player: packet + audio clock -> WLED (done: cue export).
2. Beat-grid chase effects from microtiming (groove-aware chases).
3. xLights timing-track export; DMX/Art-Net/sACN player.
4. Hue/Nanoleaf scene rendering.
5. Tephra sync: shared cue clock across stream listeners.
6. Creator lighting editor in Beatstorm (singer colors, scenes).
