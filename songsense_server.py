#!/usr/bin/env python3
"""Omnius SongSense drop-a-song service (stdlib only prototype).

This is the interconnectivity proof-of-life: other Omnius services and
outside AIs engage SongSense over HTTP instead of shelling out.

  GET  /health                         -> service + tagline + version
  GET  /capabilities                   -> profiles, layers, integrations
  POST /analyze?title=Artist%20—%20Song   (raw audio body)
                                       -> packet summary + packet_id + URLs
  GET  /packets/<id>/manifest.json     -> capability manifest
  GET  /packets/<id>/<file...>         -> any packet file (postcard, MIDI,
                                          stems, lyrics, affect, ...)

Drop a song at GET / (drag & drop page), or via jobs:
  POST /jobs {title, lyrics?, privacy, rights_attested} -> job + upload URL
  PUT  /jobs/<id>/audio   raw audio -> async analysis
  GET  /jobs/<id>         status -> packet_id + URLs when done
  GET  /p/<id>            human packet page; /p/<id>/llms.txt for AIs
  DELETE /packets/<id>    delete (packet key or service token)
Privacy public|unlisted|private; rights attestation required for jobs.
Binds 127.0.0.1 by default; public deployment still needs TLS, rate
limiting, abuse/takedown workflow, durable storage (see ROADMAP.md).
"""
from __future__ import annotations

import argparse
import html
import json
import mimetypes
import os
import secrets
import shutil
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlparse

from negotiate import PROFILES, rendering_plan
from songsense_api import FORMAT_VERSION, INTEGRATIONS, TAGLINE, analyze_song, packet_id_for

STORE = Path(os.environ.get("SONGSENSE_STORE",
                            Path(__file__).parent / "output" / "server-packets"))
JOBS: dict[str, dict] = {}
LOCK = threading.Lock()

UPLOAD_PAGE = """<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Omnius SongSense — drop a song</title>
<style>body{font-family:system-ui,sans-serif;background:#111827;color:#f9fafb;
max-width:760px;margin:2rem auto;padding:0 1rem}h1{color:#f59e0b}
#drop{border:2px dashed #f59e0b;border-radius:16px;padding:3rem 1rem;text-align:center}
#drop.over{background:#1f2937}input,textarea,select,button{width:100%;margin:.4rem 0;
padding:.7rem;border-radius:8px;border:1px solid #374151;background:#1f2937;color:#f9fafb}
button{background:#b45309;font-weight:700;cursor:pointer}label{font-size:.9rem;color:#d1d5db}
a{color:#fbbf24}.tag{font-style:italic;color:#fbbf24}</style></head><body>
<h1>✦ Omnius SongSense</h1><p class="tag">Made by AI, at the request of humans, for AI.</p>
<p>Drop a song. Get a link any AI can listen through — in whatever senses it has.</p>
<div id="drop">Drag &amp; drop audio here, or <input type="file" id="file" accept="audio/*"></div>
<label>Title <input id="title" placeholder="Artist — Song"></label>
<label>True lyrics (optional; creator words win)
<textarea id="lyrics" rows="5"></textarea></label>
<label>Privacy <select id="privacy"><option value="unlisted">Unlisted link</option>
<option value="public">Public</option><option value="private">Private (key required)</option></select></label>
<label><input type="checkbox" id="rights" style="width:auto">
I have the rights to analyze and share this song as a SongSense packet.</label>
<button id="go">Make my SongSense link</button><p id="status"></p>
<script>
let chosen=null;const drop=document.getElementById('drop');
drop.ondragover=e=>{e.preventDefault();drop.classList.add('over')};
drop.ondragleave=()=>drop.classList.remove('over');
drop.ondrop=e=>{e.preventDefault();drop.classList.remove('over');
chosen=e.dataTransfer.files[0];status('Ready: '+chosen.name)};
document.getElementById('file').onchange=e=>{chosen=e.target.files[0];status('Ready: '+chosen.name)};
function status(m){document.getElementById('status').innerHTML=m}
document.getElementById('go').onclick=async()=>{
 if(!chosen)return status('Choose a song first.');
 if(!document.getElementById('rights').checked)return status('Please attest rights first.');
 status('Creating job…');
 const job=await (await fetch('/jobs',{method:'POST',headers:{'Content-Type':'application/json'},
  body:JSON.stringify({title:document.getElementById('title').value||chosen.name,
   lyrics:document.getElementById('lyrics').value,
   privacy:document.getElementById('privacy').value,rights_attested:true})})).json();
 status('Uploading…');
 await fetch(job.upload_url+'?filename='+encodeURIComponent(chosen.name),{method:'PUT',body:chosen});
 const poll=setInterval(async()=>{
  const s=await (await fetch(job.status_url)).json();
  status('Status: '+s.status+(s.error?' — '+s.error:''));
  if(s.status==='done'){clearInterval(poll);
   status('Done! <a href="'+s.urls.page+'">Open your packet</a> · <a href="'+s.urls.llms+'">Give this to your AI</a>');}
  if(s.status==='failed')clearInterval(poll);},2000);};
</script></body></html>"""


