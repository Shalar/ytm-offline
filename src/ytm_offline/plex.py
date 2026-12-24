"""Keep a Plex music playlist in step with each scraped playlist.

Plex doesn't import .m3u files when it scans, so this uses its API instead. Tracks are matched
by the video ID in their filename, so it doesn't matter where Plex sees the library.
"""

import json
import os
import re
import time
import urllib.error
import urllib.request
import xml.etree.ElementTree as ET
from pathlib import Path
from urllib.parse import urlencode

from ytm_offline import Error
from ytm_offline.config import Config
from ytm_offline.download import index_library
from ytm_offline.manifest import Playlist

TRACK = 10  # Plex's number for the "track" type
BATCH = 100  # track IDs per request; they travel in the URL
SCAN_TIMEOUT = 300  # seconds
POLL_SECONDS = 5


class Plex:
    def __init__(self, url: str, token: str):
        self.url, self.token = url.rstrip("/"), token
        self.machine = self.call("GET", "/identity")["machineIdentifier"]

    def call(self, method: str, path: str, **params) -> dict:
        query = f"?{urlencode(params)}" if params else ""
        request = urllib.request.Request(
            f"{self.url}{path}{query}",
            method=method,
            headers={"X-Plex-Token": self.token, "Accept": "application/json"},
        )
        try:
            with urllib.request.urlopen(request, timeout=60) as response:
                body = response.read()
        except urllib.error.HTTPError as e:
            hint = " (is the token right?)" if e.code == 401 else ""
            raise Error(f"Plex answered {e.code} to {method} {path}{hint}") from None
        except OSError as e:
            raise Error(f"Could not reach Plex at {self.url}: {e}") from None
        return json.loads(body)["MediaContainer"] if body.strip() else {}

    def music_sections(self) -> list[dict]:
        found = self.call("GET", "/library/sections").get("Directory", [])
        return [s for s in found if s["type"] == "artist"]

    def tracks(self) -> dict[str, str]:
        """Map video ID to Plex's key for the track."""
        found = {}
        for section in self.music_sections():
            listing = self.call("GET", f"/library/sections/{section['key']}/all", type=TRACK)
            for item in listing.get("Metadata", []):
                for media in item.get("Media", []):
                    for part in media.get("Part", []):
                        if match := re.search(r"\[([\w-]{11})\]\.\w+$", part.get("file", "")):
                            found[match[1]] = item["ratingKey"]
        return found

    def scan(self, wanted: set[str]) -> dict[str, str]:
        """Have Plex look for new files, and wait until it has the wanted tracks."""
        for section in self.music_sections():
            self.call("GET", f"/library/sections/{section['key']}/refresh")
        deadline = time.monotonic() + SCAN_TIMEOUT
        while True:
            time.sleep(POLL_SECONDS)
            scanning = any(s.get("refreshing") for s in self.music_sections())
            tracks = self.tracks()
            if wanted <= tracks.keys() or not scanning or time.monotonic() > deadline:
                return tracks

    def playlists(self) -> dict[str, str]:
        """Map key to title for the ordinary (not smart) music playlists."""
        found = self.call("GET", "/playlists", playlistType="audio").get("Metadata", [])
        return {p["ratingKey"]: p["title"] for p in found if not p.get("smart")}

    def contents(self, playlist: str) -> list[str]:
        items = self.call("GET", f"/playlists/{playlist}/items").get("Metadata", [])
        return [item["ratingKey"] for item in items]

    def create(self, title: str, tracks: list[str]) -> str:
        made = self.call(
            "POST", "/playlists", type="audio", smart=0, title=title, uri=self._uri(tracks[:BATCH])
        )
        key = made["Metadata"][0]["ratingKey"]
        self._append(key, tracks[BATCH:])
        return key

    def replace(self, playlist: str, tracks: list[str]) -> None:
        self.call("DELETE", f"/playlists/{playlist}/items")
        self._append(playlist, tracks)

    def _append(self, playlist: str, tracks: list[str]) -> None:
        for start in range(0, len(tracks), BATCH):
            uri = self._uri(tracks[start : start + BATCH])
            self.call("PUT", f"/playlists/{playlist}/items", uri=uri)

    def _uri(self, tracks: list[str]) -> str:
        keys = ",".join(tracks)
        return f"server://{self.machine}/com.plexapp.plugins.library/library/metadata/{keys}"


def read_token(config: Config) -> str:
    if config.plex_token:
        return config.plex_token
    if not config.plex_preferences:
        raise Error("Set token or preferences under [plex] in the config")
    try:
        token = ET.parse(config.plex_preferences).getroot().get("PlexOnlineToken")
    except (OSError, ET.ParseError) as e:
        raise Error(f"Could not read Plex's preferences: {e}") from None
    if not token:
        raise Error(f"No token in {config.plex_preferences}; is the server signed in to Plex?")
    return token


def update(config: Config) -> list[str]:
    """Create or replace the Plex playlists; return the problems."""
    manifests = [config.manifest_dir / f"{playlist_id}.json" for playlist_id in config.playlists]
    playlists = [Playlist.load(path) for path in manifests if path.exists()]
    on_disk = index_library(config.music_dir).keys()
    wanted = {t.video_id for p in playlists for t in p.tracks} & on_disk

    plex = Plex(config.plex_url, read_token(config))
    print("Plex: scanning the music library...", flush=True)
    tracks = plex.scan(wanted)

    # Which Plex playlists are ours, so that one you made yourself is never replaced.
    state_file = config.data_dir / "plex.json"
    ours = json.loads(state_file.read_text()) if state_file.exists() else {}
    existing = plex.playlists()
    problems = []
    for playlist in playlists:
        in_order = [t.video_id for t in playlist.tracks if t.video_id in on_disk]
        keys = [tracks[v] for v in in_order if v in tracks]
        if len(keys) < len(in_order):
            missing = len(in_order) - len(keys)
            problems.append(f"{playlist.title}: Plex hasn't added {missing} of its tracks yet")
        if not keys:
            continue
        key = ours.get(playlist.id)
        if key in existing:
            if plex.contents(key) == keys:
                print(f"Plex: {playlist.title} is up to date ({len(keys)} tracks)")
                continue
            plex.replace(key, keys)
        elif playlist.title in existing.values():
            problems.append(
                f"{playlist.title}: Plex already has a playlist with this name that ytm-offline "
                "didn't make; rename or delete it"
            )
            continue
        else:
            key = ours[playlist.id] = plex.create(playlist.title, keys)
            _save(ours, state_file)
        if (count := len(plex.contents(key))) != len(keys):
            problems.append(f"{playlist.title}: Plex took {count} of {len(keys)} tracks")
        print(f"Plex: {playlist.title} now has {count} tracks")
    return problems


def _save(state: dict, path: Path) -> None:
    tmp = path.with_suffix(".json.new")
    tmp.write_text(json.dumps(state, indent=2))
    os.replace(tmp, path)
