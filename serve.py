"""Feedroom local server with self-update.

Serves this folder at http://localhost:PORT (default 8791) and keeps it up to date:
every 5 minutes it checks GitHub and, if there's a newer version, resets to origin/main.
The page polls /version and reloads itself when it changes and nothing is open.
If this file itself changed, it exits with a restart flag and run.bat starts it again.
"""
import hashlib
import http.server
import os
import subprocess
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent
PORT = int(os.environ.get("PORT", "8791"))
CHECK_EVERY = int(os.environ.get("FEEDROOM_CHECK_SECONDS", "300"))
NO_UPDATE = os.environ.get("FEEDROOM_NO_UPDATE") == "1"


def git(*args):
    return subprocess.run(["git", *args], cwd=ROOT, capture_output=True, text=True, timeout=60, check=True).stdout.strip()


def version():
    try:
        return git("rev-parse", "--short", "HEAD")
    except Exception:
        return hashlib.md5((ROOT / "index.html").read_bytes()).hexdigest()[:7]


def self_hash():
    return hashlib.md5(Path(__file__).read_bytes()).hexdigest()


def updater(server):
    if NO_UPDATE or not (ROOT / ".git").exists():
        return
    mine = self_hash()
    while True:
        time.sleep(CHECK_EVERY)
        try:
            git("fetch", "-q", "origin", "main")
            if git("rev-parse", "HEAD") == git("rev-parse", "origin/main"):
                continue
            git("reset", "-q", "--hard", "origin/main")
            print(f"Updated Feedroom to {version()}", flush=True)
            if self_hash() != mine:  # the server itself changed: let run.bat start the new one
                (ROOT / ".restart").write_text(str(time.time()))
                threading.Thread(target=server.shutdown, daemon=True).start()
                return
        except Exception as e:  # offline or git missing: try again later
            print(f"Update check failed: {e}", flush=True)


class Handler(http.server.SimpleHTTPRequestHandler):
    def __init__(self, *a, **kw):
        super().__init__(*a, directory=str(ROOT), **kw)

    def do_GET(self):
        if self.path.split("?")[0] == "/version":
            body = version().encode()
            self.send_response(200)
            self.send_header("Content-Type", "text/plain")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        if any(part.startswith(".") for part in self.path.split("?")[0].split("/")):
            self.send_error(404)  # never serve .git or other hidden files
            return
        super().do_GET()

    def end_headers(self):
        self.send_header("Cache-Control", "no-cache")
        super().end_headers()

    def log_message(self, *a):
        pass


if __name__ == "__main__":
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", PORT), Handler)
    threading.Thread(target=updater, args=(srv,), daemon=True).start()
    print(f"Feedroom {version()} running at http://localhost:{PORT}  (close this window to stop)", flush=True)
    srv.serve_forever()
