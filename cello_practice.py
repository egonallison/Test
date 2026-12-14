#!/usr/bin/env python3
"""Cello Practice: a small local web app for practising from MuseScore files
and YouTube playlists.

Run:  python3 cello_practice.py --scores ~/Documents/MuseScore4/Scores
Then open http://localhost:8765 (it opens automatically).

Only the Python standard library is used. Settings and your progress
(last position in each YouTube playlist, recently practised scores) are
stored in ~/.cello-practice/state.json.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import mimetypes
import os
import platform
import shutil
import subprocess
import sys
import threading
import time
import webbrowser
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

APP_DIR = Path(__file__).resolve().parent
STATIC_DIR = APP_DIR / "static"
DATA_DIR = Path(os.environ.get("CELLO_PRACTICE_HOME", Path.home() / ".cello-practice"))
STATE_FILE = DATA_DIR / "state.json"
CACHE_DIR = DATA_DIR / "cache"

SCORE_EXTENSIONS = {".mscz", ".mscx", ".musicxml", ".mxl", ".xml", ".pdf"}
MUSESCORE_EXTENSIONS = {".mscz", ".mscx"}

DEFAULT_STATE = {
    "scoresDir": "",
    "playlists": [],      # [{id, name, listId, index, videoId, time, updatedAt}]
    "activePlaylist": None,
    "scoreHistory": {},   # relative path -> {lastOpened, count}
}

_state_lock = threading.Lock()


# ---------------------------------------------------------------- state ----

def load_state() -> dict:
    state = json.loads(json.dumps(DEFAULT_STATE))
    try:
        with open(STATE_FILE, encoding="utf-8") as f:
            saved = json.load(f)
        if isinstance(saved, dict):
            state.update({k: v for k, v in saved.items() if k in DEFAULT_STATE})
    except (FileNotFoundError, json.JSONDecodeError):
        pass
    return state


def save_state(state: dict) -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    tmp = STATE_FILE.with_suffix(".tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(state, f, indent=2)
    os.replace(tmp, STATE_FILE)  # atomic, so a crash never corrupts progress


def update_state(changes: dict) -> dict:
    with _state_lock:
        state = load_state()
        for key, value in changes.items():
            if key in DEFAULT_STATE:
                state[key] = value
        save_state(state)
        return state


# --------------------------------------------------------------- scores ----

def scores_root() -> Path | None:
    d = load_state().get("scoresDir")
    if not d:
        return None
    p = Path(d).expanduser()
    return p if p.is_dir() else None


def resolve_score(rel: str) -> Path:
    """Map a relative path from the browser to a file inside the scores dir."""
    root = scores_root()
    if root is None:
        raise PermissionError("No scores folder configured")
    root = root.resolve()
    target = (root / rel).resolve()
    if root not in target.parents or not target.is_file():
        raise PermissionError("File is not inside the scores folder")
    return target


def list_scores() -> list[dict]:
    root = scores_root()
    if root is None:
        return []
    history = load_state().get("scoreHistory", {})
    items = []
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = sorted(d for d in dirnames if not d.startswith("."))
        for name in sorted(filenames, key=str.lower):
            if name.startswith("."):
                continue
            ext = os.path.splitext(name)[1].lower()
            if ext not in SCORE_EXTENSIONS:
                continue
            full = Path(dirpath) / name
            rel = full.relative_to(root).as_posix()
            folder = os.path.dirname(rel)
            items.append({
                "path": rel,
                "name": os.path.splitext(name)[0],
                "folder": folder,
                "ext": ext,
                "modified": full.stat().st_mtime,
                "history": history.get(rel),
            })
    return items


def find_musescore() -> str | None:
    """Locate a MuseScore executable (used for opening and PDF previews)."""
    override = os.environ.get("MUSESCORE_PATH")
    if override and Path(override).exists():
        return override
    for name in ("mscore4portable", "mscore", "musescore4", "musescore", "mscore3", "MuseScore4", "MuseScore3"):
        found = shutil.which(name)
        if found:
            return found
    candidates = []
    system = platform.system()
    if system == "Darwin":
        candidates = [
            "/Applications/MuseScore 4.app/Contents/MacOS/mscore",
            "/Applications/MuseScore 3.app/Contents/MacOS/mscore",
        ]
    elif system == "Windows":
        for base in (os.environ.get("ProgramFiles", r"C:\Program Files"),
                     os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")):
            candidates += [
                os.path.join(base, "MuseScore 4", "bin", "MuseScore4.exe"),
                os.path.join(base, "MuseScore 3", "bin", "MuseScore3.exe"),
            ]
    for c in candidates:
        if Path(c).exists():
            return c
    return None


def open_in_musescore(path: Path) -> str:
    """Open a score in MuseScore (or the OS default app for the file)."""
    exe = find_musescore() if path.suffix.lower() in MUSESCORE_EXTENSIONS else None
    if exe:
        subprocess.Popen([exe, str(path)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return "MuseScore"
    system = platform.system()
    if system == "Linux" and not shutil.which("xdg-open"):
        raise FileNotFoundError("Couldn't find MuseScore or another app to open this file. "
                                "Install MuseScore or set MUSESCORE_PATH.")
    if system == "Darwin":
        subprocess.Popen(["open", str(path)])
    elif system == "Windows":
        os.startfile(str(path))  # type: ignore[attr-defined]
    else:
        subprocess.Popen(["xdg-open", str(path)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    return "default app"


def pdf_preview(path: Path) -> Path:
    """Convert a MuseScore file to PDF with the MuseScore CLI (cached)."""
    exe = find_musescore()
    if not exe:
        raise FileNotFoundError("MuseScore was not found, so an in-app preview is unavailable. "
                                "Set MUSESCORE_PATH or use 'Open in MuseScore'.")
    stat = path.stat()
    key = hashlib.sha1(f"{path}|{stat.st_mtime}|{stat.st_size}".encode()).hexdigest()
    out = CACHE_DIR / f"{key}.pdf"
    if not out.exists():
        CACHE_DIR.mkdir(parents=True, exist_ok=True)
        result = subprocess.run([exe, "-o", str(out), str(path)],
                                capture_output=True, timeout=180)
        if not out.exists():
            raise RuntimeError("MuseScore could not convert this file: "
                               + result.stderr.decode(errors="replace")[-400:])
    return out


def record_opened(rel: str) -> None:
    with _state_lock:
        state = load_state()
        h = state.setdefault("scoreHistory", {})
        entry = h.get(rel) or {"count": 0}
        entry["count"] = entry.get("count", 0) + 1
        entry["lastOpened"] = time.time()
        h[rel] = entry
        save_state(state)


# --------------------------------------------------------------- server ----

class Handler(BaseHTTPRequestHandler):
    server_version = "CelloPractice/1.0"

    def log_message(self, fmt, *args):  # keep the console quiet
        if os.environ.get("CELLO_PRACTICE_DEBUG"):
            super().log_message(fmt, *args)

    # helpers
    def _json(self, data, status=HTTPStatus.OK):
        body = json.dumps(data).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _error(self, message, status=HTTPStatus.BAD_REQUEST):
        self._json({"error": message}, status)

    def _file(self, path: Path, content_type: str | None = None):
        ctype = content_type or mimetypes.guess_type(str(path))[0] or "application/octet-stream"
        data = path.read_bytes()
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-cache")
        self.end_headers()
        self.wfile.write(data)

    def _body(self) -> dict:
        length = int(self.headers.get("Content-Length") or 0)
        if not length:
            return {}
        data = json.loads(self.rfile.read(length) or b"{}")
        return data if isinstance(data, dict) else {}

    def _same_origin(self) -> bool:
        """Reject cross-site requests so other websites can't drive this server."""
        origin = self.headers.get("Origin")
        if not origin:
            return True
        return urlparse(origin).netloc == self.headers.get("Host")

    # routes
    def do_GET(self):
        url = urlparse(self.path)
        q = parse_qs(url.query)
        try:
            if url.path in ("/", "/index.html"):
                return self._file(STATIC_DIR / "index.html", "text/html; charset=utf-8")
            if url.path.startswith("/static/"):
                target = (STATIC_DIR / url.path[len("/static/"):]).resolve()
                if STATIC_DIR.resolve() not in target.parents or not target.is_file():
                    return self._error("Not found", HTTPStatus.NOT_FOUND)
                return self._file(target)
            if url.path == "/api/state":
                state = load_state()
                state["musescoreFound"] = find_musescore() is not None
                state["scoresDirValid"] = scores_root() is not None
                return self._json(state)
            if url.path == "/api/scores":
                return self._json({"scores": list_scores()})
            if url.path == "/api/score-file":
                path = resolve_score(q.get("path", [""])[0])
                ctype = None
                if path.suffix.lower() in (".musicxml", ".xml"):
                    ctype = "application/xml"
                return self._file(path, ctype)
            if url.path == "/api/preview":
                path = resolve_score(q.get("path", [""])[0])
                if path.suffix.lower() == ".pdf":
                    return self._file(path, "application/pdf")
                return self._file(pdf_preview(path), "application/pdf")
            return self._error("Not found", HTTPStatus.NOT_FOUND)
        except PermissionError as e:
            self._error(str(e), HTTPStatus.FORBIDDEN)
        except FileNotFoundError as e:
            self._error(str(e), HTTPStatus.NOT_FOUND)
        except Exception as e:  # noqa: BLE001
            self._error(str(e), HTTPStatus.INTERNAL_SERVER_ERROR)

    def do_POST(self):
        if not self._same_origin():
            return self._error("Cross-origin request refused", HTTPStatus.FORBIDDEN)
        url = urlparse(self.path)
        try:
            body = self._body()
            if url.path == "/api/state":
                return self._json(update_state(body))
            if url.path == "/api/scores-dir":
                d = str(body.get("dir", "")).strip()
                p = Path(d).expanduser()
                if not p.is_dir():
                    return self._error(f"Folder not found: {d}")
                update_state({"scoresDir": str(p.resolve())})
                return self._json({"ok": True, "scoresDir": str(p.resolve())})
            if url.path == "/api/open":
                rel = str(body.get("path", ""))
                path = resolve_score(rel)
                app = open_in_musescore(path)
                record_opened(rel)
                return self._json({"ok": True, "openedWith": app})
            if url.path == "/api/opened":
                rel = str(body.get("path", ""))
                resolve_score(rel)
                record_opened(rel)
                return self._json({"ok": True})
            return self._error("Not found", HTTPStatus.NOT_FOUND)
        except PermissionError as e:
            self._error(str(e), HTTPStatus.FORBIDDEN)
        except (ValueError, json.JSONDecodeError) as e:
            self._error(str(e))
        except Exception as e:  # noqa: BLE001
            self._error(str(e), HTTPStatus.INTERNAL_SERVER_ERROR)


