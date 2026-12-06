"""Feedroom local server with self-update.

Serves this folder at http://localhost:PORT (default 8791) and keeps it up to date:
every 5 minutes it checks GitHub and, if there's a newer version, resets to origin/main.
The page polls /version and reloads itself when it changes and nothing is open.
If this file itself changed, it exits with a restart flag and run.bat starts it again.
"""
import base64
import hashlib
import http.server
import json
import mimetypes
import os
import secrets
import subprocess
import threading
import time
import urllib.parse
import urllib.error
import urllib.request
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


# ---------------- Google Photos (Picker API) ----------------
# Reuses the Desktop OAuth client from Cutroom (same Google Cloud project, Picker API on).
G_SCOPE = "https://www.googleapis.com/auth/photospicker.mediaitems.readonly"
G_PICKER = "https://photospicker.googleapis.com/v1"
G_TOKEN = ROOT / ".google_token.json"
_g_pending = {}   # state -> PKCE verifier
_g_items = {}     # session id -> {item id -> item}


def g_client_file():
    for c in [os.environ.get("FEEDROOM_GOOGLE_CLIENT", ""), ROOT / "google_client.json", ROOT.parent / "cutroom" / "google_client.json"]:
        if c and Path(c).exists():
            return Path(c)
    return None


def g_client():
    d = json.loads(g_client_file().read_text())
    return d.get("installed") or d.get("web") or d


def http_json(url, data=None, headers=None, method=None):
    body = None
    h = dict(headers or {})
    if isinstance(data, dict) and h.get("Content-Type") == "application/json":
        body = json.dumps(data).encode()
    elif isinstance(data, dict):
        body = urllib.parse.urlencode(data).encode()
        h.setdefault("Content-Type", "application/x-www-form-urlencoded")
    req = urllib.request.Request(url, data=body, headers=h, method=method or ("POST" if body is not None else "GET"))
    with urllib.request.urlopen(req, timeout=60) as r:
        raw = r.read()
        return json.loads(raw) if raw else {}


def g_redirect():
    return f"http://127.0.0.1:{PORT}/api/google/callback"


def g_auth_url():
    c = g_client()
    verifier, state = secrets.token_urlsafe(64), secrets.token_urlsafe(16)
    _g_pending[state] = verifier
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    return "https://accounts.google.com/o/oauth2/v2/auth?" + urllib.parse.urlencode({
        "client_id": c["client_id"], "redirect_uri": g_redirect(), "response_type": "code", "scope": G_SCOPE,
        "access_type": "offline", "prompt": "consent", "state": state,
        "code_challenge": challenge, "code_challenge_method": "S256"})


def g_finish(code, state):
    verifier = _g_pending.pop(state, None)
    if not verifier:
        raise ValueError("Sign-in expired, try Connect again")
    c = g_client()
    tok = http_json("https://oauth2.googleapis.com/token", {"code": code, "client_id": c["client_id"],
        "client_secret": c.get("client_secret", ""), "redirect_uri": g_redirect(), "grant_type": "authorization_code",
        "code_verifier": verifier})
    tok["expires_at"] = time.time() + tok.get("expires_in", 3600) - 60
    G_TOKEN.write_text(json.dumps(tok))


def g_token():
    tok = json.loads(G_TOKEN.read_text())
    if time.time() > tok.get("expires_at", 0):
        c = g_client()
        try:
            new = http_json("https://oauth2.googleapis.com/token", {"client_id": c["client_id"],
                "client_secret": c.get("client_secret", ""), "refresh_token": tok["refresh_token"], "grant_type": "refresh_token"})
        except urllib.error.HTTPError as e:
            if e.code in (400, 401):
                G_TOKEN.unlink(missing_ok=True)
                raise PermissionError("Google sign-in expired; connect again")
            raise
        tok.update(access_token=new["access_token"], expires_at=time.time() + new.get("expires_in", 3600) - 60)
        G_TOKEN.write_text(json.dumps(tok))
    return tok["access_token"]


def g_h():
    return {"Authorization": f"Bearer {g_token()}"}


