#!/usr/bin/env python3
"""One-command SongSense pipeline: analyze, then render universal views."""
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).parent

def main() -> int:
    if len(sys.argv) < 2:
        print("Usage: songsense.py <audio> [--title TITLE] [--out DIR]", file=sys.stderr)
        return 2
    # ember_listen prints JSON including the output directory; capture it.
    proc = subprocess.run([sys.executable, str(HERE / "ember_listen.py"), *sys.argv[1:]],
                          text=True, stdout=subprocess.PIPE)
    print(proc.stdout, end="")
    if proc.returncode != 0:
        return proc.returncode
    import json
    packet = json.loads(proc.stdout)["output"]
    return subprocess.run([sys.executable, str(HERE / "render_universal.py"), packet]).returncode

if __name__ == "__main__":
    raise SystemExit(main())
