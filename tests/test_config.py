import pytest

from ytm_offline import Error, config


def test_playlist_id_from_url_or_id():
    assert config.playlist_id("LM") == "LM"
    assert config.playlist_id("https://music.youtube.com/playlist?list=PLabc_-1&si=x") == "PLabc_-1"
    with pytest.raises(Error):
        config.playlist_id("../../etc/passwd")


def test_load(tmp_path):
    path = tmp_path / "config.toml"
    path.write_text('music_dir = "/music"\n[playlists]\nLM = "Liked"\n[push]\nhost = "me@box"\n')
    cfg = config.load(path)
    assert cfg.playlists == {"LM": "Liked"}
    assert str(cfg.music_dir) == "/music"
    assert cfg.push_host == "me@box"


def test_typo_is_reported(tmp_path):
    path = tmp_path / "config.toml"
    path.write_text('playlist = ["LM"]\n')
    with pytest.raises(Error, match="unknown setting"):
        config.load(path)


def test_created_config_is_valid_and_never_overwritten(tmp_path):
    path = config.create(tmp_path / "new" / "config.toml")
    assert config.load(path).playlists == {"LM": "Liked Music"}
    with pytest.raises(Error, match="already exists"):
        config.create(path)


def test_save_playlists_keeps_everything_else(tmp_path):
    path = config.create(tmp_path / "config.toml")
    before = path.read_text()
    config.save_playlists({"LM": "Liked Music", "PL-1_a": 'My "best"'}, path)
    assert config.load(path).playlists == {"LM": "Liked Music", "PL-1_a": 'My "best"'}
    config.save_playlists({"LM": "Liked Music"}, path)
    assert path.read_text().split() == before.split()
    config.save_playlists({}, path)
    assert config.load(path).playlists == {}
    config.save_playlists({"LM": "Liked Music"}, path)
    assert config.load(path).playlists == {"LM": "Liked Music"}
