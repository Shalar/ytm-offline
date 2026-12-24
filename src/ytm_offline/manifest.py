"""The JSON file that hands a scraped playlist to the downloader."""

import json
import os
from dataclasses import asdict, dataclass
from pathlib import Path


@dataclass
class Track:
    video_id: str
    title: str
    artist: str | None = None
    album: str | None = None
    art_url: str | None = None  # square album art; videos have none

    @property
    def url(self) -> str:
        return f"https://music.youtube.com/watch?v={self.video_id}"


@dataclass
class Playlist:
    id: str
    title: str
    scraped_at: str
    tracks: list[Track]

    def save(self, directory: Path) -> Path:
        directory.mkdir(parents=True, exist_ok=True)
        path = directory / f"{self.id}.json"
        tmp = path.with_suffix(".json.new")
        tmp.write_text(json.dumps(asdict(self), indent=2, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, path)
        return path

    @classmethod
    def load(cls, path: Path) -> "Playlist":
        data = json.loads(path.read_text(encoding="utf-8"))
        return cls(**{**data, "tracks": [Track(**t) for t in data["tracks"]]})
