"""Load and validate config.toml."""

import os
import re
import tomllib
from dataclasses import dataclass, field
from importlib.resources import files
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import tomlkit

from ytm_offline import Error

DEFAULT_CONFIG = Path("~/.config/ytm-offline/config.toml")
DEFAULT_DATA_DIR = "~/.local/share/ytm-offline"
DEFAULT_PUSH_PATH = ".local/share/ytm-offline/cookies.txt"

KNOWN_KEYS = {"playlists", "music_dir", "data_dir", "endless_limit", "firefox", "push", "plex"}


@dataclass
class Config:
    playlists: dict[str, str] = field(default_factory=dict)  # playlist ID -> name
    music_dir: Path = Path("~/Music").expanduser()
    data_dir: Path = Path(DEFAULT_DATA_DIR).expanduser()
    endless_limit: int = 500
    firefox_profile: str | None = None
    push_host: str | None = None
    push_path: str = DEFAULT_PUSH_PATH
    plex_url: str | None = None  # None: don't touch Plex
    plex_token: str | None = field(default=None, repr=False)
    plex_preferences: Path | None = None

    @property
    def cookies_file(self) -> Path:
        return self.data_dir / "cookies.txt"

    @property
    def manifest_dir(self) -> Path:
        return self.data_dir / "manifests"


def playlist_id(value: str) -> str:
    """Accept a playlist URL or a bare ID and return the ID."""
    found = parse_qs(urlparse(value).query).get("list", [value])[0]
    if not re.fullmatch(r"[A-Za-z0-9_-]+", found):
        raise Error(f"Not a playlist URL or ID: {value!r}")
    return found


def load(path: Path | None = None) -> Config:
    path = (path or DEFAULT_CONFIG).expanduser()
    try:
        with open(path, "rb") as f:
            raw = tomllib.load(f)
    except FileNotFoundError:
        raise Error(f"No config at {path}. Run `ytm-offline init` to create it.") from None
    except tomllib.TOMLDecodeError as e:
        raise Error(f"{path}: {e}") from None

    if unknown := raw.keys() - KNOWN_KEYS:
        raise Error(f"{path}: unknown setting(s): {', '.join(sorted(unknown))}")

    playlists = raw.get("playlists", {})
    if not isinstance(playlists, dict):
        raise Error(f'{path}: write playlists as a [playlists] table of ID = "name"')
    push = raw.get("push", {})
    plex = raw.get("plex")
    preferences = (plex or {}).get("preferences")
    return Config(
        playlists={playlist_id(k): str(name) for k, name in playlists.items()},
        music_dir=Path(raw.get("music_dir", "~/Music")).expanduser(),
        data_dir=Path(raw.get("data_dir", DEFAULT_DATA_DIR)).expanduser(),
        endless_limit=raw.get("endless_limit", 500),
        firefox_profile=raw.get("firefox", {}).get("profile"),
        push_host=push.get("host"),
        push_path=push.get("path", DEFAULT_PUSH_PATH),
        plex_url=None if plex is None else plex.get("url", "http://127.0.0.1:32400"),
        plex_token=(plex or {}).get("token"),
        plex_preferences=Path(preferences).expanduser() if preferences else None,
    )


def create(path: Path | None = None) -> Path:
    path = (path or DEFAULT_CONFIG).expanduser()
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        with open(path, "x", encoding="utf-8") as f:
            f.write(files("ytm_offline").joinpath("config.example.toml").read_text("utf-8"))
    except FileExistsError:
        raise Error(f"{path} already exists") from None
    return path


def save_playlists(playlists: dict[str, str], path: Path | None = None) -> None:
    """Rewrite only the [playlists] table; comments and other settings stay."""
    path = (path or DEFAULT_CONFIG).expanduser().resolve()  # keep a symlinked config a symlink
    document = tomlkit.parse(path.read_text(encoding="utf-8"))
    if "playlists" not in document:
        document["playlists"] = tomlkit.table()
    table = document["playlists"]
    for gone in [key for key in table if key not in playlists]:
        del table[gone]
    for key, name in playlists.items():
        if table.get(key) != name:
            table[key] = name
    tmp = path.with_name(path.name + ".new")
    tmp.write_text(tomlkit.dumps(document), encoding="utf-8")
    os.replace(tmp, path)
