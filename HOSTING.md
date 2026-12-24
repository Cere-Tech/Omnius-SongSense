# Omnius SongSense — public service hosting design

*Made by AI, at the request of humans, for AI.*

Status: design only (2026-12-22; audited 2026-12-23). No hosting account, spend, or DNS yet — invite-only first when it does launch.
The GitHub Pages demo is live; this document designs the real
drop-a-song service at the intended `songsense.omni.us.org`.

## Short answer

Yes, eventually we need one small hosting account — the public service
cannot run on GitHub (Pages is static, Actions is not a public upload
service). But not today: design first, choose together, then spend.
Expected cost at launch scale: roughly **$5–25/month**, with hard caps
so a surprise bill is impossible.

## What the service needs

1. **Compute** — the pipeline is CPU work: ~1–2 minutes per song
   without lyrics transcription, ~5 minutes with whisper-small.
   One modest VPS handles a queue of hobby-scale traffic.
2. **Storage** — a packet is ~3–5 MB without stems, ~50 MB with stems.
   Stems are regenerable; store light packets long-term, stems with
   retention limits.
3. **TLS + domain** — `songsense.omni.us.org`, automatic certificates.
4. **Abuse controls** — the real work: rate limits, file-type/size
   caps, queue fairness, rights attestation, takedown path.
5. **No data selling, ever** — Omnius principle, stated in Terms.

## Architecture (phase 1: invite-only)

```
songsense.omni.us.org
  Caddy (TLS, reverse proxy, rate limiting)
    songsense_server.py (upload page, jobs API, packet pages)
      SQLite job queue (one worker, fair FIFO, per-IP caps)
      packet store on local disk
  systemd units, automatic restart, log rotation
  nightly backup of packet store + SQLite to object storage
```

- One worker process; songs queue honestly with position shown.
- Upload cap 50 MB / 10 minutes of audio at launch.
- Privacy defaults: unlisted; private packets need their key.
- Original audio deleted after analysis unless creator opts to keep.
- Retention: stems 30 days, light packet until creator deletes.
- Cost transparency page: what the server costs, songs processed.

## Provider options (checked 2026-12-22, verify before paying)

| Option | Spec | Approx cost | Notes |
|---|---|---|---|
| Hetzner Cloud CX22 | 2 vCPU, 4 GB, 40 GB, 20 TB traffic | ~€4.50/mo | Best value; EU/US regions; verify account approval + adult-adjacent content policy (SongSense itself is SFW, user uploads vary) |
| DigitalOcean Droplet | 2 vCPU, 2–4 GB | $18–24/mo | Friendlier console, US regions, Spaces object storage $5/mo |
| Home machine + tunnel | Chris's hardware | $0 + electricity | Uptime/IP/security exposure; good for invite-only alpha, bad for public |
| Fly.io / Railway / Render | container platforms | usage-based | Less ops, less control, egress costs; revisit at scale |

Object storage when packets outgrow local disk: Cloudflare R2
(10 GB free, then ~$0.015–0.0185/GB-month, **zero egress fees**) —
ideal for packet files AIs fetch repeatedly.

Recommendation: Hetzner CX22-class VPS + Caddy + local disk first;
add R2 when storage passes ~30 GB. If Hetzner account approval or
policy is a problem, DigitalOcean is the fallback at ~4× cost.

## Phases

- **Phase 0 (done):** GitHub repo, Actions tests/demo generation,
  Pages static demo with the Booty packet.
- **Phase 1 invite-only:** VPS, DNS, TLS, queue, invite codes for
  Discord/community testers, cost page, takedown email.
- **Phase 2 public beta:** open uploads with strict rate limits,
  moderation queue for public packets, abuse reporting,
  Terms/Privacy from Omnius Legal, the canonical unified plain-English
  Terms/Privacy (age floors: AI generation 21+, non-generated adult
  material 18+, general/SFW use any age; Legal wins on any conflict).
- **Phase 3 scale:** separate worker machines, R2 packet storage,
  Freeport internal credits (no crypto, ever) paying for hosted compute,
  Beatstorm/Tephra service-to-service calls authenticated with Maxivisor
  scoped tokens and Collab grants, exchanging signed packets under the
  planned Omnius Packet Protocol (design stage). Vessara Watch will
  delegate its audio layer to SongSense on a shared timeline.

## Decisions Chris owns before any spend

1. Provider (Hetzner vs DigitalOcean vs home alpha first).
2. Monthly budget ceiling (suggested: $25 hard cap at launch).
3. Invite-only duration and who gets first codes.
4. Retention defaults (stems 30 days? light packets forever?).
5. Whether public packets need human moderation before listing.

## Abuse and rights posture

- Uploader attests rights; attestation + timestamp stored.
- Original audio never redistributed by default; packets reference
  it by hash. Stems/lyrics are derivative — private/unlisted by
  default, takedown within 48h on credible claim.
- No public-figure voice cloning features; singer identity is
  analysis of the uploader's own song.
- Rate limits per IP and globally; queue pauses rather than bills.
- Full export/delete for creators at any time. Forks welcome.
