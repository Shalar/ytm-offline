"""Find out whether everything a sync needs is in place."""

import os
import shutil
import time

from ytm_offline import Error, cookies
from ytm_offline.config import Config


def check(config: Config, firefox: bool = False) -> list[str]:
    """Print one line per check; return the failures."""
    checks = [
        ("saved cookies", _saved_session),
        ("browser", _browser),
        ("ffmpeg", _ffmpeg),
        ("music folder", _music_dir),
    ]
    if firefox:
        checks.insert(0, ("Firefox", _firefox_session))
    problems = []
    for name, run in checks:
        try:
            print(f"ok    {name}: {run(config)}")
        except Error as e:
            print(f"FAIL  {name}: {e}")
            problems.append(name)
    return problems


def _firefox_session(config: Config) -> str:
    profile = cookies.find_profile(config.firefox_profile)
    if not cookies.is_live(cookies.read_firefox(profile)):
        raise Error(f"{profile.name} is signed out; sign in at music.youtube.com")
    return f"{profile.name} is signed in"


def _saved_session(config: Config) -> str:
    jar = cookies.load(config.cookies_file)
    days = (time.time() - config.cookies_file.stat().st_mtime) / 86400
    if not cookies.is_live(jar):
        raise Error(f"YouTube no longer accepts them (saved {days:.0f} days ago)")
    return f"signed in (saved {days:.0f} days ago)"


def _browser(config: Config) -> str:
    from playwright.sync_api import Error as PlaywrightError
    from playwright.sync_api import sync_playwright

    with sync_playwright() as p:
        try:
            browser = p.chromium.launch()
        except PlaywrightError:
            raise Error("Chromium won't start; see the README") from None
        version = browser.version
        browser.close()
    return f"Chromium {version}"


def _ffmpeg(config: Config) -> str:
    path = shutil.which("ffmpeg")
    if not path:
        raise Error("not installed")
    return path


def _music_dir(config: Config) -> str:
    # A sync creates the folder, so check the nearest parent that exists.
    folder = config.music_dir
    while not folder.exists():
        folder = folder.parent
    if not (folder.is_dir() and os.access(folder, os.W_OK)):
        raise Error(f"can't write to {folder}")
    return str(config.music_dir)
