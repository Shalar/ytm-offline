import sqlite3
import stat

import pytest

from ytm_offline import Error, cookies

SECONDS = 1_803_661_858


def make_profile(root, name="p1", login=True):
    profile = root / name
    profile.mkdir(parents=True)
    conn = sqlite3.connect(profile / "cookies.sqlite")
    conn.execute(
        "CREATE TABLE moz_cookies (host, path, isSecure, isHttpOnly, expiry, name, value,"
        " originAttributes)"
    )
    rows = [
        (".youtube.com", "/", 1, 0, SECONDS * 1000, "PREF", "ms", ""),
        (".youtube.com", "/", 1, 0, SECONDS, "OLD", "s", ""),
        (".youtube.com", "/", 1, 0, SECONDS, "BOXED", "x", "^userContextId=2"),
        (".notyoutube.com", "/", 1, 0, SECONDS, "OTHER", "x", ""),
    ]
    if login:
        rows.append((".youtube.com", "/", 1, 1, SECONDS, "LOGIN_INFO", "secret", ""))
    conn.executemany("INSERT INTO moz_cookies VALUES (?,?,?,?,?,?,?,?)", rows)
    conn.commit()
    return profile, conn


def test_reads_only_plain_youtube_cookies_in_seconds(tmp_path):
    profile, _ = make_profile(tmp_path)
    jar = cookies.read_firefox(profile)
    assert {c.name for c in jar} == {"PREF", "OLD", "LOGIN_INFO"}
    assert {c.expires for c in jar} == {SECONDS}


def test_reads_while_firefox_holds_the_lock(tmp_path):
    profile, conn = make_profile(tmp_path)
    conn.execute("PRAGMA locking_mode=EXCLUSIVE")
    conn.execute("BEGIN EXCLUSIVE")
    assert cookies.is_signed_in(cookies.read_firefox(profile))


def test_save_and_load_round_trip_owner_only(tmp_path):
    profile, _ = make_profile(tmp_path)
    jar = cookies.read_firefox(profile)
    path = tmp_path / "data" / "cookies.txt"
    cookies.save(jar, path)
    assert cookies.load(path) == jar
    assert stat.S_IMODE(path.stat().st_mode) == 0o600


def test_find_profile_picks_the_signed_in_one(tmp_path, monkeypatch):
    monkeypatch.setattr(cookies, "FIREFOX_ROOTS", [str(tmp_path)])
    make_profile(tmp_path, "out", login=False)
    with pytest.raises(Error, match="No Firefox profile"):
        cookies.find_profile(None)
    signed_in, _ = make_profile(tmp_path, "in")
    assert cookies.find_profile(None) == signed_in
    make_profile(tmp_path, "in2")
    with pytest.raises(Error, match="Several"):
        cookies.find_profile(None)
    assert cookies.find_profile("in2").name == "in2"
