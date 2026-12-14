#!/usr/bin/env python3
"""Music Practice: a small local web app for practising one or more instruments
from MuseScore files, local videos and YouTube playlists, with practice time
tracked per instrument.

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

# Media the browser can usually play itself, with the type to serve it as.
MEDIA_TYPES = {
    ".mp4": "video/mp4", ".m4v": "video/mp4", ".mov": "video/mp4", ".webm": "video/webm",
    ".mkv": "video/webm", ".ogv": "video/ogg",
    ".mp3": "audio/mpeg", ".m4a": "audio/mp4", ".aac": "audio/aac", ".wav": "audio/wav",
    ".ogg": "audio/ogg", ".oga": "audio/ogg", ".opus": "audio/ogg", ".flac": "audio/flac",
}
# Listed too, but browsers can't play them: offered as "open in your video player".
OTHER_MEDIA = {".avi", ".wmv", ".flv", ".mpg", ".mpeg", ".3gp", ".vob", ".ts", ".wma"}
DEFAULT_VIDEO_DIRS = ("~/Videos/Cello Backtrack", "~/Videos/Cello Backtracks", "~/Videos")  # for old playlists

# Settings shared by every instrument.
GLOBAL_DEFAULTS = {
    "musescorePath": "",       # optional: a specific MuseScore executable to use
    "instruments": [],         # [{id, name}]
    "activeInstrument": None,
}
# Everything else belongs to one instrument: its folders, playlists and progress.
INSTRUMENT_DEFAULTS = {
    "scoresDir": "",
    "playlists": [],           # YouTube: [{id, name, listId, index, videoId, time, videos, updatedAt}]
    "activePlaylist": None,
    "scoreHistory": {},        # score path -> {lastOpened, count}
    "videosDir": "",
    "videoProgress": {},       # full video path -> {time, duration, finished, lastPlayed, count}
    "lastVideo": None,         # full path of the video played most recently
    "localPlaylists": [],      # [{id, name, items: [full paths], index, updatedAt}]
    "activeLocalPlaylist": None,
    "practiceLog": {},         # "YYYY-MM-DD" -> seconds practised that day
}
DEFAULT_STATE = {**GLOBAL_DEFAULTS, **INSTRUMENT_DEFAULTS}
FIRST_INSTRUMENT = "Cello"

_state_lock = threading.RLock()
# The instrument a request was made for. The page names it in every save, so a
# save sent while switching instruments (or from another open tab) still lands
# on the instrument it belongs to rather than whichever one is now active.
_target = threading.local()


def _inst_id(raw: dict) -> str:
    want = getattr(_target, "id", None)
    return want if isinstance(want, str) and want in raw["data"] else raw["activeInstrument"]


# ---------------------------------------------------------------- state ----
#
# state.json holds {"version": 2, global settings..., "data": {instrument id: {...}}}.
# load_state() returns a flat view: the global settings plus the *active*
# instrument's settings, so the rest of the program doesn't need to care
# which instrument is selected.

def _copy(value):
    return json.loads(json.dumps(value))


def _new_id(name: str, taken) -> str:
    base = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-") or "instrument"
    ident, n = base, 2
    while ident in taken:
        ident, n = f"{base}-{n}", n + 1
    return ident


def _read_raw() -> dict:
    try:
        with open(STATE_FILE, encoding="utf-8") as f:
            saved = json.load(f)
        if not isinstance(saved, dict):
            saved = {}
    except (FileNotFoundError, json.JSONDecodeError):
        saved = {}
    if saved.get("version") != 2:
        # Before instruments existed everything was one flat (cello) state: keep a
        # backup, then move it into the first instrument.
        if saved and STATE_FILE.exists():
            backup = STATE_FILE.with_name("state.before-instruments.json")
            if not backup.exists():
                shutil.copy(STATE_FILE, backup)
        first = {"id": _new_id(FIRST_INSTRUMENT, ()), "name": FIRST_INSTRUMENT}
        saved = {
            "version": 2,
            "musescorePath": saved.get("musescorePath", ""),
            "instruments": [first],
            "activeInstrument": first["id"],
            "data": {first["id"]: {k: saved[k] for k in INSTRUMENT_DEFAULTS if k in saved}},
        }
    saved.setdefault("data", {})
    if not saved.get("instruments"):
        first = {"id": _new_id(FIRST_INSTRUMENT, ()), "name": FIRST_INSTRUMENT}
        saved["instruments"] = [first]
    ids = [i["id"] for i in saved["instruments"]]
    if saved.get("activeInstrument") not in ids:
        saved["activeInstrument"] = ids[0]
    for i in ids:
        saved["data"].setdefault(i, {})
    return saved


def _write_raw(raw: dict) -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    tmp = STATE_FILE.with_suffix(".tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(raw, f, indent=2)
    os.replace(tmp, STATE_FILE)  # atomic, so a crash never corrupts progress


def load_state() -> dict:
    with _state_lock:
        raw = _read_raw()
        state = _copy(DEFAULT_STATE)
        for k in GLOBAL_DEFAULTS:
            if k in raw:
                state[k] = raw[k]
        for k, v in raw["data"][_inst_id(raw)].items():
            if k in INSTRUMENT_DEFAULTS:
                state[k] = v
        return state


def _apply(raw: dict, changes: dict) -> None:
    data = raw["data"][_inst_id(raw)]
    for key, value in changes.items():
        if key in ("instruments", "activeInstrument"):
            continue                      # only changed through the instrument functions
        if key in GLOBAL_DEFAULTS:
            raw[key] = value
        elif key in INSTRUMENT_DEFAULTS:
            data[key] = value


def save_state(state: dict) -> None:
    """Save a (modified) flat state from load_state() back to the active instrument."""
    with _state_lock:
        raw = _read_raw()
        _apply(raw, state)
        _write_raw(raw)


def update_state(changes: dict) -> dict:
    with _state_lock:
        raw = _read_raw()
        _apply(raw, changes)
        _write_raw(raw)
        return load_state()


# ---------------------------------------------------------- instruments ----

def guess_folders(name: str) -> dict:
    """Sensible starting folders for a new instrument, if they exist."""
    found = {}
    for guess in (f"~/Videos/{name} Backtrack", f"~/Videos/{name} Backtracks", f"~/Videos/{name}"):
        g = Path(guess).expanduser()
        if g.is_dir():
            found["videosDir"] = str(g)
            break
    for guess in (f"~/Documents/MuseScore4/Scores/{name}", f"~/Documents/MuseScore3/Scores/{name}",
                  "~/Documents/MuseScore4/Scores", "~/Documents/MuseScore3/Scores"):
        g = Path(guess).expanduser()
        if g.is_dir():
            found["scoresDir"] = str(g)
            break
    return found


def add_instrument(name: str) -> dict:
    name = " ".join(str(name).split())[:40]
    if not name:
        raise ValueError("Give the instrument a name")
    with _state_lock:
        raw = _read_raw()
        if any(i["name"].lower() == name.lower() for i in raw["instruments"]):
            raise ValueError(f"You already have {name}")
        inst = {"id": _new_id(name, raw["data"]), "name": name}
        raw["instruments"].append(inst)
        raw["data"][inst["id"]] = guess_folders(name)
        raw["activeInstrument"] = inst["id"]
        _write_raw(raw)
        return inst


def rename_instrument(ident: str, name: str) -> None:
    name = " ".join(str(name).split())[:40]
    if not name:
        raise ValueError("Give the instrument a name")
    with _state_lock:
        raw = _read_raw()
        for i in raw["instruments"]:
            if i["id"] == ident:
                i["name"] = name
                _write_raw(raw)
                return
        raise ValueError("No such instrument")


def delete_instrument(ident: str) -> None:
    with _state_lock:
        raw = _read_raw()
        if len(raw["instruments"]) <= 1:
            raise ValueError("You need at least one instrument")
        if ident not in raw["data"]:
            raise ValueError("No such instrument")
        raw["instruments"] = [i for i in raw["instruments"] if i["id"] != ident]
        raw["data"].pop(ident, None)
        if raw["activeInstrument"] == ident:
            raw["activeInstrument"] = raw["instruments"][0]["id"]
        _write_raw(raw)


def instrument_ids() -> set:
    with _state_lock:
        return set(_read_raw()["data"])


def switch_instrument(ident: str) -> None:
    with _state_lock:
        raw = _read_raw()
        if ident not in raw["data"]:
            raise ValueError("No such instrument")
        raw["activeInstrument"] = ident
        _write_raw(raw)


def log_practice(seconds: float, day: str) -> int:
    """Add practice time to the active instrument for `day` (YYYY-MM-DD, the
    browser's local date). Negative values correct mistakes; a day never goes below 0."""
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", day or ""):
        raise ValueError("Bad date")
    seconds = max(-24 * 3600, min(24 * 3600, float(seconds)))
    with _state_lock:
        raw = _read_raw()
        log = raw["data"][_inst_id(raw)].setdefault("practiceLog", {})
        total = max(0, min(24 * 3600, round(log.get(day, 0) + seconds)))
        if total:
            log[day] = total
        else:
            log.pop(day, None)
        _write_raw(raw)
        return total


def practice_summary() -> dict:
    raw = _read_raw()
    return {"activeInstrument": raw["activeInstrument"],
            "instruments": [{"id": i["id"], "name": i["name"],
                             "practiceLog": raw["data"].get(i["id"], {}).get("practiceLog", {})}
                            for i in raw["instruments"]]}


# --------------------------------------------------------------- scores ----

def _root(key: str) -> Path | None:
    d = load_state().get(key)
    if not d:
        return None
    p = Path(d).expanduser()
    return p if p.is_dir() else None


def scores_root() -> Path | None:
    return _root("scoresDir")


def videos_root() -> Path | None:
    return _root("videosDir")


def _resolve_in(root: Path | None, rel: str, what: str) -> Path:
    """Map a relative path from the browser to a file inside `root` (and only there)."""
    if root is None:
        raise PermissionError(f"No {what} folder configured")
    root = root.resolve()
    target = (root / rel).resolve()
    if root not in target.parents or not target.is_file():
        raise PermissionError(f"File is not inside the {what} folder")
    return target


def resolve_score(rel: str) -> Path:
    return _resolve_in(scores_root(), rel, "scores")


def _is_media(path: Path) -> bool:
    ext = path.suffix.lower()
    return ext in MEDIA_TYPES or ext in OTHER_MEDIA


def playlist_paths(state: dict | None = None) -> set[str]:
    state = state or load_state()
    return {p for pl in state.get("localPlaylists") or [] for p in pl.get("items") or []
            if isinstance(p, str)}


def resolve_video(path_str: str) -> Path:
    """A video the browser may play: one inside the videos folder, or one that is
    in one of your playlists (which keep full paths, so they work from any folder)."""
    p = Path(path_str)
    root = videos_root()
    if not p.is_absolute():                      # old style: relative to the videos folder
        if root is None:
            raise PermissionError("No videos folder configured")
        p = root / p
    p = Path(os.path.normpath(p))
    if not _is_media(p):
        raise PermissionError("Not a video or audio file")
    inside = root is not None and root.resolve() in p.resolve().parents
    if not inside and str(p) not in playlist_paths():
        raise PermissionError("File is not in the videos folder or one of your playlists")
    if not p.is_file():
        raise FileNotFoundError(f"File not found: {p}")
    return p


def video_info(full: Path, root: Path | None, progress: dict) -> dict:
    """What the page needs to know about one video. `path` is the full path."""
    ext = full.suffix.lower()
    exists = full.is_file()
    st = full.stat() if exists else None
    if root is not None and root in full.parents:
        folder = full.parent.relative_to(root).as_posix()
        folder = "" if folder == "." else folder
    else:
        folder = str(full.parent)
    key = str(full)
    return {
        "path": key, "name": full.stem, "folder": folder, "ext": ext,
        "size": st.st_size if st else 0, "modified": st.st_mtime if st else 0,
        "exists": exists, "playable": exists and ext in MEDIA_TYPES,
        "audio": MEDIA_TYPES.get(ext, "").startswith("audio/"),
        "progress": progress.get(key),
    }


def list_videos() -> list[dict]:
    root = videos_root()
    if root is None:
        return []
    progress = load_state().get("videoProgress", {})
    items = []
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = sorted(d for d in dirnames if not d.startswith("."))
        for name in sorted(filenames, key=str.lower):
            full = Path(os.path.normpath(Path(dirpath) / name))
            if name.startswith(".") or not _is_media(full):
                continue
            items.append(video_info(full, root, progress))
    return items


def playlist_videos(known: set[str]) -> list[dict]:
    """Info for playlist videos that aren't in the current videos folder."""
    state = load_state()
    root, progress = videos_root(), state.get("videoProgress", {})
    return [video_info(Path(p), root, progress) for p in sorted(playlist_paths(state) - known)]


def migrate_video_paths() -> None:
    """Playlists and positions used to store paths relative to the videos folder,
    which broke when the folder was changed. Turn them into full paths, looking
    for each file in the current folder and the usual places under ~/Videos."""
    with _state_lock:
        state = load_state()
        playlists = state.get("localPlaylists") or []
        progress = state.get("videoProgress") or {}
        rels = {p for pl in playlists for p in pl.get("items") or [] if not os.path.isabs(p)}
        rels |= {k for k in progress if not os.path.isabs(k)}
        last = state.get("lastVideo")
        if last and not os.path.isabs(last):
            rels.add(last)
        if not rels:
            return
        roots = []
        for d in [state.get("videosDir"), *DEFAULT_VIDEO_DIRS]:
            if d and Path(d).expanduser().is_dir():
                roots.append(Path(d).expanduser())
        videos = Path("~/Videos").expanduser()
        if videos.is_dir():                      # also one and two levels below ~/Videos
            for sub in sorted(videos.glob("*/")) + sorted(videos.glob("*/*/")):
                if sub.is_dir() and not sub.name.startswith("."):
                    roots.append(sub)
        fallback = Path(state["videosDir"]).expanduser() if state.get("videosDir") else Path.home()

        def absolute(rel: str) -> str:
            for r in roots:
                if (r / rel).is_file():
                    return os.path.normpath(r / rel)
            return os.path.normpath(fallback / rel)

        mapping = {r: absolute(r) for r in rels}
        for pl in playlists:
            pl["items"] = [mapping.get(p, p) for p in pl.get("items") or []]
        state["videoProgress"] = {mapping.get(k, k): v for k, v in progress.items()}
        if last in mapping:
            state["lastVideo"] = mapping[last]
        save_state(state)


def save_video_progress(path: str, t: float, duration: float, finished: bool, started: bool) -> dict:
    with _state_lock:
        state = load_state()
        prog = state.setdefault("videoProgress", {})
        entry = prog.get(path) or {"count": 0}
        entry["time"] = max(0.0, float(t))
        if duration:
            entry["duration"] = float(duration)
        entry["finished"] = bool(finished)
        entry["lastPlayed"] = time.time()
        if started:
            entry["count"] = entry.get("count", 0) + 1
        prog[path] = entry
        state["lastVideo"] = path
        save_state(state)
        return entry


def open_with_default_app(path: Path) -> None:
    system = platform.system()
    if system == "Darwin":
        subprocess.Popen(["open", str(path)])
    elif system == "Windows":
        os.startfile(str(path))  # type: ignore[attr-defined]
    elif shutil.which("xdg-open"):
        subprocess.Popen(["xdg-open", str(path)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    else:
        raise FileNotFoundError("No app found to open this file")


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
                           stdin=subprocess.DEVNULL, env=_musescore_env())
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


def _require_musescore() -> dict:
    ms = find_musescore()
    if not ms:
        raise FileNotFoundError("MuseScore was not found, so this isn't available. "
                                "Start the app with --musescore /path/to/mscore, or use 'Open in MuseScore'.")
    return ms


def _musescore_env() -> dict:
    env = dict(os.environ)
    # Without a desktop session (e.g. over SSH) MuseScore needs an offscreen display.
    if platform.system() == "Linux" and not (env.get("DISPLAY") or env.get("WAYLAND_DISPLAY")):
        env.setdefault("QT_QPA_PLATFORM", "offscreen")
    return env


def run_musescore(args: list[str], expect: Path | None = None, timeout: int = 300) -> bytes:
    """Run the MuseScore command line; raise a readable error if it fails."""
    ms = _require_musescore()
    result = subprocess.run(ms["cmd"] + args, capture_output=True, timeout=timeout,
                            stdin=subprocess.DEVNULL, env=_musescore_env())
    ok = expect.exists() and expect.stat().st_size > 0 if expect else result.returncode == 0
    if not ok:
        detail = _clean_output(result.stdout + b"\n" + result.stderr)
        if "newer version" in detail.lower():
            raise RuntimeError(
                f"This score was saved with a newer MuseScore than the one this app is using: "
                f"{ms['label']}. Install the current MuseScore from musescore.org, or start the app "
                f"with --musescore pointing at your newer MuseScore (e.g. its AppImage).")
        raise RuntimeError(f"MuseScore ({ms['label']}) could not convert this file: {detail}")
    return result.stdout


def _cache_key(path: Path, *extra) -> str:
    stat = path.stat()
    ms = find_musescore()
    raw = "|".join(map(str, (path, stat.st_mtime, stat.st_size, ms["label"] if ms else "", *extra)))
    return hashlib.sha1(raw.encode()).hexdigest()


_key_locks: dict[str, threading.Lock] = {}
_key_locks_guard = threading.Lock()


def _lock_for(key: str) -> threading.Lock:
    """One conversion at a time per output file, so two requests don't race."""
    with _key_locks_guard:
        return _key_locks.setdefault(key, threading.Lock())


def pdf_preview(path: Path) -> Path:
    """Convert a score to PDF with the MuseScore command line (cached)."""
    _require_musescore()
    key = _cache_key(path, "pdf")
    out = CACHE_DIR / f"{key}.pdf"
    with _lock_for(key):
        if not out.exists():
            CACHE_DIR.mkdir(parents=True, exist_ok=True)
            run_musescore(["-o", str(out), str(path)], expect=out, timeout=180)
    return out


# ------------------------------------------------------------ play along ----
#
# MuseScore's "--score-media" export gives SVG pages plus the position of every
# measure on the page and the time (in ms, with repeats unrolled) at which each
# measure is played. Together with an audio export that lets the browser show
# the music with a highlight that follows the recording.

def _svg_size(svg: str) -> tuple[float, float]:
    m = re.search(r'viewBox="\s*[-\d.]+\s+[-\d.]+\s+([\d.]+)\s+([\d.]+)"', svg)
    if m:
        return float(m.group(1)), float(m.group(2))
    w = re.search(r'width="([\d.]+)', svg)
    h = re.search(r'height="([\d.]+)', svg)
    return (float(w.group(1)) if w else 1.0), (float(h.group(1)) if h else 1.0)


def _parse_positions(xml_text: str) -> tuple[dict, list]:
    import xml.etree.ElementTree as ET
    root = ET.fromstring(xml_text)
    elements = {}
    for e in root.iter("element"):
        elements[e.get("id")] = {k: float(e.get(k, 0)) for k in ("x", "y", "sx", "sy")} | {
            "page": int(float(e.get("page", 0)))}
    events = [(int(float(e.get("position", 0))), e.get("elid")) for e in root.iter("event")]
    events.sort(key=lambda ev: ev[0])
    return elements, events


def build_play_info(path: Path) -> dict:
    """Pages, measure boxes and the measure timeline for a score (cached)."""
    import base64
    key = _cache_key(path, "media", 2)
    folder = CACHE_DIR / key
    info_file = folder / "info.json"
    with _lock_for(key):
        if info_file.exists():
            return json.loads(info_file.read_text())
        raw = run_musescore(["--score-media", str(path)], timeout=300)
        start = raw.find(b"{")
        if start < 0:
            raise RuntimeError("MuseScore did not return score data for this file.")
        media = json.loads(raw[start:])
        meta = media.get("metadata") or {}
        svgs = [base64.b64decode(s).decode("utf-8", errors="replace") for s in media.get("svgs") or []]
        if not svgs:
            raise RuntimeError("MuseScore did not return any pages for this file.")
        folder.mkdir(parents=True, exist_ok=True)
        pages = []
        for i, svg in enumerate(svgs):
            (folder / f"page-{i}.svg").write_text(svg, encoding="utf-8")
            w, h = _svg_size(svg)
            pages.append({"w": w, "h": h})

        elements, events = _parse_positions(base64.b64decode(media["mposXML"]).decode())
        # Positions are in 1/12 pixel at 300 dpi; SVG pages are in their own pixel
        # units. Work out the scale from the page width so this holds for any DPI.
        page_mm = (meta.get("pageFormat") or {}).get("width") or 210
        scale = pages[0]["w"] / (page_mm / 25.4 * 300 * 12)
        widest = max((el["x"] + el["sx"] for el in elements.values()), default=0) * scale
        if widest > pages[0]["w"] * 1.02:      # unexpected units: fit to the page instead
            scale *= pages[0]["w"] * 0.95 / widest
        measures = {}
        for elid, el in elements.items():
            measures[elid] = {"x": el["x"] * scale, "y": el["y"] * scale,
                              "w": el["sx"] * scale, "h": el["sy"] * scale, "page": el["page"]}
        duration = float(meta.get("duration") or 0)
        if events:
            duration = max(duration, events[-1][0] / 1000 + 1)
        info = {
            "title": meta.get("title") or path.stem,
            "pages": pages,
            "measures": measures,
            "events": events,
            "duration": duration,
            "tempo": meta.get("tempo") or 100,
            "timesig": meta.get("timesig") or "4/4",
            "parts": [p.get("name") or f"Part {i + 1}" for i, p in enumerate(meta.get("parts") or [])],
        }
        info_file.write_text(json.dumps(info), encoding="utf-8")
        return info


def play_page(path: Path, n: int) -> Path:
    build_play_info(path)
    page = CACHE_DIR / _cache_key(path, "media", 2) / f"page-{int(n)}.svg"
    if not page.exists():
        raise FileNotFoundError("No such page")
    return page


def _mute_parts_in_mscx(xml_bytes: bytes, mute: set[int]) -> tuple[bytes, set[str]]:
    """Mark the given parts (0-based, in score order) as muted. Returns the new
    file plus the parts' ids (used by MuseScore 4's audio settings)."""
    import xml.etree.ElementTree as ET
    root = ET.fromstring(xml_bytes)
    score = root.find("Score")
    if score is None:
        raise RuntimeError("Unexpected score file layout")
    ids = set()
    for i, part in enumerate(score.findall("Part")):
        if i not in mute:
            continue
        if part.get("id"):
            ids.add(part.get("id"))
        for ch in part.iter("Channel"):
            m = ch.find("mute")
            if m is None:
                m = ET.SubElement(ch, "mute")
            m.text = "1"
    return ET.tostring(root, encoding="utf-8", xml_declaration=True), ids


def _mute_audiosettings(raw: bytes, part_ids: set[str], mute: set[int]) -> bytes:
    """MuseScore 4 keeps the mixer in audiosettings.json inside the .mscz."""
    data = json.loads(raw)
    tracks = data.get("tracks") or []
    by_id = [t for t in tracks if str(t.get("partId")) in part_ids]
    targets = by_id or [t for i, t in enumerate(tracks) if i in mute]
    for t in targets:
        out = t.setdefault("out", {})
        out["muted"] = True
        if isinstance(t.get("soloMuteState"), dict):
            t["soloMuteState"]["mute"] = True
        if isinstance(out.get("soloMuteState"), dict):
            out["soloMuteState"]["mute"] = True
    return json.dumps(data, indent=4).encode()


def _muted_copy(path: Path, mute: set[int], workdir: Path) -> Path:
    """A temporary copy of the score with some parts muted."""
    import zipfile
    ext = path.suffix.lower()
    if ext not in MUSESCORE_EXTENSIONS:    # MusicXML etc: let MuseScore convert it first
        converted = workdir / "converted.mscz"
        run_musescore(["-o", str(converted), str(path)], expect=converted)
        path, ext = converted, ".mscz"
    if ext == ".mscx":
        new, _ = _mute_parts_in_mscx(path.read_bytes(), mute)
        out = workdir / "muted.mscx"
        out.write_bytes(new)
        return out
    out = workdir / "muted.mscz"
    with zipfile.ZipFile(path) as zin:
        names = zin.namelist()
        main = next((n for n in names if n.lower().endswith(".mscx") and "/" not in n), None) \
            or next((n for n in names if n.lower().endswith(".mscx") and not n.startswith("Excerpts")), None)
        if main is None:
            raise RuntimeError("Couldn't find the score inside this .mscz file")
        new_main, ids = _mute_parts_in_mscx(zin.read(main), mute)
        with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as zout:
            for item in zin.infolist():
                data = zin.read(item.filename)
                if item.filename == main:
                    data = new_main
                elif item.filename.endswith("audiosettings.json"):
                    try:
                        data = _mute_audiosettings(data, ids, mute)
                    except (ValueError, AttributeError):
                        pass
                zout.writestr(item, data)
    return out


def play_audio(path: Path, mute: set[int]) -> Path:
    """Render the score to MP3 with MuseScore, optionally with parts muted (cached)."""
    import tempfile
    key = _cache_key(path, "audio", sorted(mute))
    out = CACHE_DIR / f"{key}.mp3"
    with _lock_for(key):
        if out.exists():
            return out
        CACHE_DIR.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory() as tmp:
            source = _muted_copy(path, mute, Path(tmp)) if mute else path
            partial = Path(tmp) / "audio.mp3"
            run_musescore(["-o", str(partial), str(source)], expect=partial, timeout=900)
            shutil.move(str(partial), out)
    return out


# ------------------------------------------------------- folder picking ----

def pick_folder(title: str, start: str = "") -> str | None:
    """Show the computer's own "choose a folder" window and return the chosen
    folder (None if cancelled). Raises FileNotFoundError when there's no such
    window available; the page then offers its own folder browser instead."""
    title = re.sub(r"[\"'`$\\]", "", title)   # it goes inside AppleScript/PowerShell strings
    start_dir = Path(start).expanduser() if start else Path.home()
    if not start_dir.is_dir():
        start_dir = Path.home()
    system = platform.system()
    attempts: list[list[str]] = []
    if system == "Darwin":
        script = (f'POSIX path of (choose folder with prompt "{title}" '
                  f'default location (POSIX file "{start_dir}"))')
        attempts.append(["osascript", "-e", script])
    elif system == "Windows":
        ps = ("Add-Type -AssemblyName System.Windows.Forms;"
              "$f = New-Object System.Windows.Forms.Form -Property @{TopMost=$true};"
              "$d = New-Object System.Windows.Forms.FolderBrowserDialog;"
              f"$d.Description = '{title}'; $d.SelectedPath = '{start_dir}'; $d.ShowNewFolderButton = $false;"
              "if ($d.ShowDialog($f) -eq 'OK') { $d.SelectedPath }")
        attempts.append(["powershell", "-NoProfile", "-STA", "-Command", ps])
    else:
        if os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY"):
            if shutil.which("zenity"):
                attempts.append(["zenity", "--file-selection", "--directory", f"--title={title}",
                                 f"--filename={start_dir}/"])
            if shutil.which("kdialog"):
                attempts.append(["kdialog", "--getexistingdirectory", str(start_dir), "--title", title])
            if shutil.which("yad"):
                attempts.append(["yad", "--file", "--directory", f"--title={title}", f"--filename={start_dir}/"])
    if system != "Linux" or os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY"):
        # Last resort: Python's own Tk dialog, in a separate process (Tk dislikes threads).
        tk = ("import sys, tkinter as tk; from tkinter import filedialog;"
              "r = tk.Tk(); r.withdraw(); r.attributes('-topmost', True);"
              "print(filedialog.askdirectory(initialdir=sys.argv[1], title=sys.argv[2], mustexist=True) or '')")
        attempts.append([sys.executable, "-c", tk, str(start_dir), title])
    for cmd in attempts:
        is_tk = cmd[0] == sys.executable
        if not is_tk and not shutil.which(cmd[0]):
            continue
        try:
            r = subprocess.run(cmd, capture_output=True, text=True, timeout=1800, stdin=subprocess.DEVNULL)
        except (OSError, subprocess.SubprocessError):
            continue
        lines = r.stdout.strip().splitlines()
        chosen = lines[-1].strip() if lines else ""
        if r.returncode == 0:
            # A folder was chosen, or (no output) the window was closed with Cancel.
            return (chosen.rstrip("/\\") or chosen) if chosen else None
        if r.returncode == 1 and not is_tk:
            return None   # zenity/kdialog/osascript use exit code 1 for Cancel
        # Anything else means this method didn't work (e.g. no tkinter): try the next one.
    raise FileNotFoundError("No folder window is available on this computer")


def browse_folder(path: str) -> dict:
    """For the page's own folder browser: the subfolders of `path`."""
    p = Path(path).expanduser() if path else Path.home()
    if not p.is_dir():
        raise FileNotFoundError(f"Folder not found: {path}")
    p = p.resolve()
    try:
        dirs = sorted((d.name for d in p.iterdir()
                       if d.is_dir() and not d.name.startswith(".")), key=str.lower)
    except PermissionError:
        dirs = []
    roots = []
    if platform.system() == "Windows":
        roots = [f"{c}:\\" for c in "CDEFGHIJ" if Path(f"{c}:\\").exists()]
    return {"path": str(p), "parent": str(p.parent) if p.parent != p else None,
            "dirs": dirs, "home": str(Path.home()), "roots": roots}


# -------------------------------------------------------------- youtube ----

def youtube_playlist(list_id: str) -> dict:
    """Read the videos of a YouTube playlist from its public page.

    YouTube refuses to embed some playlists even when each of their videos can be
    embedded, so the app plays the videos one by one from this list instead.
    """
    import urllib.request
    if not re.fullmatch(r"[A-Za-z0-9_-]{10,64}", list_id or ""):
        raise ValueError("That isn't a valid playlist id")
    req = urllib.request.Request(
        f"https://www.youtube.com/playlist?list={list_id}&hl=en",
        headers={"User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) "
                               "Chrome/126.0 Safari/537.36",
                 "Accept-Language": "en"})
    with urllib.request.urlopen(req, timeout=20) as resp:
        html = resp.read().decode("utf-8", errors="replace")
    m = re.search(r"var ytInitialData\s*=\s*(\{.*?\});\s*</script>", html, re.S)
    if not m:
        raise RuntimeError("YouTube's page didn't contain the playlist. Is the link right, "
                           "and is the playlist Public or Unlisted?")
    return parse_playlist_data(json.loads(m.group(1)))


def parse_playlist_data(data: dict) -> dict:
    videos, seen, truncated = [], set(), False

    def text(node):
        if isinstance(node, dict):
            if "simpleText" in node:
                return node["simpleText"]
            if "runs" in node:
                return "".join(r.get("text", "") for r in node["runs"])
            if "content" in node:
                return node["content"]
        return ""

    def walk(o):
        nonlocal truncated
        if isinstance(o, dict):
            if "continuationItemRenderer" in o:
                truncated = True
            r = o.get("playlistVideoRenderer")          # older page layout
            if isinstance(r, dict) and r.get("videoId") and r["videoId"] not in seen:
                seen.add(r["videoId"])
                videos.append({"id": r["videoId"], "title": text(r.get("title")),
                               "duration": text(r.get("lengthText"))})
            lv = o.get("lockupViewModel")                # current page layout
            if isinstance(lv, dict) and lv.get("contentType", "LOCKUP_CONTENT_TYPE_VIDEO").endswith("VIDEO"):
                vid = lv.get("contentId")
                if vid and vid not in seen and re.fullmatch(r"[\w-]{11}", vid):
                    seen.add(vid)
                    meta = (lv.get("metadata") or {}).get("lockupMetadataViewModel") or {}
                    dur = re.search(r'"thumbnailBadgeViewModel":.*?"text":\s*"(\d+(?::\d\d)+)"',
                                    json.dumps(lv.get("contentImage") or {}))
                    videos.append({"id": vid, "title": text(meta.get("title")),
                                   "duration": dur.group(1) if dur else ""})
            for v in o.values():
                walk(v)
        elif isinstance(o, list):
            for v in o:
                walk(v)

    walk(data.get("contents") or data)
    title = ((data.get("metadata") or {}).get("playlistMetadataRenderer") or {}).get("title", "")
    return {"title": title, "videos": videos, "truncated": truncated}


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

    def _stream(self, path: Path, content_type: str):
        """Send a (possibly large) media file, honouring Range requests so the
        browser can seek without downloading the whole file."""
        size = path.stat().st_size
        start, end = 0, size - 1
        m = re.match(r"bytes=(\d*)-(\d*)$", self.headers.get("Range", "").strip())
        partial = bool(m and (m.group(1) or m.group(2)))
        if partial:
            if m.group(1):
                start = int(m.group(1))
                if m.group(2):
                    end = min(int(m.group(2)), size - 1)
            else:                                   # "bytes=-500": the last 500 bytes
                start = max(0, size - int(m.group(2)))
            if start >= size or start > end:
                self.send_response(HTTPStatus.REQUESTED_RANGE_NOT_SATISFIABLE)
                self.send_header("Content-Range", f"bytes */{size}")
                self.end_headers()
                return
        self.send_response(HTTPStatus.PARTIAL_CONTENT if partial else HTTPStatus.OK)
        self.send_header("Content-Type", content_type)
        self.send_header("Accept-Ranges", "bytes")
        self.send_header("Content-Length", str(end - start + 1))
        if partial:
            self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
        self.end_headers()
        try:
            with open(path, "rb") as f:
                f.seek(start)
                left = end - start + 1
                while left > 0:
                    chunk = f.read(min(1 << 20, left))
                    if not chunk:
                        break
                    self.wfile.write(chunk)
                    left -= len(chunk)
        except (BrokenPipeError, ConnectionResetError):
            pass   # the browser cancelled (e.g. it seeked elsewhere): normal for media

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
        _target.id = None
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
            if url.path == "/api/practice":
                return self._json(practice_summary())
            if url.path == "/api/browse":
                return self._json(browse_folder(q.get("path", [""])[0]))
            if url.path == "/api/scores":
                return self._json({"scores": list_scores()})
            if url.path == "/api/score-file":
                path = resolve_score(q.get("path", [""])[0])
                ctype = None
                if path.suffix.lower() in (".musicxml", ".xml"):
                    ctype = "application/xml"
                return self._file(path, ctype)
            if url.path == "/api/videos":
                migrate_video_paths()
                videos = list_videos()
                return self._json({"videos": videos,
                                   "playlistVideos": playlist_videos({v["path"] for v in videos}),
                                   "videosDir": load_state().get("videosDir"),
                                   "videosDirValid": videos_root() is not None,
                                   "lastVideo": load_state().get("lastVideo")})
            if url.path == "/api/video-file":
                path = resolve_video(q.get("path", [""])[0])
                ctype = MEDIA_TYPES.get(path.suffix.lower()) or mimetypes.guess_type(str(path))[0] \
                    or "application/octet-stream"
                return self._stream(path, ctype)
            if url.path == "/api/youtube/playlist":
                try:
                    return self._json(youtube_playlist(q.get("list", [""])[0]))
                except (OSError, ValueError) as e:
                    return self._error(f"Couldn't reach YouTube ({e})", HTTPStatus.BAD_GATEWAY)
            if url.path == "/api/play/info":
                return self._json(build_play_info(resolve_score(q.get("path", [""])[0])))
            if url.path == "/api/play/page":
                path = resolve_score(q.get("path", [""])[0])
                return self._file(play_page(path, int(q.get("n", ["0"])[0])), "image/svg+xml")
            if url.path == "/api/play/audio":
                path = resolve_score(q.get("path", [""])[0])
                mute = {int(x) for x in q.get("mute", [""])[0].split(",") if x.strip().isdigit()}
                return self._file(play_audio(path, mute), "audio/mpeg")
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
        _target.id = None
        try:
            body = self._body()
            if url.path not in ("/api/instruments", "/api/pick-folder"):
                # Every save must say which instrument it's for. A page without
                # it is an old copy still open from before an update, and one
                # naming a deleted instrument is out of date: either could
                # write over another instrument's playlists, so refuse it.
                want = body.pop("instrument", None) if isinstance(body, dict) else None
                if not isinstance(want, str) or want not in instrument_ids():
                    return self._error("This page is out of date. Reload it (press F5) and try again.",
                                       HTTPStatus.CONFLICT)
                _target.id = want
            if url.path == "/api/state":
                return self._json(update_state(body))
            if url.path == "/api/scores-dir":
                d = str(body.get("dir", "")).strip()
                p = Path(d).expanduser()
                if not p.is_dir():
                    return self._error(f"Folder not found: {d}")
                update_state({"scoresDir": str(p.resolve())})
                return self._json({"ok": True, "scoresDir": str(p.resolve())})
            if url.path == "/api/instruments":
                action = body.get("action")
                if action == "add":
                    return self._json({"ok": True, "instrument": add_instrument(body.get("name", ""))})
                if action == "rename":
                    rename_instrument(str(body.get("id")), body.get("name", ""))
                elif action == "delete":
                    delete_instrument(str(body.get("id")))
                elif action == "switch":
                    switch_instrument(str(body.get("id")))
                else:
                    return self._error("Unknown action")
                return self._json({"ok": True})
            if url.path == "/api/practice":
                total = log_practice(float(body.get("seconds") or 0), str(body.get("date", "")))
                return self._json({"ok": True, "total": total})
            if url.path == "/api/pick-folder":
                try:
                    chosen = pick_folder(str(body.get("title") or "Choose a folder")[:80],
                                         str(body.get("start") or ""))
                except FileNotFoundError:
                    return self._json({"unavailable": True})
                return self._json({"path": chosen} if chosen else {"cancelled": True})
            if url.path == "/api/videos-dir":
                d = str(body.get("dir", "")).strip()
                p = Path(d).expanduser()
                if not p.is_dir():
                    return self._error(f"Folder not found: {d}")
                update_state({"videosDir": str(p.resolve())})
                return self._json({"ok": True, "videosDir": str(p.resolve())})
            if url.path == "/api/video-progress":
                path = str(resolve_video(str(body.get("path", ""))))
                entry = save_video_progress(path, float(body.get("time") or 0), float(body.get("duration") or 0),
                                            bool(body.get("finished")), bool(body.get("started")))
                return self._json({"ok": True, "progress": entry})
            if url.path == "/api/open-video":
                open_with_default_app(resolve_video(str(body.get("path", ""))))
                return self._json({"ok": True})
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
    server = ThreadingHTTPServer((host, port), Handler)
    server.daemon_threads = True   # a video still streaming must not block Ctrl+C
    return server


def main(argv=None):
    parser = argparse.ArgumentParser(description="Cello practice helper")
    parser.add_argument("--scores", help="folder containing your MuseScore files (remembered)")
    parser.add_argument("--videos", help="folder containing practice videos / backing tracks (remembered)")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--musescore", help="path to the MuseScore executable to use (remembered); "
                        "by default the newest installed MuseScore is used")
    parser.add_argument("--no-browser", action="store_true", help="don't open a browser window")
    args = parser.parse_args(argv)

    # Before any folder change, so old playlists resolve against the old folder.
    migrate_video_paths()
    state = load_state()
    active = next(i for i in state["instruments"] if i["id"] == state["activeInstrument"])
    if args.scores:
        p = Path(args.scores).expanduser()
        if not p.is_dir():
            sys.exit(f"Scores folder not found: {p}")
        update_state({"scoresDir": str(p.resolve())})
    if args.videos:
        v = Path(args.videos).expanduser()
        if not v.is_dir():
            sys.exit(f"Videos folder not found: {v}")
        update_state({"videosDir": str(v.resolve())})
    guesses = guess_folders(active["name"])
    if active["name"].lower() == "cello" and "videosDir" not in guesses and Path("~/Videos").expanduser().is_dir():
        guesses["videosDir"] = str(Path("~/Videos").expanduser())
    missing = {k: v for k, v in guesses.items() if not load_state().get(k)}
    if missing:
        update_state(missing)

    if args.musescore is not None:
        m = Path(args.musescore).expanduser()
        if args.musescore and not m.exists():
            sys.exit(f"MuseScore not found at: {m}")
        update_state({"musescorePath": str(m.resolve()) if args.musescore else ""})

    server = make_server(args.port)
    # "localhost" (not 127.0.0.1) so YouTube accepts the embedded player's origin.
    url = f"http://localhost:{args.port}"
    print(f"Music Practice running at {url}  (Ctrl+C to stop)")
    print(f"Instrument: {active['name']}" + (f"  (you have {len(state['instruments'])} - switch in the app)"
                                            if len(state["instruments"]) > 1 else ""))
    print(f"Scores folder: {load_state().get('scoresDir') or '(not set - choose one in the app)'}")
    print(f"Videos folder: {load_state().get('videosDir') or '(not set - choose one in the app)'}")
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
