"""Read playlists from the YouTube Music web player with a headless browser."""

import re
import time
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime

from playwright.sync_api import BrowserContext, Page, sync_playwright
from playwright.sync_api import Error as PlaywrightError

from ytm_offline import Error, cookies
from ytm_offline.config import Config
from ytm_offline.manifest import Playlist, Track

ROW = "ytmusic-playlist-shelf-renderer ytmusic-responsive-list-item-renderer"
# Present below the rows for as long as there are more to load.
MORE = "ytmusic-playlist-shelf-renderer ytmusic-continuation-item-renderer"
LOAD_TIMEOUT = 30_000  # ms
STALL_SECONDS = 8  # give up scrolling when no new rows appear for this long

READ_HEADER = """() => {
    const header = document.querySelector('ytmusic-responsive-header-renderer');
    return {
        title: header?.querySelector('h1')?.innerText.trim()
            || document.title.replace(' - YouTube Music', '').trim(),
        subtitle: header?.querySelector('.second-subtitle')?.innerText || '',
    };
}"""

READ_ROWS = """rows => rows.map(row => {
    const columns = [...row.querySelectorAll('.secondary-flex-columns yt-formatted-string')]
        .map(el => el.textContent.trim());
    return {
        title: row.querySelector('.title')?.textContent.trim(),
        link: row.querySelector('a[href*="watch?v="]')?.href,
        artist: columns[0] || null,
        album: columns[1] || null,
        // The <img> tags are only filled in near the viewport; the row's data always is.
        art: row.data?.thumbnail?.musicThumbnailRenderer?.thumbnail?.thumbnails?.at(-1)?.url,
    };
})"""

CARD = "ytmusic-two-row-item-renderer"
READ_CARDS = """cards => cards.map(card => ({
    link: card.querySelector('a[href*="list="]')?.href,
    title: card.data?.title?.runs?.map(run => run.text).join('').trim(),
}))"""


@contextmanager
def open_page(config: Config, show_browser: bool = False) -> Iterator[Page]:
    """A browser page carrying the saved YouTube session."""
    jar = [c.for_playwright() for c in cookies.load(config.cookies_file)]
    loaded = config.cookies_file.stat().st_mtime_ns
    with sync_playwright() as p:
        try:
            browser = p.chromium.launch(headless=not show_browser)
        except PlaywrightError as e:
            if "Executable doesn't exist" in str(e):
                raise Error("Chromium is missing. Run `ytm-offline init`.") from None
            raise Error(f"Could not start Chromium: {e}") from None
        # YouTube Music turns away the default "HeadlessChrome" user agent as outdated.
        major = browser.version.split(".")[0]
        context = browser.new_context(
            locale="en-US",  # the track count is parsed from English text
            viewport={"width": 1400, "height": 1000},
            user_agent=(
                "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) "
                f"Chrome/{major}.0.0.0 Safari/537.36"
            ),
        )
        context.add_cookies(jar)
        try:
            yield context.new_page()
        finally:
            _keep_refreshed_cookies(context, config, loaded)
            browser.close()


def _keep_refreshed_cookies(context: BrowserContext, config: Config, loaded: int) -> None:
    """YouTube replaces session cookies as they are used, and old copies can stop working."""
    try:
        jar = [
            cookies.Cookie.from_playwright(c)
            for c in context.cookies()
            if c["domain"].lstrip(".").endswith("youtube.com")
        ]
    except PlaywrightError:  # the browser was closed or crashed
        return
    replaced = config.cookies_file.stat().st_mtime_ns != loaded  # e.g. by a push meanwhile
    if cookies.is_signed_in(jar) and not replaced:
        cookies.save(jar, config.cookies_file)


def scrape(config: Config, show_browser: bool = False) -> list[str]:
    """Save a manifest for each configured playlist; return the problems."""
    problems = []
    with open_page(config, show_browser) as page:
        for playlist_id, name in config.playlists.items():
            try:
                playlist = _scrape_playlist(page, playlist_id, config.endless_limit)
            except (Error, PlaywrightError) as e:
                message = str(e).splitlines()[0]
                problems.append(f"{name}: {message}")
                print(f"{name}: {message}")
                continue
            if name != playlist_id:
                # Your own label wins: YouTube renames its mixes, and the .m3u and Plex
                # playlists are named after this.
                playlist.title = name
            playlist.save(config.manifest_dir)
            print(f"{playlist.title}: {len(playlist.tracks)} tracks")
    return problems