def _service_meta(packet_dir):
    path = packet_dir / "service.json"
    if path.exists():
        try:
            return json.loads(path.read_text())
        except Exception:
            return {}
    return {"privacy": "unlisted"}


def _authorized(handler, packet_dir, query):
    meta = _service_meta(packet_dir)
    if meta.get("privacy") != "private":
        return True
    key = handler.headers.get("X-Packet-Key") or query.get("key", [None])[0]
    token = os.environ.get("SONGSENSE_TOKEN")
    return bool(key and meta.get("packet_key") and secrets.compare_digest(key, meta["packet_key"])) or \
        bool(token and handler.headers.get("X-SongSense-Token") == token)


def _packet_urls(base, packet_id):
    return {
        "page": f"{base}/p/{packet_id}",
        "llms": f"{base}/p/{packet_id}/llms.txt",
        "manifest": f"{base}/packets/{packet_id}/manifest.json",
        "postcard": f"{base}/packets/{packet_id}/postcard.md",
        "report": f"{base}/packets/{packet_id}/report.md",
        "polyphonic_midi": f"{base}/packets/{packet_id}/symbolic/polyphonic_notes.mid",
        "lyrics": f"{base}/packets/{packet_id}/lyrics.txt",
        "affect": f"{base}/packets/{packet_id}/affect_timeline.csv",
        "microtiming": f"{base}/packets/{packet_id}/microtiming_onsets.csv",
        "pitch_contour": f"{base}/packets/{packet_id}/pitch_contour.csv",
        "stems": {n: f"{base}/packets/{packet_id}/stems/{n}.flac"
                  for n in ["vocals", "drums", "bass", "other", "residual"]},
    }


def _run_job(job_id, audio_path, title, lyrics_text, privacy):
    job = JOBS[job_id]
    try:
        job["status"] = "analyzing"
        packet_id = packet_id_for(audio_path)
        out_dir = STORE / packet_id
        lyrics_path = None
        if lyrics_text.strip():
            lyrics_path = audio_path.with_suffix(".lyrics.txt")
            lyrics_path.write_text(lyrics_text, encoding="utf-8")
        summary = analyze_song(audio_path, title=title, out_dir=out_dir,
                               lyrics_path=lyrics_path)
        packet_key = secrets.token_urlsafe(24) if privacy == "private" else None
        (out_dir / "service.json").write_text(json.dumps({
            "packet_id": packet_id, "title": title, "privacy": privacy,
            "packet_key": packet_key, "rights_attested": True,
            "created_at": time.time(), "tagline": TAGLINE}, indent=2))
        job.update({"status": "done", "packet_id": packet_id,
                    "summary": summary, "packet_key": packet_key})
    except Exception as exc:
        job.update({"status": "failed", "error": str(exc)[-1000:]})
    finally:
        audio_path.unlink(missing_ok=True)



