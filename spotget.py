#!/usr/bin/env python3
"""
spotget - turn a Spotify track or album link into audio files (plus cover art).

Metadata comes from Spotify's public embed pages (no API key needed). Audio is
located on YouTube with yt-dlp, converted/tagged with ffmpeg, and albums are
packed into a zip.

Requires: yt-dlp, ffmpeg (or imageio-ffmpeg).
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import ssl
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
import zipfile
from dataclasses import dataclass, field
from typing import List, Optional, Tuple

__version__ = "1.0.0"

USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/124.0 Safari/537.36"
)
EMBED_URL = "https://open.spotify.com/embed/{kind}/{sid}"
SUPPORTED_KINDS = ("track", "album", "playlist")
FORMAT_EXT = {"mp3": "mp3", "m4a": "m4a", "opus": "opus", "original": ""}
AUDIO_EXTS = (".mp3", ".m4a", ".opus", ".webm", ".ogg", ".aac", ".flac", ".wav")
RESERVED_NAMES = {
    "CON", "PRN", "AUX", "NUL",
    *(f"COM{i}" for i in range(1, 10)),
    *(f"LPT{i}" for i in range(1, 10)),
}

QUIET = False
PROGRESS = False


# --------------------------------------------------------------------------- #
# Errors / output
# --------------------------------------------------------------------------- #

class SpotgetError(Exception):
    pass


def setup_console() -> None:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[attr-defined]
        except Exception:
            pass


def info(msg: str = "", end: str = "\n") -> None:
    if not QUIET:
        print(msg, end=end, flush=True)


def warn(msg: str) -> None:
    if not QUIET:
        print(f"warning: {msg}", file=sys.stderr, flush=True)


def error(msg: str) -> None:
    print(f"error: {msg}", file=sys.stderr, flush=True)


# --------------------------------------------------------------------------- #
# Small helpers
# --------------------------------------------------------------------------- #

def sanitize(name: str, max_len: int = 100) -> str:
    """Make a string safe to use as a Windows/POSIX filename."""
    name = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", name)
    name = re.sub(r"\s+", " ", name).strip(" .")
    if name.split(".")[0].upper() in RESERVED_NAMES:
        name = "_" + name
    if len(name) > max_len:
        name = name[:max_len].rstrip(" .")
    return name or "untitled"


def human_size(num: int) -> str:
    for unit in ("B", "KB", "MB", "GB"):
        if num < 1024 or unit == "GB":
            return f"{num:.0f} {unit}" if unit == "B" else f"{num:.1f} {unit}"
        num /= 1024.0
    return f"{num:.1f} GB"


def format_duration(seconds: float) -> str:
    seconds = int(round(seconds))
    return f"{seconds // 60}:{seconds % 60:02d}"


def ensure_dir(path: str) -> None:
    os.makedirs(path, exist_ok=True)


def display_path(path: str) -> str:
    return os.path.abspath(path)


class ProgressBar:
    """Single-line download bar, redrawn in place with carriage returns."""

    def __init__(self, label: str):
        self.label = " ".join(str(label).split())
        self.line_len = 0
        self.last_draw = 0.0

    def _fit_label(self, columns: int) -> str:
        width = max(18, min(45, columns - 60))
        if len(self.label) <= width:
            return self.label
        return self.label[: width - 3] + "..."

    def _draw(self, line: str) -> None:
        if not PROGRESS:
            return
        padding = max(0, self.line_len - len(line))
        sys.stdout.write("\r" + line + " " * padding)
        sys.stdout.flush()
        self.line_len = len(line)

    def _render(self, data: dict) -> str:
        columns = shutil.get_terminal_size((100, 20)).columns
        label = self._fit_label(columns)
        bar_width = 18
        downloaded = data.get("downloaded_bytes") or 0
        total = (
            data.get("total_bytes")
            or data.get("total_bytes_estimate")
            or 0
        )
        if total:
            pct = max(0, min(100, int(downloaded * 100 / total)))
            filled = int(round(bar_width * pct / 100.0))
            bar = "#" * filled + "-" * (bar_width - filled)
            pct_text = f"{pct:3d}%"
            size = f"{human_size(downloaded)}/{human_size(total)}"
        else:
            bar = "-" * bar_width
            pct_text = "  ?%"
            size = human_size(downloaded)
        speed = data.get("speed")
        speed_text = f"{human_size(int(speed))}/s" if speed else "---"
        return f"  {label}  [{bar}] {pct_text}  {size}  {speed_text}"

    def hook(self, data: dict) -> None:
        if not PROGRESS:
            return
        status = data.get("status")
        if status == "downloading":
            now = time.monotonic()
            if now - self.last_draw < 0.1:
                return
            self.last_draw = now
            self._draw(self._render(data))
        elif status == "finished":
            data = dict(data)
            if data.get("total_bytes"):
                data["downloaded_bytes"] = data["total_bytes"]
            self._draw(self._render(data))

    def note(self, text: str) -> None:
        if not PROGRESS:
            return
        columns = shutil.get_terminal_size((100, 20)).columns
        self._draw(f"  {self._fit_label(columns)}  {text}")

    def clear(self) -> None:
        if not PROGRESS or not self.line_len:
            return
        sys.stdout.write("\r" + " " * self.line_len + "\r")
        sys.stdout.flush()
        self.line_len = 0


def existing_output(stem: str, dest_dir: str, opt: "Options") -> Optional[str]:
    if opt.fmt == "original":
        return _existing_file(dest_dir, stem)
    path = os.path.join(dest_dir, f"{stem}.{FORMAT_EXT[opt.fmt]}")
    return path if is_audio_file(path) else None


def config_path() -> str:
    if os.name == "nt":
        base = os.environ.get("APPDATA") or os.path.expanduser("~")
        return os.path.join(base, "spotget", "config.json")
    base = os.environ.get("XDG_CONFIG_HOME") or os.path.join(
        os.path.expanduser("~"), ".config"
    )
    return os.path.join(base, "spotget", "config.json")


def load_config() -> dict:
    try:
        with open(config_path(), encoding="utf-8") as handle:
            data = json.load(handle)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def save_config(values: dict) -> str:
    path = config_path()
    data = load_config()
    data.update(values)
    ensure_dir(os.path.dirname(path))
    with open(path, "w", encoding="utf-8") as handle:
        json.dump(data, handle, ensure_ascii=False, indent=2)
        handle.write("\n")
    return path


def _windows_saved_env(name: str) -> str:
    """Read the value setx wrote, even if the current shell predates it."""
    if os.name != "nt":
        return ""
    try:
        import winreg

        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment") as key:
            value, _ = winreg.QueryValueEx(key, name)
            return str(value) if value else ""
    except (OSError, ImportError, ValueError):
        return ""


def resolve_out_dir(cli_value: Optional[str]) -> str:
    candidates = [
        cli_value,
        os.environ.get("SPOTGET_OUT"),
        load_config().get("out"),
        _windows_saved_env("SPOTGET_OUT"),
        "downloads",
    ]
    for value in candidates:
        if value and str(value).strip():
            return os.path.normpath(
                os.path.expandvars(os.path.expanduser(str(value).strip()))
            )
    return os.path.normpath("downloads")


def is_audio_file(path: str) -> bool:
    name = os.path.basename(path).lower()
    return (
        name.endswith(AUDIO_EXTS)
        and not name.endswith((".part", ".ytdl"))
        and os.path.isfile(path)
        and os.path.getsize(path) > 0
    )


# --------------------------------------------------------------------------- #
# Spotify metadata (public embed pages, no key)
# --------------------------------------------------------------------------- #

@dataclass
class Track:
    title: str
    artists: str
    duration_ms: int = 0
    spotify_id: str = ""


@dataclass
class Entity:
    kind: str
    spotify_id: str
    title: str
    artists: str
    cover_url: str
    tracks: List[Track] = field(default_factory=list)
    release_date: str = ""
    source_url: str = ""


def _ssl_context() -> ssl.SSLContext:
    try:
        import certifi  # type: ignore

        return ssl.create_default_context(cafile=certifi.where())
    except Exception:
        return ssl.create_default_context()


def http_bytes(url: str, attempts: int = 3) -> Tuple[bytes, str]:
    context = _ssl_context()
    last_error = None
    for attempt in range(1, attempts + 1):
        req = urllib.request.Request(
            url,
            headers={
                "User-Agent": USER_AGENT,
                "Accept": "*/*",
                "Accept-Encoding": "identity",
                "Accept-Language": "en-US,en;q=0.9",
            },
        )
        try:
            with urllib.request.urlopen(req, timeout=30, context=context) as resp:
                return resp.read(), resp.headers.get("Content-Type", "")
        except urllib.error.HTTPError as exc:
            last_error = f"HTTP {exc.code}"
            if exc.code not in (429, 500, 502, 503, 504):
                break
        except urllib.error.URLError as exc:
            last_error = f"network error: {exc.reason}"
        except TimeoutError:
            last_error = "request timed out"
        if attempt < attempts:
            time.sleep(attempt)
    raise SpotgetError(f"could not fetch {url} ({last_error})")


def http_text(url: str) -> str:
    data, _ = http_bytes(url)
    return data.decode("utf-8", "replace")


def parse_spotify_url(text: str) -> Tuple[str, str]:
    text = text.strip()
    match = re.match(r"^spotify:(track|album|playlist):([A-Za-z0-9]{22})$", text)
    if match:
        return match.group(1), match.group(2)
    match = re.search(
        r"(?:^|/)(track|album|playlist)/([A-Za-z0-9]{22})(?:[/?#]|$)", text
    )
    if match:
        return match.group(1), match.group(2)
    raise SpotgetError(
        f"not a Spotify track or album link: {text}\n"
        "  expected e.g. https://open.spotify.com/track/<id> or .../album/<id>"
    )


def _entity_from_page(html: str) -> dict:
    match = re.search(
        r'<script id="__NEXT_DATA__" type="application/json">(.*?)</script>',
        html,
        re.S,
    )
    if not match:
        raise SpotgetError("unexpected Spotify page (metadata not found)")
    data = json.loads(match.group(1))

    try:
        entity = data["props"]["pageProps"]["state"]["data"]["entity"]
        if entity:
            return entity
    except (KeyError, TypeError):
        pass

    # Fallback: depth-first search for the entity object.
    stack = [data]
    best = None
    while stack:
        node = stack.pop()
        if isinstance(node, dict):
            if (
                node.get("type") in SUPPORTED_KINDS
                and node.get("name")
                and ("uri" in node or "id" in node)
            ):
                if best is None or len(node) > len(best):
                    best = node
            stack.extend(node.values())
        elif isinstance(node, list):
            stack.extend(node)
    if not best:
        raise SpotgetError("could not read Spotify metadata for this link")
    return best


def _cover_url(entity: dict) -> str:
    candidates = []
    visual = entity.get("visualIdentity") or {}
    candidates.extend(visual.get("image") or [])
    cover_art = entity.get("coverArt") or {}
    candidates.extend(cover_art.get("sources") or [])
    candidates = [c for c in candidates if c.get("url")]
    if not candidates:
        return ""
    return max(
        candidates,
        key=lambda c: c.get("maxWidth") or c.get("width") or 0,
    )["url"]


def _release_date(entity: dict) -> str:
    value = entity.get("releaseDate")
    if isinstance(value, dict):
        return (value.get("isoString") or "")[:10]
    if isinstance(value, str):
        return value[:10]
    return ""


def fetch_entity(kind: str, spotify_id: str) -> Entity:
    html = http_text(EMBED_URL.format(kind=kind, sid=spotify_id))
    page = _entity_from_page(html)

    title = page.get("title") or page.get("name") or "Unknown"
    artists = ", ".join(
        a.get("name", "").strip()
        for a in (page.get("artists") or [])
        if a.get("name")
    )

    if kind == "track":
        artists = artists or page.get("subtitle", "")
        return Entity(
            kind="track",
            spotify_id=spotify_id,
            title=title,
            artists=artists,
            cover_url=_cover_url(page),
            tracks=[Track(title, artists, page.get("duration") or 0, spotify_id)],
            release_date=_release_date(page),
            source_url=f"https://open.spotify.com/track/{spotify_id}",
        )

    collection_artist = page.get("subtitle", "") if kind == "album" else ""
    tracks: List[Track] = []
    for item in page.get("trackList") or []:
        uri = item.get("uri") or ""
        track_id = uri.rsplit(":", 1)[-1] if uri.startswith("spotify:track:") else ""
        tracks.append(
            Track(
                title=item.get("title") or item.get("name") or "Unknown track",
                artists=item.get("subtitle") or collection_artist,
                duration_ms=item.get("duration") or 0,
                spotify_id=track_id,
            )
        )

    return Entity(
        kind=kind,
        spotify_id=spotify_id,
        title=title,
        artists=collection_artist,
        cover_url=_cover_url(page),
        tracks=tracks,
        release_date=_release_date(page),
        source_url=f"https://open.spotify.com/{kind}/{spotify_id}",
    )


def download_cover(url: str, dest: str) -> str:
    data, _ = http_bytes(url)
    if not data:
        raise SpotgetError("Spotify returned an empty cover image")
    with open(dest, "wb") as handle:
        handle.write(data)
    return dest


# --------------------------------------------------------------------------- #
# yt-dlp audio sourcing
# --------------------------------------------------------------------------- #

_YTDLP = None


def ytdlp():
    global _YTDLP
    if _YTDLP is None:
        try:
            import yt_dlp  # type: ignore
        except ImportError as exc:
            raise SpotgetError(
                "yt-dlp is not installed.\n"
                "  run: python -m pip install -r requirements.txt"
            ) from exc
        _YTDLP = yt_dlp
    return _YTDLP


def _ydl_options(**extra) -> dict:
    options = {
        "quiet": True,
        "no_warnings": True,
        "noprogress": True,
        "noplaylist": True,
        "retries": 2,
        "extractor_retries": 2,
        "socket_timeout": 25,
        "cachedir": False,
        "windowsfilenames": True,
        "overwrites": True,
    }
    options.update(extra)
    return options


def yt_search(query: str) -> List[dict]:
    module = ytdlp()
    options = _ydl_options(extract_flat=True, noplaylist=True)
    try:
        with module.YoutubeDL(options) as ydl:
            result = ydl.extract_info(f"ytsearch5:{query}", download=False)
    except Exception as exc:  # yt-dlp raises many exception types
        raise SpotgetError(f"search failed: {exc}") from exc
    return [entry for entry in (result or {}).get("entries") or [] if entry]


def yt_download(url: str, tmpdir: str, progress: Optional[ProgressBar] = None) -> dict:
    module = ytdlp()
    options = _ydl_options(
        format="bestaudio/best",
        outtmpl=os.path.join(tmpdir, "%(id)s.%(ext)s"),
    )
    if progress is not None:
        options["progress_hooks"] = [progress.hook]
    with module.YoutubeDL(options) as ydl:
        return ydl.extract_info(url, download=True)


def _query_artist(track: Track) -> str:
    # "Daft Punk, Pharrell Williams" -> "Daft Punk" (better search results).
    return track.artists.split(",")[0].strip()


def _tokens(text: str) -> set:
    text = text.lower()
    text = re.sub(r"\([^)]*\)|\[[^\]]*\]", " ", text)
    text = re.sub(r"[^a-z0-9]+", " ", text)
    return {word for word in text.split() if len(word) > 1}


_NOISE = (
    "live", "cover", "remix", "sped up", "slowed", "reverb", "nightcore",
    "8d", "bass boosted", "instrumental", "karaoke", "reaction", "tutorial",
    "parody", "tribute",
)


def match_score(entry: dict, track: Track) -> float:
    entry_title = (entry.get("title") or "").lower()
    channel = (entry.get("channel") or entry.get("uploader") or "").lower()

    duration_score = 0.35
    if track.duration_ms and entry.get("duration"):
        target = track.duration_ms / 1000.0
        diff = abs(float(entry["duration"]) - target)
        duration_score = max(0.0, 1.0 - diff / max(45.0, target * 0.4))

    tokens = _tokens(track.title)
    if tokens:
        hits = sum(1 for token in tokens if token in entry_title)
        title_score = hits / len(tokens)
    else:
        title_score = 0.4

    score = 0.65 * duration_score + 0.35 * title_score
    artist = _query_artist(track).lower()
    if artist and (artist in entry_title or artist in channel):
        score += 0.08
    for word in _NOISE:
        if word in entry_title and word not in track.title.lower():
            score -= 0.12
    return score


def _audio_in(tmpdir: str) -> Optional[str]:
    files = [
        os.path.join(tmpdir, name)
        for name in os.listdir(tmpdir)
        if is_audio_file(os.path.join(tmpdir, name))
    ]
    if not files:
        return None
    return max(files, key=os.path.getsize)


def _clear_tmp(tmpdir: str) -> None:
    for name in os.listdir(tmpdir):
        try:
            os.remove(os.path.join(tmpdir, name))
        except OSError:
            pass


def fetch_audio(
    track: Track, tmpdir: str, progress: Optional[ProgressBar] = None
) -> Tuple[str, dict]:
    """Find the best matching YouTube source and download its audio."""
    queries = [f"{_query_artist(track)} - {track.title}".strip(" -")]
    alt = f"{track.title} {_query_artist(track)} audio".strip()
    if alt and alt not in queries:
        queries.append(alt)

    ranked: List[Tuple[float, dict]] = []
    seen = set()
    for query in queries:
        entries = yt_search(query)
        for entry in entries:
            entry_id = entry.get("id")
            if not entry_id or entry_id in seen:
                continue
            seen.add(entry_id)
            ranked.append((match_score(entry, track), entry))
        if ranked and max(score for score, _ in ranked) >= 0.3:
            break

    ranked.sort(key=lambda pair: pair[0], reverse=True)
    if not ranked:
        raise SpotgetError("no matching audio found")

    last_error: Optional[Exception] = None
    for _, entry in ranked[:3]:
        url = (
            entry.get("webpage_url")
            or entry.get("url")
            or f"https://www.youtube.com/watch?v={entry.get('id')}"
        )
        try:
            metadata = yt_download(url, tmpdir, progress)
            audio = _audio_in(tmpdir)
            if not audio:
                raise SpotgetError("download produced no audio file")
            return audio, metadata
        except Exception as exc:
            last_error = exc
            _clear_tmp(tmpdir)
    raise SpotgetError(f"could not download audio ({last_error})")


# --------------------------------------------------------------------------- #
# ffmpeg conversion + tagging
# --------------------------------------------------------------------------- #

_FFMPEG: Optional[str] = None


def ffmpeg_exe() -> Optional[str]:
    global _FFMPEG
    if _FFMPEG is None:
        system = shutil.which("ffmpeg")
        if system:
            _FFMPEG = system
        else:
            try:
                import imageio_ffmpeg  # type: ignore

                _FFMPEG = imageio_ffmpeg.get_ffmpeg_exe()
            except Exception:
                _FFMPEG = ""
    return _FFMPEG or None


def convert_audio(
    raw: str,
    dest: str,
    fmt: str,
    bitrate: str,
    metadata: dict,
    cover: Optional[str],
) -> None:
    ffmpeg = ffmpeg_exe()
    if not ffmpeg:
        raise SpotgetError(
            "ffmpeg not found. Install ffmpeg, or run:\n"
            "  python -m pip install imageio-ffmpeg"
        )

    cmd = [ffmpeg, "-y", "-hide_banner", "-loglevel", "error", "-i", raw]
    has_cover = bool(cover and os.path.isfile(cover) and fmt in ("mp3", "m4a"))
    if has_cover:
        cmd += [
            "-i", cover,
            "-map", "0:a:0",
            "-map", "1:v:0",
            "-c:v", "mjpeg",
        ]
        if fmt == "m4a":
            cmd += ["-disposition:v", "attached_pic"]
        else:
            cmd += [
                "-metadata:s:v", "title=Album cover",
                "-metadata:s:v", "comment=Cover (front)",
            ]
    else:
        cmd += ["-map", "0:a:0"]

    cmd += ["-map_metadata", "-1"]

    if fmt == "mp3":
        cmd += ["-c:a", "libmp3lame", "-b:a", bitrate or "320k",
                "-id3v2_version", "3"]
    elif fmt == "m4a":
        cmd += ["-c:a", "aac", "-b:a", bitrate or "256k",
                "-movflags", "+faststart"]
    elif fmt == "opus":
        cmd += ["-c:a", "libopus", "-b:a", bitrate or "160k"]
    else:
        raise SpotgetError(f"unsupported output format: {fmt}")

    for key, value in metadata.items():
        if value:
            cmd += ["-metadata", f"{key}={value}"]
    cmd.append(dest)

    proc = subprocess.run(
        cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=False
    )
    if (
        proc.returncode != 0
        or not os.path.isfile(dest)
        or os.path.getsize(dest) == 0
    ):
        detail = proc.stderr.decode("utf-8", "replace").strip()
        raise SpotgetError("ffmpeg conversion failed" + (f": {detail[-300:]}" if detail else ""))


# --------------------------------------------------------------------------- #
# Download orchestration
# --------------------------------------------------------------------------- #

@dataclass
class Options:
    out: str = "downloads"
    fmt: str = "mp3"
    bitrate: str = ""
    cover: bool = True
    cover_only: bool = False
    zip_albums: bool = True
    keep: bool = False


def _existing_file(dest_dir: str, stem: str) -> Optional[str]:
    for ext in AUDIO_EXTS:
        path = os.path.join(dest_dir, stem + ext)
        if is_audio_file(path):
            return path
    return None


def download_one(
    track: Track,
    stem: str,
    dest_dir: str,
    opt: Options,
    metadata: dict,
    cover: Optional[str],
    progress: Optional[ProgressBar] = None,
) -> Tuple[str, bool]:
    ext = FORMAT_EXT[opt.fmt]
    if ext:
        dest = os.path.join(dest_dir, f"{stem}.{ext}")
        if is_audio_file(dest):
            return dest, True
    else:
        existing = _existing_file(dest_dir, stem)
        if existing:
            return existing, True

    with tempfile.TemporaryDirectory(prefix="spotget-") as tmpdir:
        raw, yt_info = fetch_audio(track, tmpdir, progress)

        if opt.fmt == "original":
            if progress:
                progress.note("saving...")
            dest = os.path.join(
                dest_dir, stem + os.path.splitext(raw)[1].lower()
            )
            shutil.move(raw, dest)
        else:
            if progress:
                progress.note("converting...")
            dest = os.path.join(dest_dir, f"{stem}.{ext}")
            convert_audio(raw, dest, opt.fmt, opt.bitrate, metadata, cover)

    if progress:
        progress.clear()
    if not QUIET and track.duration_ms and yt_info.get("duration"):
        expected = track.duration_ms / 1000.0
        actual = float(yt_info["duration"])
        if abs(actual - expected) > 25:
            warn(
                f"source length {format_duration(actual)} differs from Spotify "
                f"{format_duration(expected)} for \"{track.title}\""
            )
    return dest, False


def _write_playlist(folder: str, files: List[Tuple[Track, str]]) -> str:
    path = os.path.join(folder, "playlist.m3u")
    lines = ["#EXTM3U"]
    for track, file_path in files:
        seconds = int(round(track.duration_ms / 1000.0)) if track.duration_ms else -1
        label = f"{track.artists} - {track.title}" if track.artists else track.title
        lines.append(f"#EXTINF:{seconds},{label}")
        lines.append(os.path.basename(file_path))
    with open(path, "w", encoding="utf-8") as handle:
        handle.write("\n".join(lines) + "\n")
    return path


def _write_album_json(entity: Entity, folder: str, files: List[Tuple[Track, str]]) -> str:
    path = os.path.join(folder, "album.json")
    payload = {
        "name": entity.title,
        "artists": entity.artists,
        "release_date": entity.release_date,
        "source": entity.source_url,
        "cover": "cover.jpg" if os.path.isfile(os.path.join(folder, "cover.jpg")) else None,
        "tracks": [
            {
                "position": index,
                "title": track.title,
                "artists": track.artists,
                "duration_ms": track.duration_ms,
                "file": os.path.basename(file_path) if file_path else None,
            }
            for index, (track, file_path) in enumerate(files, 1)
        ],
    }
    with open(path, "w", encoding="utf-8") as handle:
        json.dump(payload, handle, ensure_ascii=False, indent=2)
        handle.write("\n")
    return path


def make_zip(folder: str, zip_path: str) -> None:
    partial = zip_path + ".part"
    try:
        with zipfile.ZipFile(partial, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as archive:
            for current, _, filenames in os.walk(folder):
                for filename in sorted(filenames):
                    full = os.path.join(current, filename)
                    relative = os.path.relpath(full, os.path.dirname(folder))
                    archive.write(full, relative)
        os.replace(partial, zip_path)
    except Exception:
        try:
            os.remove(partial)
        except OSError:
            pass
        raise


def print_entity(entity: Entity) -> None:
    label = entity.kind.capitalize()
    artist = f" - {entity.artists}" if entity.artists else ""
    info(f"{label}: {entity.title}{artist}")
    info(f"Tracks: {len(entity.tracks)}")
    if entity.cover_url:
        info(f"Cover: {entity.cover_url}")
    for index, track in enumerate(entity.tracks, 1):
        length = (
            f" ({format_duration(track.duration_ms / 1000)})"
            if track.duration_ms
            else ""
        )
        info(f"  {index:>3}. {track.title}{length}")


def _save_cover(entity: Entity, dest: str) -> Optional[str]:
    if not entity.cover_url:
        warn(f"no cover art available for \"{entity.title}\"")
        return None
    try:
        download_cover(entity.cover_url, dest)
        return dest
    except SpotgetError as exc:
        warn(f"cover download failed: {exc}")
        return None


def process_track(entity: Entity, opt: Options) -> int:
    track = entity.tracks[0]
    ensure_dir(opt.out)
    stem = sanitize(
        f"{track.artists} - {track.title}" if track.artists else track.title
    )

    cover = None
    if opt.cover or opt.cover_only:
        cover = _save_cover(entity, os.path.join(opt.out, stem + ".jpg"))

    if opt.cover_only:
        if cover:
            info(f"Cover: {display_path(cover)}")
            return 0
        return 1

    info(f"Downloading: {track.artists} - {track.title}")
    metadata = {
        "title": track.title,
        "artist": track.artists,
        "date": entity.release_date,
    }
    prior = existing_output(stem, opt.out, opt)
    bar = (
        ProgressBar(f"{track.artists} - {track.title}")
        if (PROGRESS and not prior)
        else None
    )
    if bar:
        bar.note("searching...")
    path, skipped = download_one(
        track, stem, opt.out, opt, metadata, cover, progress=bar
    )
    if bar:
        bar.clear()
    info(f"{'Exists' if skipped else 'Saved'}: {display_path(path)} ({human_size(os.path.getsize(path))})")
    return 0


def process_collection(entity: Entity, opt: Options) -> int:
    if not entity.tracks:
        raise SpotgetError(
            f"no tracks found in this {entity.kind} (private or region-locked?)"
        )

    if entity.kind == "album" and len(entity.tracks) >= 100:
        warn(
            "Spotify's public page caps at 100 tracks; this album may be "
            "truncated (very large deluxe editions)."
        )
    if entity.kind == "playlist" and len(entity.tracks) >= 50:
        warn("Spotify's public page only exposes the first 50 playlist tracks.")

    base = sanitize(
        f"{entity.artists} - {entity.title}" if entity.artists else entity.title
    )
    folder = os.path.join(opt.out, base)
    ensure_dir(folder)

    artist = f" - {entity.artists}" if entity.artists else ""
    info(f"{entity.kind.capitalize()}: {entity.title}{artist} ({len(entity.tracks)} tracks)")

    cover = None
    if opt.cover or opt.cover_only:
        cover = _save_cover(entity, os.path.join(folder, "cover.jpg"))

    if opt.cover_only:
        if cover:
            info(f"Cover: {display_path(cover)}")
            return 0
        return 1

    total = len(entity.tracks)
    width = max(2, len(str(total)))
    downloaded: List[Tuple[Track, str]] = []
    failed: List[Track] = []

    for index, track in enumerate(entity.tracks, 1):
        stem = f"{index:0{width}d} - {sanitize(track.title)}"
        label = f"[{index}/{total}] {track.title}"
        metadata = {
            "title": track.title,
            "artist": track.artists,
            "album": entity.title,
            "album_artist": entity.artists,
            "track": f"{index}/{total}",
            "date": entity.release_date,
        }
        prior = existing_output(stem, folder, opt)
        bar = ProgressBar(label) if (PROGRESS and not prior) else None
        if bar:
            bar.note("searching...")
        elif not PROGRESS:
            info(f"  {label} ... ", end="")
        try:
            path, skipped = download_one(
                track, stem, folder, opt, metadata, cover, progress=bar
            )
            size = human_size(os.path.getsize(path))
            if bar:
                bar.clear()
            if PROGRESS:
                info(f"  {label} ... {'exists' if skipped else 'ok'} ({size})")
            else:
                info(f"{'exists' if skipped else 'ok'} ({size})")
            downloaded.append((track, path))
        except Exception as exc:
            if bar:
                bar.clear()
            if PROGRESS:
                info(f"  {label} ... FAILED - {exc}")
            else:
                info(f"FAILED - {exc}")
            failed.append(track)

    if not downloaded:
        raise SpotgetError(f"all {total} track(s) failed")

    _write_playlist(folder, downloaded)
    if entity.kind == "album":
        _write_album_json(entity, folder, downloaded)

    if entity.kind == "album" and opt.zip_albums:
        zip_path = os.path.join(opt.out, base + ".zip")
        make_zip(folder, zip_path)
        if not opt.keep:
            shutil.rmtree(folder, ignore_errors=True)
        info(f"Zip: {display_path(zip_path)} ({human_size(os.path.getsize(zip_path))})")
    else:
        info(f"Folder: {display_path(folder)}")

    if failed:
        warn(f"{len(failed)} of {total} track(s) could not be downloaded")
        for track in failed:
            warn(f"  - {track.title}")
        return len(failed)
    return 0


# --------------------------------------------------------------------------- #
# CLI
# --------------------------------------------------------------------------- #

def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="spotget",
        description="Download Spotify tracks/albums as tagged audio, with album covers.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=(
            "examples:\n"
            "  python spotget.py https://open.spotify.com/track/4cOdK2wGLETKBW3PvgPWqT\n"
            "  python spotget.py https://open.spotify.com/album/4m2880jivSbbyEGAKfITCa\n"
            "  python spotget.py --cover-only <link>\n"
            "  python spotget.py -f m4a -o C:\\Music <album link>\n"
            "  python spotget.py --set-dir C:\\Users\\me\\Downloads\n\n"
            "audio is sourced from YouTube via yt-dlp; use only for content you\n"
            "have the rights to download. Metadata/cover come from Spotify."
        ),
    )
    parser.add_argument("urls", nargs="*", metavar="URL",
                        help="Spotify track or album link (playlists also work, first 50)")
    parser.add_argument("-o", "--out", default=None,
                        help="output directory (default: saved default, $SPOTGET_OUT, or ./downloads)")
    parser.add_argument("--set-dir", metavar="DIR", default=None,
                        help="save DIR as the default download folder and exit")
    parser.add_argument("--show-config", action="store_true",
                        help="show the saved default folder and config file path")
    parser.add_argument("-f", "--format", choices=list(FORMAT_EXT), default="mp3",
                        help="audio format (default: mp3)")
    parser.add_argument("-b", "--bitrate", default=None,
                        help="bitrate, e.g. 320k (defaults: mp3 320k, m4a 256k, opus 160k)")
    parser.add_argument("--cover-only", action="store_true",
                        help="download just the cover art")
    parser.add_argument("--no-cover", action="store_true",
                        help="skip cover art and cover embedding")
    parser.add_argument("--no-zip", action="store_true",
                        help="keep album folders instead of creating a zip")
    parser.add_argument("--keep", action="store_true",
                        help="keep the album folder after zipping")
    parser.add_argument("-q", "--quiet", action="store_true",
                        help="only print errors and warnings")
    parser.add_argument("--no-progress", action="store_true",
                        help="disable the per-track progress bar")
    parser.add_argument("--dry-run", action="store_true",
                        help="show what would be downloaded")
    parser.add_argument("--version", action="version",
                        version=f"%(prog)s {__version__}")
    return parser


def main(argv: Optional[List[str]] = None) -> int:
    global QUIET, PROGRESS

    setup_console()
    parser = build_parser()
    args = parser.parse_args(argv)
    QUIET = args.quiet
    force_progress = os.environ.get("SPOTGET_PROGRESS", "").strip().lower()
    if args.quiet or args.no_progress:
        PROGRESS = False
    elif force_progress in ("1", "true", "yes", "on"):
        PROGRESS = True
    elif force_progress in ("0", "false", "no", "off"):
        PROGRESS = False
    else:
        PROGRESS = sys.stdout.isatty()

    if args.set_dir is not None:
        if not args.set_dir.strip():
            parser.error("--set-dir requires a directory")
        target = os.path.normpath(
            os.path.abspath(
                os.path.expandvars(os.path.expanduser(args.set_dir.strip()))
            )
        )
        try:
            ensure_dir(target)
            path = save_config({"out": target})
        except OSError as exc:
            error(f"could not set download directory: {exc}")
            return 1
        info(f"Default download directory: {target}")
        info(f"Config saved: {path}")
        return 0

    if args.show_config:
        saved = load_config().get("out")
        info(f"Config file: {config_path()}")
        info(f"Saved default: {saved or '(not set)'}")
        info(f"Resolved now: {display_path(resolve_out_dir(None))}")
        return 0

    if not args.urls:
        parser.error("at least one Spotify URL is required (or use --set-dir)")

    if args.cover_only and args.no_cover:
        parser.error("--cover-only and --no-cover cannot be used together")
    if args.bitrate and not re.fullmatch(r"\d{2,3}k?", args.bitrate):
        parser.error("--bitrate must look like 192k or 320")
    bitrate = args.bitrate or ""
    if bitrate and not bitrate.endswith("k"):
        bitrate += "k"

    out_dir = resolve_out_dir(args.out)
    opt = Options(
        out=out_dir,
        fmt=args.format,
        bitrate=bitrate,
        cover=not args.no_cover,
        cover_only=args.cover_only,
        zip_albums=not args.no_zip,
        keep=args.keep,
    )

    if not args.dry_run:
        info(f"Output: {display_path(out_dir)}")

    failures = 0
    for raw_url in args.urls:
        try:
            kind, spotify_id = parse_spotify_url(raw_url)
            entity = fetch_entity(kind, spotify_id)
            if args.dry_run:
                print_entity(entity)
                continue
            if entity.kind == "track":
                failures += process_track(entity, opt)
            else:
                failures += process_collection(entity, opt)
        except SpotgetError as exc:
            error(str(exc))
            failures += 1
        except KeyboardInterrupt:
            print("\ninterrupted", file=sys.stderr)
            return 130
        except Exception as exc:  # keep the CLI clean; debug with SPOTGET_DEBUG=1
            if os.environ.get("SPOTGET_DEBUG"):
                raise
            error(f"unexpected error: {exc}")
            failures += 1

    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