# ---------------- photo folders (iCloud for Windows, Pictures, ...) ----------------
LOCAL_CFG = ROOT / ".photo_folders.json"
PHOTO_EXT = {".jpg", ".jpeg", ".png", ".webp", ".gif", ".mp4", ".mov", ".m4v"}
_list_cache = {}


def default_folders():
    home = Path.home()
    c = [home / "Pictures" / "iCloud Photos" / "Photos", home / "Pictures" / "iCloud Photos", home / "iCloud Photos" / "Photos",
         home / "iCloudPhotos", home / "Pictures", home / "OneDrive" / "Pictures", home / "Downloads"]
    env = [Path(x) for x in os.environ.get("FEEDROOM_PHOTO_DIRS", "").split(os.pathsep) if x.strip()]
    return env + c


def photo_folders():
    extra = []
    if LOCAL_CFG.exists():
        try:
            extra = [Path(x) for x in json.loads(LOCAL_CFG.read_text())]
        except Exception:
            pass
    out, seen = [], set()
    for f in extra + default_folders():
        try:
            r = f.resolve()
        except Exception:
            continue
        if r.is_dir() and str(r).lower() not in seen:
            seen.add(str(r).lower())
            out.append(r)
    return out


def list_folder(folder: Path):
    hit = _list_cache.get(str(folder))
    if hit and time.time() - hit[0] < 60:
        return hit[1]
    items = []
    for dirpath, dirnames, files in os.walk(folder):
        dirnames[:] = [d for d in dirnames if not d.startswith(".")]
        for fn in files:
            ext = os.path.splitext(fn)[1].lower()
            if ext in PHOTO_EXT:
                fp = Path(dirpath) / fn
                try:
                    st = fp.stat()
                except OSError:
                    continue
                items.append({"rel": fp.relative_to(folder).as_posix(), "mtime": st.st_mtime, "size": st.st_size,
                              "video": ext in {".mp4", ".mov", ".m4v"}})
        if len(items) > 20000:
            break
    items.sort(key=lambda x: -x["mtime"])
    _list_cache[str(folder)] = (time.time(), items)
    return items