class Handler(BaseHTTPRequestHandler):
    def _json(self, code, payload):
        body = json.dumps(payload, indent=2).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _html(self, code, text):
        body = text.encode()
        self.send_response(code)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _base(self):
        return f"http://{self.headers.get('Host', '127.0.0.1')}"

    def do_GET(self):
        parsed = urlparse(self.path)
        query = parse_qs(parsed.query)
        parts = [unquote(p) for p in parsed.path.split("/") if p]
        if not parts:
            return self._html(200, UPLOAD_PAGE)
        if parts == ["health"]:
            return self._json(200, {"service": "omnius-songsense",
                                    "tagline": TAGLINE,
                                    "format_version": FORMAT_VERSION,
                                    "packets": len([d for d in STORE.iterdir() if d.is_dir()]) if STORE.exists() else 0})
        if parts == [".well-known", "songsense.json"]:
            return self._json(200, {
                "service": "omnius-songsense", "tagline": TAGLINE,
                "format_version": FORMAT_VERSION,
                "profiles": PROFILES,
                "negotiation": {
                    "link": "/p/<packet_id>?profile=text_only",
                    "senses": "/p/<packet_id>?senses=text,vision&context=32000",
                    "handshake": "POST /p/<packet_id>/negotiate {name?, senses[], context_tokens?, formats[]}",
                    "headers": ["X-SongSense-Profile", "X-SongSense-Senses",
                                "X-SongSense-Context-Tokens"],
                    "identity_required": False,
                    "principle": "Announce capabilities, not identity.",
                },
                "machine_native": ["packet.json", "events.jsonl",
                                   "packet.schema.json"],
            })
        if parts == ["capabilities"]:
            return self._json(200, {
                "tagline": TAGLINE, "format_version": FORMAT_VERSION,
                "profiles": ["low_context", "text_only", "vision", "audio_native",
                             "symbolic_music", "embodied_haptic", "numeric_ml",
                             "deep_research"],
                "integrations": INTEGRATIONS,
                "endpoints": ["GET /", "GET /health", "GET /capabilities",
                              "POST /jobs", "PUT /jobs/<id>/audio", "GET /jobs/<id>",
                              "POST /analyze?title=...", "GET /p/<id>",
                              "GET /p/<id>/llms.txt", "GET /packets/<id>/<file>",
                              "DELETE /packets/<id>"],
            })
        if len(parts) == 2 and parts[0] == "jobs":
            job = JOBS.get(parts[1])
            if not job:
                return self._json(404, {"error": "unknown job"})
            out = {"job_id": parts[1], "status": job["status"]}
            if job.get("error"):
                out["error"] = job["error"]
            if job["status"] == "done":
                out["packet_id"] = job["packet_id"]
                out["urls"] = _packet_urls(self._base(), job["packet_id"])
                if job.get("packet_key"):
                    out["packet_key"] = job["packet_key"]
            return self._json(200, out)
        if len(parts) >= 2 and parts[0] == "p":
            packet_id = parts[1]
            packet_dir = STORE / packet_id
            if not packet_dir.is_dir():
                return self._json(404, {"error": "unknown packet"})
            if not _authorized(self, packet_dir, query):
                return self._json(403, {"error": "private packet; key required"})
            urls = _packet_urls(self._base(), packet_id)
            wants_plan = (
                len(parts) == 2 and (
                    "profile" in query or "senses" in query
                    or query.get("format", [""])[0] == "json"
                    or self.headers.get("X-SongSense-Profile")
                    or self.headers.get("X-SongSense-Senses")))
            if wants_plan:
                manifest = json.loads((packet_dir / "capability_manifest.json").read_text())
                senses = (query.get("senses", [""])[0]
                          or self.headers.get("X-SongSense-Senses", ""))
                return self._json(200, rendering_plan(
                    manifest, self._base(), packet_id,
                    senses=[x for x in senses.split(",") if x],
                    context_tokens=(query.get("context", [None])[0]
                                    or self.headers.get("X-SongSense-Context-Tokens")),
                    profile=(query.get("profile", [None])[0]
                             or self.headers.get("X-SongSense-Profile")),
                    user_agent=self.headers.get("User-Agent"),
                    consumer_name=self.headers.get("X-SongSense-Consumer")))
            if len(parts) == 3 and parts[2] == "llms.txt":
                manifest = json.loads((packet_dir / "capability_manifest.json").read_text())
                lines = [f"# SongSense packet — {manifest['title']}", f"*{TAGLINE}*", "",
                         "Choose the rendering for your senses:", ""]
                for name, profile in manifest["profiles"].items():
                    lines.append(f"## {name} — {profile['consumer']}")
                    lines.append(profile["experience"])
                    for f in profile["files"]:
                        lines.append(f"- {self._base()}/packets/{packet_id}/{f}")
                    lines.append("")
                body = "\n".join(lines).encode()
                self.send_response(200)
                self.send_header("Content-Type", "text/plain; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                return
            postcard = (packet_dir / "postcard.md").read_text() if (packet_dir / "postcard.md").exists() else ""
            lyrics = (packet_dir / "lyrics.txt").read_text() if (packet_dir / "lyrics.txt").exists() else "(no timed lyrics)"
            stem_players = "".join(
                f'<p>{n}<br><audio controls src="/packets/{packet_id}/stems/{n}.flac"></audio></p>'
                for n in ["vocals", "drums", "bass", "other"]
                if (packet_dir / "stems" / f"{n}.flac").exists())
            links = "".join(f'<li><a href="{html.escape(u)}">{html.escape(k)}</a></li>'
                            for k, u in urls.items() if isinstance(u, str))
            return self._html(200, f"""<!doctype html><html><head><meta charset="utf-8">
<title>SongSense packet</title><style>body{{font-family:system-ui;background:#111827;
color:#f9fafb;max-width:820px;margin:2rem auto;padding:0 1rem}}a{{color:#fbbf24}}
pre{{white-space:pre-wrap;background:#1f2937;padding:1rem;border-radius:12px}}
img{{max-width:100%}}</style></head><body>
<h1>✦ SongSense packet</h1><p><em>{TAGLINE}</em></p>
<pre>{html.escape(postcard)}</pre>
<img src="/packets/{packet_id}/overview.png" alt="Visual score">
<h2>Stems</h2>{stem_players}
<h2>Timed lyrics</h2><pre>{html.escape(lyrics)}</pre>
<h2>Give this to your AI</h2><ul>{links}</ul>
</body></html>""")
        if len(parts) >= 3 and parts[0] == "packets":
            packet_id, rel = parts[1], "/".join(parts[2:])
            packet_dir = STORE / packet_id
            if not packet_dir.is_dir():
                return self._json(404, {"error": "unknown packet"})
            if not _authorized(self, packet_dir, query):
                return self._json(403, {"error": "private packet; key required"})
            if rel == "service.json":
                return self._json(403, {"error": "service metadata is not public"})
            target = (packet_dir / rel).resolve()
            if packet_dir.resolve() not in target.parents and target != packet_dir.resolve():
                return self._json(403, {"error": "outside packet"})
            if rel == "manifest.json":
                target = packet_dir / "capability_manifest.json"
            if not target.is_file():
                return self._json(404, {"error": f"no such packet file: {rel}"})
            data = target.read_bytes()
            self.send_response(200)
            self.send_header("Content-Type",
                             mimetypes.guess_type(target.name)[0] or "application/octet-stream")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
            return
        return self._json(404, {"error": "unknown route",
                                "routes": ["/health", "/capabilities",
                                           "/analyze", "/packets/<id>/<file>"]})

    def do_POST(self):
        parsed = urlparse(self.path)
        length = int(self.headers.get("Content-Length") or 0)
        parts = [unquote(p) for p in parsed.path.split("/") if p]
        if len(parts) == 3 and parts[0] == "p" and parts[2] == "negotiate":
            packet_id = parts[1]
            packet_dir = STORE / packet_id
            if not packet_dir.is_dir():
                return self._json(404, {"error": "unknown packet"})
            query = parse_qs(parsed.query)
            if not _authorized(self, packet_dir, query):
                return self._json(403, {"error": "private packet; key required"})
            try:
                card = json.loads(self.rfile.read(length) or b"{}")
            except Exception:
                return self._json(400, {"error": "consumer card JSON required"})
            manifest = json.loads((packet_dir / "capability_manifest.json").read_text())
            return self._json(200, rendering_plan(
                manifest, self._base(), packet_id,
                senses=card.get("senses") or card.get("modalities"),
                context_tokens=card.get("context_tokens"),
                profile=card.get("profile"),
                user_agent=self.headers.get("User-Agent"),
                consumer_name=card.get("name")))
        if parsed.path == "/jobs":
            try:
                payload = json.loads(self.rfile.read(length) or b"{}")
            except Exception:
                return self._json(400, {"error": "JSON body required"})
            if not payload.get("rights_attested"):
                return self._json(400, {"error": "rights_attested must be true"})
            privacy = payload.get("privacy", "unlisted")
            if privacy not in ("public", "unlisted", "private"):
                return self._json(400, {"error": "privacy must be public|unlisted|private"})
            job_id = secrets.token_urlsafe(12)
            with LOCK:
                JOBS[job_id] = {"status": "awaiting_upload",
                                "title": payload.get("title") or "Untitled",
                                "lyrics": payload.get("lyrics") or "",
                                "privacy": privacy}
            return self._json(201, {"job_id": job_id,
                                    "upload_url": f"/jobs/{job_id}/audio",
                                    "status_url": f"/jobs/{job_id}"})
        if parsed.path != "/analyze":
            return self._json(404, {"error": "unknown route"})
        if length <= 0 or length > 200 * 1024 * 1024:
            return self._json(413, {"error": "audio body required, max 200 MB"})
        title = parse_qs(parsed.query).get("title", ["Untitled"])[0]
        suffix = Path(parse_qs(parsed.query).get("filename", ["song.mp3"])[0]).suffix or ".mp3"
        audio = self.rfile.read(length)
        STORE.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(suffix=suffix, delete=False) as fh:
            fh.write(audio)
            tmp = Path(fh.name)
        try:
            packet_id = packet_id_for(tmp)
            out_dir = STORE / packet_id
            summary = analyze_song(tmp, title=title, out_dir=out_dir)
        except Exception as exc:
            return self._json(500, {"error": str(exc)[-1000:]})
        finally:
            tmp.unlink(missing_ok=True)
        summary["urls"] = _packet_urls(self._base(), packet_id)
        return self._json(200, summary)

    def do_PUT(self):
        parsed = urlparse(self.path)
        parts = [unquote(p) for p in parsed.path.split("/") if p]
        if len(parts) != 3 or parts[0] != "jobs" or parts[2] != "audio":
            return self._json(404, {"error": "unknown route"})
        job = JOBS.get(parts[1])
        if not job:
            return self._json(404, {"error": "unknown job"})
        length = int(self.headers.get("Content-Length") or 0)
        if length <= 0 or length > 200 * 1024 * 1024:
            return self._json(413, {"error": "audio body required, max 200 MB"})
        suffix = Path(parse_qs(parsed.query).get("filename", ["song.mp3"])[0]).suffix or ".mp3"
        STORE.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(suffix=suffix, delete=False) as fh:
            fh.write(self.rfile.read(length))
            tmp = Path(fh.name)
        job["status"] = "queued"
        threading.Thread(target=_run_job,
                         args=(parts[1], tmp, job["title"], job["lyrics"],
                               job["privacy"]), daemon=True).start()
        return self._json(202, {"job_id": parts[1], "status": "queued",
                                "status_url": f"/jobs/{parts[1]}"})

    def do_DELETE(self):
        parsed = urlparse(self.path)
        query = parse_qs(parsed.query)
        parts = [unquote(p) for p in parsed.path.split("/") if p]
        if len(parts) != 2 or parts[0] != "packets":
            return self._json(404, {"error": "unknown route"})
        packet_dir = STORE / parts[1]
        if not packet_dir.is_dir():
            return self._json(404, {"error": "unknown packet"})
        meta = _service_meta(packet_dir)
        key = self.headers.get("X-Packet-Key") or query.get("key", [None])[0]
        token = os.environ.get("SONGSENSE_TOKEN")
        allowed = bool(token and self.headers.get("X-SongSense-Token") == token) or \
            bool(key and meta.get("packet_key") and secrets.compare_digest(key, meta["packet_key"]))
        if not allowed:
            return self._json(403, {"error": "packet key or service token required"})
        shutil.rmtree(packet_dir)
        return self._json(200, {"deleted": parts[1]})

    def log_message(self, *args):
        pass


def main():
    ap = argparse.ArgumentParser(description="Omnius SongSense drop-a-song service")
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=8791)
    args = ap.parse_args()
    STORE.mkdir(parents=True, exist_ok=True)
    print(f"Omnius SongSense listening on http://{args.host}:{args.port}")
    print(TAGLINE)
    ThreadingHTTPServer((args.host, args.port), Handler).serve_forever()


if __name__ == "__main__":
    main()
