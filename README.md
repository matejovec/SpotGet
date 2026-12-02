# SpotGet

[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)
[![Python 3.9+](https://img.shields.io/badge/python-3.9%2B-blue.svg)](https://www.python.org/)

A lightweight command-line tool that turns a public Spotify **track** or **album**
link into tagged audio files.

- **Track link** → one tagged audio file plus its cover.
- **Album link** → every track, numbered and tagged, with `cover.jpg`,
  `playlist.m3u`, and `album.json`, packed into a single `.zip`.
- **Cover-only mode** → just the artwork.
- No Spotify account, API key, or developer app required.
- Live per-track progress bars, resume support, and a configurable output folder.
- Works on **Windows, Linux, and macOS**.

Audio is located on YouTube with [yt-dlp](https://github.com/yt-dlp/yt-dlp) and
converted/tagged with ffmpeg. Spotify is used for metadata and cover art only —
Spotify streams themselves are DRM-protected and are not downloaded.

---

## Contents

- [Requirements](#requirements)
- [Install](#install)
  - [Windows](#windows)
  - [Linux](#linux)
  - [macOS](#macos)
- [Quick start](#quick-start)
- [All commands](#all-commands)
- [Options](#options)
- [Output layout](#output-layout)
- [Download folder and configuration](#download-folder-and-configuration)
- [Progress bar](#progress-bar)
- [How it works](#how-it-works)
- [Supported links](#supported-links)
- [Troubleshooting](#troubleshooting)
- [Notes and limitations](#notes-and-limitations)
- [License](#license)

---

## Requirements

- **Python 3.9 or newer**
- **Git** (only to clone the repo)
- Internet access
- **ffmpeg** — recommended, but optional. If `ffmpeg` is not installed,
  `imageio-ffmpeg` provides a bundled binary automatically.
- `yt-dlp` and `certifi` — installed from `requirements.txt`.

---

## Install

### Windows

Requires Python from [python.org](https://www.python.org/downloads/) (tick
“Add python.exe to PATH” during setup) and Git for Windows.

```powershell
git clone https://github.com/matejovec/SpotGet.git
cd SpotGet

py -3 -m venv .venv
.\.venv\Scripts\Activate.ps1

python -m pip install --upgrade pip
python -m pip install -r requirements.txt
```

If PowerShell blocks the activation script:

```powershell
Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass
.\.venv\Scripts\Activate.ps1
```

Or skip activation entirely and use the venv's Python directly:

```powershell
.\.venv\Scripts\python.exe spotget.py --help
```

### Linux

Debian / Ubuntu:

```bash
sudo apt update
sudo apt install -y python3 python3-venv python3-pip ffmpeg

git clone https://github.com/matejovec/SpotGet.git
cd SpotGet

python3 -m venv .venv
source .venv/bin/activate

python -m pip install --upgrade pip
python -m pip install -r requirements.txt
```

Fedora:

```bash
sudo dnf install -y python3 python3-pip ffmpeg   # ffmpeg may need RPM Fusion
```

Arch:

```bash
sudo pacman -S --needed python python-pip ffmpeg
```

Then use the same clone/venv steps as above.

- Installing the distro `ffmpeg` package is recommended but **not required** —
  `imageio-ffmpeg` installs a static binary if no system ffmpeg is found.
- Do **not** run `pip install` with `sudo`. Use the virtual environment.
- If `python3 -m venv` fails with an `ensurepip` error, install `python3-venv`
  (Debian/Ubuntu) and try again.

### macOS

```bash
brew install python ffmpeg

git clone https://github.com/matejovec/SpotGet.git
cd SpotGet

python3 -m venv .venv
source .venv/bin/activate

python -m pip install --upgrade pip
python -m pip install -r requirements.txt
```

### Updating

```bash
git pull
python -m pip install -r requirements.txt
```

Updating matters most for **yt-dlp**, since YouTube changes frequently.

---

## Quick start

From inside the project folder, with the virtual environment activated:

**Windows**

```powershell
python spotget.py "https://open.spotify.com/track/4cOdK2wGLETKBW3PvgPWqT"
```

**Linux / macOS**

```bash
python3 spotget.py "https://open.spotify.com/track/4cOdK2wGLETKBW3PvgPWqT"
```

Or, after `chmod +x spotget.py`, run it directly:

```bash
./spotget.py "https://open.spotify.com/album/4m2880jivSbbyEGAKfITCa"
```

On Windows, `python` is usually correct; on Linux/macOS outside a virtualenv use
`python3`. Inside an activated virtualenv, `python` works everywhere.

---

## All commands

Replace `python` with `python3` on Linux/macOS if you are not inside the
virtualenv.

```bash
# ── Basic downloads ──────────────────────────────────────────────────────────

# Download a single track (MP3 + cover)
python spotget.py "https://open.spotify.com/track/<track-id>"

# Download a whole album as a ZIP
python spotget.py "https://open.spotify.com/album/<album-id>"

# Download several links in one run (processed in order)
python spotget.py "<link-1>" "<link-2>" "<link-3>"

# Download only the cover art
python spotget.py --cover-only "https://open.spotify.com/album/<album-id>"

# ── Format and quality ───────────────────────────────────────────────────────

# M4A (AAC) instead of MP3
python spotget.py -f m4a "https://open.spotify.com/album/<album-id>"

# Opus
python spotget.py -f opus "https://open.spotify.com/album/<album-id>"

# Keep the original source stream (no re-encode, usually .webm/.m4a)
python spotget.py -f original "https://open.spotify.com/track/<track-id>"

# Custom bitrate
python spotget.py -f mp3 -b 192k "https://open.spotify.com/album/<album-id>"
python spotget.py -f m4a -b 256k "https://open.spotify.com/album/<album-id>"

# ── Output locations ─────────────────────────────────────────────────────────

# Custom output folder for this run
python spotget.py -o "D:\Music\Spotify" "https://open.spotify.com/album/<id>"   # Windows
python spotget.py -o ~/Music/Spotify "https://open.spotify.com/album/<id>"       # Linux/macOS

# Save a default output folder (works immediately, no new terminal needed)
python spotget.py --set-dir "D:\Music\Spotify"     # Windows
python spotget.py --set-dir ~/Music/Spotify        # Linux/macOS

# Show the saved default and the config file location
python spotget.py --show-config

# ── Album packaging ──────────────────────────────────────────────────────────

# Keep the album folder instead of creating a ZIP
python spotget.py --no-zip "https://open.spotify.com/album/<album-id>"

# Create the ZIP and also keep the folder
python spotget.py --keep "https://open.spotify.com/album/<album-id>"

# ── Artwork ──────────────────────────────────────────────────────────────────

# Skip cover download and cover embedding
python spotget.py --no-cover "https://open.spotify.com/album/<album-id>"

# ── Output and diagnostics ───────────────────────────────────────────────────

# Preview metadata, track list, and cover URL without downloading anything
python spotget.py --dry-run "https://open.spotify.com/album/<album-id>"

# Disable the live progress bar
python spotget.py --no-progress "https://open.spotify.com/album/<album-id>"

# Only errors and warnings
python spotget.py --quiet "https://open.spotify.com/album/<album-id>"

# Help and version
python spotget.py --help
python spotget.py --version
```

### One-off environment override

```powershell
# Windows PowerShell — current session only
$env:SPOTGET_OUT = "D:\Music\Spotify"
python spotget.py "<link>"
```

```bash
# Linux / macOS — current shell only
export SPOTGET_OUT="$HOME/Music/Spotify"
python3 spotget.py "<link>"
```

Add the `export` line to `~/.bashrc`, `~/.zshrc`, or `~/.config/fish/config.fish`
to make it permanent. On Windows, `setx SPOTGET_OUT "D:\Music\Spotify"` makes it
permanent for new terminals.

---

## Options

| Option | Description |
| --- | --- |
| `URL ...` | One or more Spotify track/album links (playlists also work — see limitations). |
| `-o, --out DIR` | Output folder for this run. Supports `~` and environment variables. |
| `--set-dir DIR` | Save `DIR` as the default download folder and exit. |
| `--show-config` | Show the saved default folder and config file path. |
| `-f, --format {mp3,m4a,opus,original}` | Output format (default: `mp3`). |
| `-b, --bitrate RATE` | Bitrate such as `320k` or `192k`. Defaults: MP3 320k, M4A 256k, Opus 160k. |
| `--cover-only` | Download only the cover art. |
| `--no-cover` | Skip cover download and embedding. |
| `--no-zip` | Keep the album as a folder instead of creating a ZIP. |
| `--keep` | Keep the album folder after creating the ZIP. |
| `--no-progress` | Disable the per-track progress bar. |
| `--dry-run` | Print metadata and cover URL; download nothing. |
| `-q, --quiet` | Only print errors and warnings. |
| `-h, --help` | Show help. |
| `--version` | Show the version. |

Cover art is embedded into **MP3** and **M4A** files. For `opus` and `original`,
the cover is still saved to disk but not embedded.

---

## Output layout

Default output is `./downloads` (relative to where you run the command), unless
a default was saved with `--set-dir` or set via `SPOTGET_OUT`.

### Single track

```text
downloads/
  Daft Punk - Get Lucky.mp3
  Daft Punk - Get Lucky.jpg      # skip with --no-cover
```

### Album

```text
downloads/
  Daft Punk - Random Access Memories.zip
```

Inside the ZIP:

```text
Daft Punk - Random Access Memories/
  01 - Give Life Back to Music.mp3
  02 - The Game of Love.mp3
  ...
  13 - Contact.mp3
  cover.jpg
  playlist.m3u
  album.json
```

`playlist.m3u` can be opened by most music players. `album.json` contains the
album metadata, source URL, and the downloaded track list.

### Playlists

Playlists are supported as a bonus. They are saved as a folder (not zipped),
and Spotify's public page only exposes the first 50 tracks.

---

## Download folder and configuration

`--set-dir` stores the default folder in a small JSON config file:

| OS | Config path |
| --- | --- |
| Windows | `%APPDATA%\spotget\config.json` |
| Linux | `$XDG_CONFIG_HOME/spotget/config.json` or `~/.config/spotget/config.json` |
| macOS | `~/.config/spotget/config.json` |

Resolution order:

1. `-o/--out` on the command line
2. `SPOTGET_OUT` in the current shell
3. folder saved by `--set-dir`
4. a persistent Windows `SPOTGET_OUT` written by `setx`
5. `./downloads`

Every run prints the resolved absolute path (`Output: ...`), so you always know
where files are going.

On Windows, note that `setx` only affects **new** terminals. SpotGet reads the
saved value directly, so it works anyway — but `--set-dir` is simpler.

---

## Progress bar

In an interactive terminal, each track gets a live one-line bar. Album runs
include the track counter:

```text
Album: Random Access Memories - Daft Punk (13 tracks)
  [3/13] Giorgio by Moroder  [########----------]  52%  5.4/10.4 MB  1.3 MB/s
```

It shows `searching...` while the source is located, switches to
`converting...` while ffmpeg tags the file, then collapses to a normal
`... ok` line.

The bar is disabled automatically when output is piped/redirected, when
`--quiet` is used, or when `--no-progress` is passed.

---

## How it works

1. Reads the public Spotify embed page for the link. That exposes the title,
   artists, durations, cover URL, and album track list without an API key.
2. Searches YouTube with yt-dlp and scores the results by duration and title
   similarity (penalizing live/cover/sped-up versions).
3. Downloads the best `bestaudio` stream.
4. Converts to the requested format and writes tags + cover with ffmpeg.
5. For albums, writes `playlist.m3u` / `album.json`, zips the folder, and
   deletes the folder unless `--keep` is used.
6. Existing tracks are skipped on a re-run, so interrupted albums resume.

---

## Supported links

These forms work:

```text
https://open.spotify.com/track/<id>
https://open.spotify.com/album/<id>
https://open.spotify.com/intl-de/track/<id>
https://open.spotify.com/playlist/<id>        (first 50 tracks)
spotify:track:<id>
spotify:album:<id>
spotify:playlist:<id>
```

Short `https://spotify.link/...` redirects are **not** resolved. Open the short
link in a browser and copy the full `open.spotify.com/...` URL.

---

## Troubleshooting

| Problem | Fix |
| --- | --- |
| `python: command not found` on Linux | Use `python3`, or activate the virtualenv first. |
| `No module named yt_dlp` | Activate the venv, then `python -m pip install -r requirements.txt`. |
| `ffmpeg not found` | Install ffmpeg (`sudo apt install ffmpeg`) or `python -m pip install imageio-ffmpeg`. |
| `externally-managed-environment` from pip | Use a virtualenv (see [Install](#install)); do not use `sudo pip`. |
| Downloads suddenly fail / YouTube errors | Update yt-dlp: `python -m pip install -U yt-dlp`. |
| SSL certificate errors | `python -m pip install -U certifi`. |
| Wrong song matched | Check with `--dry-run`; obscure/live/remix tracks are harder to match. |
| A very long album is missing tracks | Spotify's public page caps at 100 tracks; a warning is printed. |
| Progress bar looks garbled in a pipe | It is auto-disabled for non-terminals; use `--no-progress` explicitly if needed. |
| `Permission denied` writing output on Linux/macOS | Choose a writable folder: `-o ~/Music/Spotify`. |
| PowerShell won't activate the venv | `Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass` |

---

## Notes and limitations

- **Audio source:** Spotify streams are DRM-protected and are not downloaded.
  Audio comes from YouTube via yt-dlp. Only download content you have the right
  to keep, and respect the terms of service of the sources involved.
- **Matching is heuristic.** Obscure tracks, live versions, or remixes may match
  the wrong upload. Use `--dry-run` to preview; a length-mismatch warning is
  printed when the source duration differs significantly from Spotify's.
- **Very long albums:** Spotify's public embed caps at 100 tracks, so gigantic
  deluxe editions may be truncated. A warning is shown.
- **Playlists:** the public page only exposes the first 50 tracks.
- **YouTube changes** can break downloads until yt-dlp is updated:
  `python -m pip install -U yt-dlp`.
- **Output quality:** MP3/M4A/Opus are re-encoded from the best available YouTube
  audio stream, not from Spotify's original masters.

---

## License

MIT — see [LICENSE](LICENSE).

Copyright (c) 2026 matejovec.
