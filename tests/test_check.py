from ytm_offline import check, cookies
from ytm_offline.config import Config


def test_check_reports_a_dead_session(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(cookies, "is_live", lambda jar: False)
    monkeypatch.setattr(check.shutil, "which", lambda name: "/usr/bin/ffmpeg")
    cfg = Config(music_dir=tmp_path / "new" / "music", data_dir=tmp_path)
    cookies.save([], cfg.cookies_file)
    assert check.check(cfg) == ["saved cookies"]
    out = capsys.readouterr().out
    assert "FAIL  saved cookies: YouTube no longer accepts them" in out
    assert "ok    browser: Chromium" in out