def available_playlists(config: Config, show_browser: bool = False) -> dict[str, str]:
    """The playlists in your library and the mixes YouTube makes for you, as ID -> name."""
    found = {}
    with open_page(config, show_browser) as page:
        for path, what in [("library/playlists", "library"), ("mixed_for_you", "mixes")]:
            try:
                page.goto(
                    f"https://music.youtube.com/{path}",
                    wait_until="domcontentloaded",
                    timeout=LOAD_TIMEOUT,
                )
                page.wait_for_selector(CARD, timeout=LOAD_TIMEOUT)
                _scroll_to_end(page, CARD)
                cards = page.locator(CARD).evaluate_all(READ_CARDS)
            except PlaywrightError as e:
                print(f"Could not read your {what}: {str(e).splitlines()[0]}")
                continue
            for playlist_id, name in to_playlists(cards).items():
                found.setdefault(playlist_id, name)
    if not found:
        raise Error("No playlists found")
    return found


def _scrape_playlist(page: Page, playlist_id: str, endless_limit: int) -> Playlist:
    page.goto(
        f"https://music.youtube.com/playlist?list={playlist_id}",
        wait_until="domcontentloaded",
        timeout=LOAD_TIMEOUT,
    )
    try:
        page.wait_for_selector(ROW, timeout=LOAD_TIMEOUT)
    except PlaywrightError:
        if not page.evaluate("() => window.ytcfg?.get?.('LOGGED_IN') ?? false"):
            raise Error(
                "YouTube says the session is signed out. Sign in again in Firefox, "
                "then run `ytm-offline cookies`."
            ) from None
        raise Error("no tracks found") from None

    header = page.evaluate(READ_HEADER)
    expected = parse_track_count(header["subtitle"])
    _scroll_to_end(page, ROW, expected or endless_limit)

    rows = page.locator(ROW).evaluate_all(READ_ROWS)
    if len(rows) < (expected or endless_limit) and page.locator(MORE).count():
        raise Error(f"stopped loading after {len(rows)} tracks; try again")
    tracks = to_tracks(rows if expected else rows[:endless_limit])
    if not tracks:
        raise Error("no playable tracks found")
    if expected and len(rows) < expected:
        # Usually videos that YouTube hides because they are unavailable.
        print(f"{header['title']}: YouTube lists {expected} tracks but showed {len(rows)}")
    if unplayable := len(rows) - len(tracks):
        print(f"{header['title']}: skipped {unplayable} unplayable, repeated or over-limit rows")
    return Playlist(
        id=playlist_id,
        title=header["title"] or playlist_id,
        scraped_at=datetime.now(UTC).isoformat(timespec="seconds"),
        tracks=tracks,
    )


def _scroll_to_end(page: Page, selector: str, target: float = float("inf")) -> None:
    rows = page.locator(selector)
    seen, last_growth = rows.count(), time.monotonic()
    while seen < target and time.monotonic() - last_growth < STALL_SECONDS:
        # The page scrolls an inner panel, not the window; this works for either.
        rows.last.scroll_into_view_if_needed()
        page.wait_for_timeout(500)
        if (count := rows.count()) > seen:
            seen, last_growth = count, time.monotonic()


def parse_track_count(subtitle: str) -> int | None:
    """'1,234 songs • 50+ hours' -> 1234. Endless mixes have no count."""
    match = re.search(r"([\d,]+) (?:song|track)s?\b", subtitle)
    return int(match[1].replace(",", "")) if match else None


def to_tracks(rows: list[dict]) -> list[Track]:
    """Drop rows without a video (unavailable tracks) and repeats."""
    tracks = {}
    for row in rows:
        match = re.search(r"[?&]v=([\w-]{11})", row["link"] or "")
        if match:
            track = Track(
                video_id=match[1],
                title=row["title"] or "Unknown Title",
                artist=row["artist"],
                album=row["album"],
                art_url=full_size_art(row.get("art")),
            )
            tracks.setdefault(track.video_id, track)
    return list(tracks.values())


def full_size_art(url: str | None) -> str | None:
    """Album art is served at any size asked for. Video stills are not album art."""
    if not url or ".googleusercontent.com/" not in url:
        return None
    return re.sub(r"=[^/=]*$", "", url) + "=w1200-h1200-l90-rj"


def to_playlists(cards: list[dict]) -> dict[str, str]:
    """Keep the cards that link to a playlist ("New playlist" and artists don't)."""
    found = {}
    for card in cards:
        match = re.search(r"/playlist\?(?:.*&)?list=([\w-]+)", card["link"] or "")
        if match:
            found.setdefault(match[1], card["title"] or match[1])
    return found
