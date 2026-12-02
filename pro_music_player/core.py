"""GUI-free building blocks: track model, tag reading, shuffle, playlists, config.

Nothing in this module imports Tkinter or Pygame, so it can be unit tested headlessly.
"""

from __future__ import annotations

import json
import os
import random
import tempfile
from dataclasses import dataclass
from urllib.parse import urlparse

try:  # optional at import time so the tests can run without mutagen installed
    from mutagen import File as MutagenFile
except ImportError:  # pragma: no cover
    MutagenFile = None

SUPPORTED = (".mp3", ".wav", ".ogg", ".flac")
CONFIG_PATH = os.path.join(os.path.expanduser("~"), ".pro_music_player.json")
REPEAT_MODES = ("off", "all", "one")


# ------------------------------------------------------------------ track model
@dataclass(eq=False)
class Track:
    id: int
    path: str
    title: str
    artist: str = "Unknown"
    album: str = "Unknown"
    duration: float = 0.0
    favorite: bool = False
    plays: int = 0
    mtime: float = 0.0          # file modification time when the tags were read

    def to_cache(self) -> dict:
        """Everything worth persisting, so the next start-up needn't re-read every file."""
        return dict(path=self.path, title=self.title, artist=self.artist, album=self.album,
                    duration=self.duration, favorite=self.favorite, plays=self.plays,
                    mtime=self.mtime)


def fmt_time(sec) -> str:
    sec = max(0, int(sec or 0))
    return f"{sec // 60}:{sec % 60:02d}"


def read_track(path: str, tid: int) -> Track:
    """Build a Track from a file, reading tags with mutagen when possible."""
    title = os.path.splitext(os.path.basename(path))[0]
    artist = album = "Unknown"
    duration = 0.0
    try:
        mtime = os.path.getmtime(path)
    except OSError:
        mtime = 0.0
    if MutagenFile is not None:
        try:
            audio = MutagenFile(path, easy=True)
            if audio is not None:
                if audio.info:
                    duration = float(audio.info.length)
                title = (audio.get("title") or [title])[0]
                artist = (audio.get("artist") or [artist])[0]
                album = (audio.get("album") or [album])[0]
        except Exception:
            pass
    return Track(tid, path, title, artist, album, duration, mtime=mtime)


def track_from_cache(item: dict, tid: int):
    """Rebuild a Track from saved config; returns None if the entry is bad or the file is gone.

    Tags are only re-read from disk when the file changed since they were cached.
    """
    try:
        path = item["path"]
        if not os.path.isfile(path):
            return None
        mtime = os.path.getmtime(path)
        if item.get("mtime") == mtime and item.get("title"):
            t = Track(tid, path, str(item["title"]), str(item.get("artist", "Unknown")),
                      str(item.get("album", "Unknown")), float(item.get("duration", 0.0)),
                      mtime=mtime)
        else:
            t = read_track(path, tid)
        t.favorite = bool(item.get("favorite", False))
        t.plays = int(item.get("plays", 0))
        return t
    except (KeyError, TypeError, ValueError, OSError):
        return None


def get_cover(path: str):
    """Return embedded cover-art bytes (mp3 / flac) or None."""
    try:
        low = path.lower()
        if low.endswith(".mp3"):
            from mutagen.id3 import ID3
            pics = ID3(path).getall("APIC")
            return pics[0].data if pics else None
        if low.endswith(".flac"):
            from mutagen.flac import FLAC
            pics = FLAC(path).pictures
            return pics[0].data if pics else None
    except Exception:
        pass
    return None


# ------------------------------------------------------------------ file discovery
def find_audio_files(paths) -> list:
    """Expand files and folders (recursively) into a de-duplicated list of audio paths."""
    seen, out = set(), []

    def add(p):
        p = os.path.normpath(p)
        key = os.path.normcase(p)
        if key not in seen:
            seen.add(key)
            out.append(p)

    for p in paths:
        if os.path.isdir(p):
            for dirpath, dirnames, filenames in os.walk(p):
                dirnames.sort()
                for fn in sorted(filenames):
                    if fn.lower().endswith(SUPPORTED):
                        add(os.path.join(dirpath, fn))
        elif p.lower().endswith(SUPPORTED) and os.path.isfile(p):
            add(p)
    return out


# ------------------------------------------------------------------ shuffle
class ShuffleBag:
    """Shuffle without immediate repeats: every track plays once per cycle."""

    def __init__(self):
        self._bag = []
        self._fresh = True

    def reset(self):
        self._bag.clear()
        self._fresh = True

    def discard(self, track):
        """A track was played manually, so it shouldn't come up again this cycle."""
        self._bag = [t for t in self._bag if t is not track]

    def pick(self, candidates, current=None, refill=True):
        """Next track, or None when the cycle is over and `refill` is False."""
        live = {id(t) for t in candidates}
        self._bag = [t for t in self._bag if id(t) in live]
        if self._fresh or (refill and not self._bag):
            self._bag = [t for t in candidates if t is not current] or list(candidates)
            random.shuffle(self._bag)
            self._fresh = False
        return self._bag.pop() if self._bag else None


# ------------------------------------------------------------------ playlists (.m3u)
def parse_m3u(path: str) -> list:
    """Return local file paths from an .m3u/.m3u8; relative entries resolve against the file."""
    base = os.path.dirname(os.path.abspath(path))
    out = []
    with open(path, "r", encoding="utf-8-sig", errors="ignore") as f:
        for line in f:
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            if urlparse(line).scheme in ("http", "https", "ftp", "rtsp", "mms"):
                continue
            line = os.path.expanduser(line)
            out.append(line if os.path.isabs(line) else os.path.join(base, line))
    return out


def write_m3u(path: str, tracks) -> None:
    with open(path, "w", encoding="utf-8") as f:
        f.write("#EXTM3U\n")
        for t in tracks:
            f.write(f"#EXTINF:{int(t.duration)},{t.artist} - {t.title}\n{t.path}\n")


# ------------------------------------------------------------------ config
def load_config(path: str | None = None) -> dict:
    """Load saved settings; a missing or corrupt file just gives an empty dict."""
    path = path or CONFIG_PATH
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def save_config(cfg: dict, path: str | None = None) -> bool:
    """Write settings atomically (no half-written file if the app is killed mid-save).

    The file may hold tokens, so it is restricted to the current user where the OS allows.
    """
    path = path or CONFIG_PATH
    directory = os.path.dirname(path) or "."
    tmp = None
    try:
        fd, tmp = tempfile.mkstemp(prefix=".pmp-", suffix=".tmp", dir=directory)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(cfg, f, indent=2)
        try:
            os.chmod(tmp, 0o600)
        except OSError:
            pass
        os.replace(tmp, path)
        return True
    except OSError:
        if tmp and os.path.exists(tmp):
            try:
                os.remove(tmp)
            except OSError:
                pass
        return False
