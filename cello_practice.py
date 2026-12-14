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
import re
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
    "musescorePath": "",  # optional: a specific MuseScore executable to use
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


def _version_of(cmd: list[str]) -> tuple[int, ...]:
    """Ask a MuseScore executable for its version, e.g. (4, 4, 2). () if unknown."""
    try:
        r = subprocess.run(cmd + ["--version"], capture_output=True, timeout=60,
                           stdin=subprocess.DEVNULL)
        text = (r.stdout + b"\n" + r.stderr).decode(errors="replace")
    except (OSError, subprocess.SubprocessError):
        return ()
    for line in text.splitlines():
        if "musescore" in line.lower():
            m = re.search(r"(\d+)\.(\d+)(?:\.(\d+))?", line)
            if m:
                return tuple(int(x) for x in m.groups() if x is not None)
    return ()


def _musescore_candidates() -> list[list[str]]:
    """Every MuseScore installation we can find, as a command to run."""
    cmds: list[list[str]] = []
    names = ("mscore4portable", "mscore4", "musescore4", "MuseScore4", "MuseScoreStudio",
             "mscore", "musescore", "mscore3portable", "mscore3", "musescore3", "MuseScore3")
    for name in names:
        found = shutil.which(name)
        if found:
            cmds.append([found])
    system = platform.system()
    paths: list[str] = []
    if system == "Darwin":
        paths = ["/Applications/MuseScore 4.app/Contents/MacOS/mscore",
                 "/Applications/MuseScore Studio 4.app/Contents/MacOS/mscore",
                 "/Applications/MuseScore 3.app/Contents/MacOS/mscore"]
    elif system == "Windows":
        for base in (os.environ.get("ProgramFiles", r"C:\Program Files"),
                     os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")):
            paths += [os.path.join(base, "MuseScore 4", "bin", "MuseScore4.exe"),
                      os.path.join(base, "MuseScore Studio 4", "bin", "MuseScore4.exe"),
                      os.path.join(base, "MuseScore 3", "bin", "MuseScore3.exe")]
    else:
        paths.append("/snap/bin/musescore")
        # AppImages people usually keep in one of these folders
        home = Path.home()
        for folder in (home / "Applications", home / "Downloads", home / "Apps", home / "apps",
                       home / ".local" / "bin", home / "bin", Path("/opt")):
            if folder.is_dir():
                for f in sorted(folder.glob("*")):
                    if f.is_file() and "musescore" in f.name.lower() and f.name.lower().endswith(".appimage"):
                        paths.append(str(f))
    for c in paths:
        if Path(c).exists():
            cmds.append([c])
    # Flatpak
    if shutil.which("flatpak"):
        try:
            r = subprocess.run(["flatpak", "info", "org.musescore.MuseScore"],
                               capture_output=True, timeout=20)
            if r.returncode == 0:
                cmds.append(["flatpak", "run", "org.musescore.MuseScore"])
        except (OSError, subprocess.SubprocessError):
            pass
    # de-duplicate (e.g. a symlink on PATH pointing at the same binary)
    seen, unique = set(), []
    for c in cmds:
        key = tuple(os.path.realpath(c[0]) if len(c) == 1 else c)
        if key not in seen:
            seen.add(key)
            unique.append(c)
    return unique


_musescore_cache: dict | None = None
_musescore_lock = threading.Lock()


def find_musescore() -> dict | None:
    """The MuseScore to use: {cmd, version, label}. The newest one installed wins,
    unless one was chosen explicitly with --musescore or MUSESCORE_PATH."""
    global _musescore_cache
    with _musescore_lock:
        if _musescore_cache is not None:
            return _musescore_cache or None
        explicit = os.environ.get("MUSESCORE_PATH") or load_state().get("musescorePath")
        if explicit and Path(explicit).expanduser().exists():
            cmds = [[str(Path(explicit).expanduser())]]
        else:
            cmds = _musescore_candidates()
        best = None
        for cmd in cmds:
            v = _version_of(cmd)
            if not v:  # unknown version: guess from the name
                v = (4,) if "4" in Path(cmd[-1]).name else (0,)
            if best is None or v > best["version"]:
                best = {"cmd": cmd, "version": v}
        if best:
            best["label"] = " ".join(best["cmd"]) + (
                f" (version {'.'.join(map(str, best['version']))})" if best["version"] > (0,) else "")
        _musescore_cache = best or {}
        return best


def open_in_musescore(path: Path) -> str:
    """Open a score in MuseScore (or the OS default app for the file)."""
    ms = find_musescore() if path.suffix.lower() in MUSESCORE_EXTENSIONS | {".musicxml", ".mxl"} else None
    if ms:
        subprocess.Popen(ms["cmd"] + [str(path)], stdout=subprocess.DEVNULL,
                         stderr=subprocess.DEVNULL, start_new_session=True)
        return "MuseScore " + ".".join(map(str, ms["version"])) if ms["version"] > (0,) else "MuseScore"
    system = platform.system()
    if system == "Linux" and not shutil.which("xdg-open"):
        raise FileNotFoundError("Couldn't find MuseScore or another app to open this file. "
                                "Install MuseScore or start the app with --musescore /path/to/mscore.")
    if system == "Darwin":
        subprocess.Popen(["open", str(path)])
    elif system == "Windows":
        os.startfile(str(path))  # type: ignore[attr-defined]
    else:
        subprocess.Popen(["xdg-open", str(path)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    return "default app"


def _clean_output(raw: bytes) -> str:
    """MuseScore prints a lot of Qt warnings; keep only the useful lines."""
    text = re.sub(r"<[^>]+>", "", raw.decode(errors="replace"))
    lines = [ln.strip() for ln in text.splitlines()
             if ln.strip() and not re.match(r"^(W|D|I|Debug|Warning):|QSocketNotifier|qt\.", ln.strip())]
    return " ".join(lines)[-500:]


def pdf_preview(path: Path) -> Path:
    """Convert a score to PDF with the MuseScore command line (cached)."""
    ms = find_musescore()
    if not ms:
        raise FileNotFoundError("MuseScore was not found, so an in-app preview is unavailable. "
                                "Start the app with --musescore /path/to/mscore, or use 'Open in MuseScore'.")
    stat = path.stat()
    key = hashlib.sha1(f"{path}|{stat.st_mtime}|{stat.st_size}".encode()).hexdigest()
    out = CACHE_DIR / f"{key}.pdf"
    if not out.exists():
        CACHE_DIR.mkdir(parents=True, exist_ok=True)
        result = subprocess.run(ms["cmd"] + ["-o", str(out), str(path)],
                                capture_output=True, timeout=180, stdin=subprocess.DEVNULL)
        if not out.exists():
            detail = _clean_output(result.stdout + b"\n" + result.stderr)
            if "newer version" in detail.lower():
                raise RuntimeError(
                    f"This score was saved with a newer MuseScore than the one this app is using: "
                    f"{ms['label']}. Install the current MuseScore from musescore.org, or start the app "
                    f"with --musescore pointing at your newer MuseScore (e.g. its AppImage).")
            raise RuntimeError(f"MuseScore ({ms['label']}) could not convert this file: {detail}")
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
                ms = find_musescore()
                state["musescoreFound"] = ms is not None
                state["musescoreLabel"] = ms["label"] if ms else None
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
    parser.add_argument("--musescore", help="path to the MuseScore executable to use (remembered); "
                        "by default the newest installed MuseScore is used")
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

    if args.musescore is not None:
        m = Path(args.musescore).expanduser()
        if args.musescore and not m.exists():
            sys.exit(f"MuseScore not found at: {m}")
        update_state({"musescorePath": str(m.resolve()) if args.musescore else ""})

    server = make_server(args.port)
    # "localhost" (not 127.0.0.1) so YouTube accepts the embedded player's origin.
    url = f"http://localhost:{args.port}"
    print(f"Cello Practice running at {url}  (Ctrl+C to stop)")
    print(f"Scores folder: {load_state().get('scoresDir') or '(not set - choose one in the app)'}")
    print("Looking for MuseScore…", end=" ", flush=True)
    ms = find_musescore()
    print(f"using {ms['label']}" if ms else "not found (files will open in your default app)")
    if not args.no_browser:
        threading.Timer(0.5, lambda: webbrowser.open(url)).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nBye - happy practising!")


if __name__ == "__main__":
    main()
