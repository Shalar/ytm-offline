from ytm_offline import Error, download
from ytm_offline.config import Config
from ytm_offline.manifest import Playlist, Track
from ytm_offline.scrape import full_size_art, parse_track_count, to_playlists, to_tracks

A = Track("aaaaaaaaa-1", "Paper Lanterns (feat. Ana Example)", "The Placeholders", "Lanterns")
B = Track("bbbbbbbbb_2", "Nobody's Song", "Test Band", "P.M.")


def test_library_path(tmp_path):
    path = download.library_path(A, tmp_path).relative_to(tmp_path)
    assert path.as_posix() == (
        "The Placeholders/Lanterns/"
        "The Placeholders - Paper Lanterns _feat. Ana Example_ [aaaaaaaaa-1].m4a"
    )
    assert "Test Band/P.M./" in download.library_path(B, tmp_path).as_posix()


def test_names_cannot_escape_or_overflow(tmp_path):
    path = download.library_path(Track("x" * 11, "é" * 400, "..", "/"), tmp_path)
    assert path.relative_to(tmp_path).parts[:2] == ("Unknown Artist", "_")
    assert all(len(part.encode()) <= 255 for part in path.parts)


def test_download_skips_existing_and_reports_failures(tmp_path, monkeypatch):
    cfg = Config(
        playlists={"LM": "Liked"}, music_dir=tmp_path / "music", data_dir=tmp_path / "data"
    )
    Playlist("LM", "Liked Music", "2026-01-01", [A, B]).save(cfg.manifest_dir)
    existing = cfg.music_dir / "moved" / "anything [aaaaaaaaa-1].m4a"
    existing.parent.mkdir(parents=True)
    existing.touch()
    fetched = []

    def fetch(track, config):
        fetched.append(track.video_id)
        raise Error("unavailable")

    monkeypatch.setattr(download, "fetch", fetch)
    monkeypatch.setattr(download.shutil, "which", lambda name: name)
    problems = download.download(cfg)
    assert fetched == [B.video_id]
    assert len(problems) == 1
    m3u = (cfg.music_dir / "Liked Music.m3u").read_text().splitlines()
    assert m3u[0] == "#EXTM3U"
    assert m3u[2:] == ["moved/anything [aaaaaaaaa-1].m4a"]


def test_parse_track_count():
    assert parse_track_count("82 songs • 4 hours, 41 minutes") == 82
    assert parse_track_count("1,234 songs • 50+ hours") == 1234
    assert parse_track_count("1 song • 3 minutes") == 1
    assert parse_track_count("Endless mix") is None


def test_to_tracks_drops_unplayable_and_repeats():
    row = {"title": "T", "artist": "A", "album": None, "link": f"https://x/watch?v={A.video_id}&l"}
    assert [t.video_id for t in to_tracks([row, {**row, "link": None}, row])] == [A.video_id]


def test_full_size_art_only_for_album_art():
    url = "https://yt3.googleusercontent.com/abc-_9=w120-h120-s-l90-rj"
    assert full_size_art(url) == "https://yt3.googleusercontent.com/abc-_9=w1200-h1200-l90-rj"
    assert full_size_art("https://i.ytimg.com/vi/x/hqdefault.jpg?a=b") is None
    assert full_size_art(None) is None


def test_to_playlists_ignores_other_cards():
    base = "https://music.youtube.com/"
    cards = [
        {"link": None, "title": "New playlist"},
        {"link": f"{base}playlist?list=PL1", "title": "Road Trip"},
        {"link": f"{base}watch?v=x&list=RD1", "title": "Radio"},
    ]
    assert to_playlists(cards) == {"PL1": "Road Trip"}