def make_server(port: int, host: str = "127.0.0.1") -> ThreadingHTTPServer:
    return ThreadingHTTPServer((host, port), Handler)


def main(argv=None):
    parser = argparse.ArgumentParser(description="Cello practice helper")
    parser.add_argument("--scores", help="folder containing your MuseScore files (remembered)")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--no-browser", action="store_true", help="don't open a browser window")
    args = parser.parse_args(argv)

    if args.scores:
        p = Path(args.scores).expanduser()
        if not p.is_dir():
            sys.exit(f"Scores folder not found: {p}")
        update_state({"scoresDir": str(p.resolve())})
    elif not load_state().get("scoresDir"):
        for guess in ("~/Documents/MuseScore4/Scores", "~/Documents/MuseScore3/Scores"):
            g = Path(guess).expanduser()
            if g.is_dir():
                update_state({"scoresDir": str(g)})
                break

    server = make_server(args.port)
    # "localhost" (not 127.0.0.1) so YouTube accepts the embedded player's origin.
    url = f"http://localhost:{args.port}"
    print(f"Cello Practice running at {url}  (Ctrl+C to stop)")
    print(f"Scores folder: {load_state().get('scoresDir') or '(not set - choose one in the app)'}")
    if not args.no_browser:
        threading.Timer(0.5, lambda: webbrowser.open(url)).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nBye - happy practising!")


if __name__ == "__main__":
    main()
