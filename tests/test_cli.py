import pytest

from ytm_offline import Error, cli, config, cookies


@pytest.fixture
def run(tmp_path):
    path = tmp_path / "config.toml"
    path.write_text(f'data_dir = "{tmp_path}/data"\nmusic_dir = "{tmp_path}/music"\n')

    def run(*args):
        return cli.main(["--config", str(path), *args])

    run.path = path
    return run


def test_add_list_remove(run, capsys):
    url = "https://music.youtube.com/playlist?list=PL1"
    assert run("playlists", "add", url, "Road Trip") == 0
    assert run("playlists", "add", url) == 0  # adding again keeps the name
    assert config.load(run.path).playlists == {"PL1": "Road Trip"}
    capsys.readouterr()
    assert run("playlists") == 0
    assert capsys.readouterr().out == "Road Trip  (PL1)\n"
    assert run("status", "road trip") == 0
    assert run("status", "nope") == 1
    assert run("playlists", "remove", "road trip") == 0
    assert config.load(run.path).playlists == {}


def test_pick_toggles_until_enter(monkeypatch):
    answers = iter(["1 3", "9", "3", ""])
    monkeypatch.setattr("builtins.input", lambda prompt: next(answers))
    assert cli.pick({"a": "A", "b": "B", "c": "C"}, {"a", "b"}) == {"b"}


def test_parse_numbers():
    assert cli.parse_numbers("1 3-5", 5) == {1, 3, 4, 5}
    assert cli.parse_numbers("1, 2", 5) == {1, 2}
    for bad in ("0", "6", "4-2", "x"):
        with pytest.raises(Error):
            cli.parse_numbers(bad, 5)


def test_dead_session_is_not_saved_over_a_good_one(run, tmp_path, monkeypatch):
    saved = tmp_path / "data" / "cookies.txt"
    saved.parent.mkdir()
    saved.write_text("good")
    monkeypatch.setattr(cookies, "find_profile", lambda wanted: tmp_path)
    monkeypatch.setattr(cookies, "read_firefox", lambda profile: [])
    monkeypatch.setattr(cookies, "is_live", lambda jar: False)
    assert run("cookies") == 1
    assert saved.read_text() == "good"
