"""Download what the library is missing and write one M3U per playlist."""

import os
import re
import shutil
import subprocess
import sys
import tempfile
import urllib.request
from pathlib import Path

from ytm_offline import Error
from ytm_offline.config import Config
from ytm_offline.manifest import Playlist, Track

AUDIO_SUFFIXES = {".m4a", ".mp3", ".opus", ".webm"}
MAX_NAME_BYTES = 200  # most filesystems allow 255; leave room for the ID and suffix


def download(config: Config) -> list[str]:
    """Sync the library with the saved manifests; return the problems."""
    if not shutil.which("ffmpeg"):
        raise Error("ffmpeg is not installed")
    config.music_dir.mkdir(parents=True, exist_ok=True)
    library = index_library(config.music_dir)
    problems = []
    used_names = set()

    for playlist_id, name in config.playlists.items():
        manifest = config.manifest_dir / f"{playlist_id}.json"
        if not manifest.exists():
            problems.append(f"{name}: not scraped yet")
            continue
        playlist = Playlist.load(manifest)
        missing = [t for t in playlist.tracks if t.video_id not in library]
        have = len(playlist.tracks) - len(missing)
        print(f"{playlist.title}: {have} already here, {len(missing)} to download")

        for number, track in enumerate(missing, 1):
            label = f"{track.artist or 'Unknown Artist'} - {track.title}"
            print(f"  [{number}/{len(missing)}] {label}", flush=True)
            try:
                library[track.video_id] = fetch(track, config)
            except Error as e:
                problems.append(f"{label} ({track.video_id}): {e}")
                print(f"    failed: {e}")

        m3u = safe_name(playlist.title, "Untitled Playlist")
        if m3u.casefold() in used_names:
            m3u = f"{m3u} [{playlist.id}]"
        used_names.add(m3u.casefold())
        write_m3u(config.music_dir / f"{m3u}.m3u", playlist, library, config.music_dir)
    return problems


def index_library(music_dir: Path) -> dict[str, Path]:
    """Map video ID to file, from the '[id]' that ends each filename."""
    found = {}
    for path in music_dir.rglob("*"):
        match = re.search(r"\[([\w-]{11})\]$", path.stem)
        if match and path.suffix in AUDIO_SUFFIXES:
            found[match[1]] = path
    return found


def safe_name(name: str | None, fallback: str) -> str:
    cleaned = re.sub(r"[^\w\-. ]", "_", name or "").strip()
    cleaned = cleaned.encode()[:MAX_NAME_BYTES].decode(errors="ignore").strip()
    return cleaned if cleaned.strip(".") else fallback


def library_path(track: Track, music_dir: Path) -> Path:
    artist = safe_name(track.artist, "Unknown Artist")
    album = safe_name(track.album, "Unknown Album")
    title = safe_name(track.title, "Unknown Title")
    stem = safe_name(f"{artist} - {title}", title)
    return music_dir / artist / album / f"{stem} [{track.video_id}].m4a"


def fetch(track: Track, config: Config) -> Path:
    """Download and tag in a scratch folder, so the library only gets finished files."""
    target = library_path(track, config.music_dir)
    with tempfile.TemporaryDirectory(prefix="ytm-offline-") as tmp:
        audio, tagged = Path(tmp) / "audio.m4a", Path(tmp) / "tagged.m4a"
        cover = fetch_art(track, Path(tmp) / "cover.jpg")
        command = [
            sys.executable, "-m", "yt_dlp",
            "--quiet", "--no-warnings", "--no-playlist",
            "--extract-audio", "--audio-format", "m4a",
            "--output", str(Path(tmp) / "audio.%(ext)s"),
        ]  # fmt: skip
        if not cover:
            command.append("--embed-thumbnail")
        if config.cookies_file.exists():
            command += ["--cookies", str(config.cookies_file)]
        _run([*command, "--", track.url])

        inputs, streams = ["-i", str(audio)], ["-map", "0"]
        if cover:
            inputs += ["-i", str(cover)]
            streams = ["-map", "0:a", "-map", "1:v", "-disposition:v:0", "attached_pic"]
        _run([
            "ffmpeg", "-v", "error", *inputs, *streams, "-c", "copy",
            "-metadata", f"title={track.title}",
            "-metadata", f"artist={track.artist or 'Unknown Artist'}",
            "-metadata", f"album={track.album or 'Unknown Album'}",
            str(tagged),
        ])  # fmt: skip
        target.parent.mkdir(parents=True, exist_ok=True)
        # The library may be on another disk: copy next to the target, then swap in.
        partial = target.with_name(f".{track.video_id}.partial")
        try:
            shutil.copyfile(tagged, partial)
            os.replace(partial, target)
        finally:
            partial.unlink(missing_ok=True)
    return target


def fetch_art(track: Track, path: Path) -> Path | None:
    """Get the scraped album art. Without it, yt-dlp embeds the video thumbnail."""
    if not track.art_url:
        return None
    try:
        with urllib.request.urlopen(track.art_url, timeout=20) as response:
            data = response.read()
    except OSError as e:
        print(f"    no album art ({e}); using the video thumbnail")
        return None
    if not data.startswith(b"\xff\xd8"):  # JPEG
        return None
    path.write_bytes(data)
    return path


def _run(command: list[str]) -> None:
    result = subprocess.run(command, capture_output=True, text=True, stdin=subprocess.DEVNULL)
    if result.returncode:
        lines = result.stderr.strip().splitlines()
        raise Error(lines[-1] if lines else f"{command[0]} exited with {result.returncode}")


def write_m3u(path: Path, playlist: Playlist, library: dict[str, Path], music_dir: Path) -> None:
    lines = ["#EXTM3U", f"# Scraped {playlist.scraped_at} by ytm-offline"]
    lines += [
        library[t.video_id].relative_to(music_dir).as_posix()
        for t in playlist.tracks
        if t.video_id in library
    ]
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