class Handler(http.server.SimpleHTTPRequestHandler):
    def __init__(self, *a, **kw):
        super().__init__(*a, directory=str(ROOT), **kw)

    # ---- helpers ----
    def _json(self, obj, code=200):
        body = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _redirect(self, url):
        self.send_response(302)
        self.send_header("Location", url)
        self.end_headers()

    def _host_ok(self):
        # only answer API calls addressed to this machine (blocks DNS-rebinding tricks)
        host = (self.headers.get("Host") or "").split(":")[0]
        return host in ("localhost", "127.0.0.1")

    def _stream(self, src, ctype, length=None):
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        if length:
            self.send_header("Content-Length", str(length))
        self.end_headers()
        while True:
            chunk = src.read(1 << 20)
            if not chunk:
                break
            self.wfile.write(chunk)

    def do_POST(self):
        u = urllib.parse.urlparse(self.path)
        if not u.path.startswith("/api/") or not self._host_ok():
            return self.send_error(404)
        n = int(self.headers.get("Content-Length") or 0)
        body = json.loads(self.rfile.read(n) or b"{}") if n else {}
        try:
            if u.path == "/api/google/disconnect":
                G_TOKEN.unlink(missing_ok=True)
                return self._json({"ok": True})
            if u.path == "/api/google/session":
                s = http_json(f"{G_PICKER}/sessions", {}, {**g_h(), "Content-Type": "application/json"}, "POST")
                return self._json({"id": s["id"], "pickerUri": s["pickerUri"].rstrip("/") + "/autoclose"})
            if u.path == "/api/local/folders":
                p = Path(str(body.get("path", "")).strip().strip('"'))
                if not p.is_dir():
                    return self._json({"error": "That folder doesn't exist"}, 400)
                cur = json.loads(LOCAL_CFG.read_text()) if LOCAL_CFG.exists() else []
                if str(p) not in cur:
                    cur.insert(0, str(p))
                LOCAL_CFG.write_text(json.dumps(cur))
                return self._json({"ok": True})
        except PermissionError as e:
            return self._json({"error": str(e), "reconnect": True}, 401)
        except Exception as e:
            return self._json({"error": str(e)}, 500)
        self.send_error(404)

    def _api_get(self, u):
        q = dict(urllib.parse.parse_qsl(u.query))
        if u.path == "/api/google/status":
            return self._json({"configured": bool(g_client_file()), "connected": G_TOKEN.exists()})
        if u.path == "/api/google/connect":
            if not g_client_file():
                return self._json({"error": "No google_client.json found (looked in this folder and ../cutroom)"}, 400)
            return self._redirect(g_auth_url())
        if u.path == "/api/google/callback":
            if q.get("error"):
                return self._redirect(f"http://localhost:{PORT}/?google=error")
            g_finish(q.get("code", ""), q.get("state", ""))
            return self._redirect(f"http://localhost:{PORT}/?google=connected")
        if u.path.startswith("/api/google/session/"):
            sid = u.path.rsplit("/", 1)[-1]
            s = http_json(f"{G_PICKER}/sessions/{urllib.parse.quote(sid)}", headers=g_h())
            if not s.get("mediaItemsSet"):
                return self._json({"ready": False})
            items, page = [], None
            while True:
                params = {"sessionId": sid, "pageSize": 100} | ({"pageToken": page} if page else {})
                d = http_json(f"{G_PICKER}/mediaItems?" + urllib.parse.urlencode(params), headers=g_h())
                items += d.get("mediaItems", [])
                page = d.get("nextPageToken")
                if not page:
                    break
            _g_items[sid] = {it["id"]: it for it in items}
            return self._json({"ready": True, "items": [{"id": it["id"], "mime": it.get("mediaFile", {}).get("mimeType", ""),
                "filename": it.get("mediaFile", {}).get("filename", ""), "createTime": it.get("createTime", "")} for it in items]})
        if u.path == "/api/google/file":
            it = _g_items.get(q.get("sid", ""), {}).get(q.get("id", ""))
            if not it:
                return self.send_error(404)
            mf = it.get("mediaFile", {})
            video = mf.get("mimeType", "").startswith("video/")
            req = urllib.request.Request(mf["baseUrl"] + ("=dv" if video else "=d"), headers=g_h())
            with urllib.request.urlopen(req, timeout=180) as r:
                return self._stream(r, mf.get("mimeType") or r.headers.get("Content-Type", "application/octet-stream"), r.headers.get("Content-Length"))
        if u.path == "/api/local/folders":
            return self._json({"folders": [{"i": i, "path": str(f), "name": f.name} for i, f in enumerate(photo_folders())]})
        if u.path in ("/api/local/list", "/api/local/file"):
            fs = photo_folders()
            i = int(q.get("folder", "0"))
            if not 0 <= i < len(fs):
                return self.send_error(404)
            folder = fs[i]
            if u.path == "/api/local/list":
                items = list_folder(folder)
                off, lim = int(q.get("offset", "0")), min(int(q.get("limit", "120")), 500)
                return self._json({"total": len(items), "items": items[off:off + lim], "path": str(folder)})
            fp = (folder / q.get("rel", "")).resolve()
            if folder not in fp.parents or not fp.is_file() or fp.suffix.lower() not in PHOTO_EXT:
                return self.send_error(404)
            with fp.open("rb") as f:
                return self._stream(f, mimetypes.guess_type(fp.name)[0] or "application/octet-stream", fp.stat().st_size)
        self.send_error(404)

    def do_GET(self):
        u = urllib.parse.urlparse(self.path)
        if u.path.startswith("/api/"):
            if not self._host_ok():
                return self.send_error(404)
            try:
                return self._api_get(u)
            except PermissionError as e:
                return self._json({"error": str(e), "reconnect": True}, 401)
            except urllib.error.HTTPError as e:
                return self._json({"error": f"Google said {e.code}: {e.read()[:300].decode(errors='replace')}"}, 502)
            except (BrokenPipeError, ConnectionResetError):
                return
            except Exception as e:
                return self._json({"error": str(e)}, 500)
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
