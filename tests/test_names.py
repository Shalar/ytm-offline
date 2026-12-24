from contextlib import nullcontext

from ytm_offline import cli, config, cookies, scrape
from ytm_offline.manifest import Playlist, Track


def test_your_label_names_the_playlist(tmp_path, monkeypatch):
    monkeypatch.setattr(scrape, "open_page", lambda *args: nullcontext())
    monkeypatch.setattr(
        scrape,
        "_scrape_playlist",
        lambda page, id, limit: Playlist(id, "YouTube's name", "2026", [Track("x" * 11, "T")]),
    )
    cfg = config.Config(playlists={"RD1": "My Mix 1", "RD2": "RD2"}, data_dir=tmp_path)
    assert scrape.scrape(cfg) == []
    titles = {p.stem: Playlist.load(p).title for p in cfg.manifest_dir.iterdir()}
    assert titles == {"RD1": "My Mix 1", "RD2": "YouTube's name"}


def test_pick_keeps_labels_and_selected_playlists_not_found(tmp_path, monkeypatch):
    path = tmp_path / "config.toml"
    path.write_text('[playlists]\nRD1 = "My Mix 1"\nGONE = "Old one"\n')
    monkeypatch.setattr(cookies, "load", lambda path: [])
    monkeypatch.setattr(cookies, "is_live", lambda jar: True)
    monkeypatch.setattr(scrape, "available_playlists", lambda *a: {"RD1": "Winter", "PL": "New"})
    answers = iter(["4", ""])  # GONE, RD1, LM and PL are listed; PL is the last
    monkeypatch.setattr("builtins.input", lambda prompt: next(answers))
    assert cli.main(["--config", str(path), "playlists", "pick"]) == 0
    assert config.load(path).playlists == {"RD1": "My Mix 1", "GONE": "Old one", "PL": "New"}
