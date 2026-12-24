"""Mirror your YouTube Music playlists to a local music library."""

import argparse
import re
import subprocess
import sys
from dataclasses import replace
from pathlib import Path

from ytm_offline import Error, config, cookies
from ytm_offline.manifest import Playlist


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    try:
        cfg = None if args.run is _init else config.load(args.config)
        problems = args.run(cfg, args) or []
    except Error as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
    except (KeyboardInterrupt, EOFError):
        return 130
    if problems:
        print(f"\n{len(problems)} problem(s):", file=sys.stderr)
        for problem in problems:
            print(f"  {problem}", file=sys.stderr)
    return 1 if problems else 0


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="ytm-offline", description=__doc__)
    parser.add_argument("--config", type=Path, help=f"default: {config.DEFAULT_CONFIG}")
    commands = parser.add_subparsers(required=True, metavar="command")

    show = argparse.ArgumentParser(add_help=False)
    show.add_argument("--show-browser", action="store_true", help="watch the browser work")
    only = argparse.ArgumentParser(add_help=False)
    only.add_argument(
        "only", nargs="*", metavar="playlist", help="name, ID or URL; default: all selected"
    )

    def add(to, name, run, help, parents=()):
        command = to.add_parser(name, help=help, description=help, parents=parents)
        command.set_defaults(run=run)
        return command

    add(commands, "init", _init, "create the config file and download the browser")
    command = add(commands, "cookies", _cookies, "save the YouTube cookies from Firefox")
    command.add_argument("--push", action="store_true", help="also copy them to the push host")
    command.add_argument(
        "--force", action="store_true", help="save them even if YouTube says they're signed out"
    )
    command = add(commands, "check", _check, "test the saved cookies and the rest of the setup")
    command.add_argument("--firefox", action="store_true", help="test the Firefox session too")

    command = add(commands, "playlists", _list, "show or change which playlists are synced")
    actions = command.add_subparsers(metavar="action")
    add(actions, "pick", _pick, "choose from your library and the mixes made for you", [show])
    command = add(actions, "add", _add, "add a playlist by link")
    command.add_argument("playlist", help="URL or ID")
    command.add_argument("name", nargs="?", help="what to call it here, in the .m3u and in Plex")
    command = add(actions, "remove", _remove, "stop syncing a playlist; downloads are kept")
    command.add_argument("playlist", help="name, ID or URL")

    add(commands, "status", _status, "show what is downloaded and what is missing", [only])
    add(commands, "scrape", _scrape, "read the playlists", [show, only])
    add(commands, "download", _download, "download missing tracks, write .m3u files", [only])
    add(commands, "plex", _plex, "create or replace the playlists in Plex", [only])
    add(commands, "sync", _sync, "scrape, download, then update Plex if set up", [show, only])
    return parser


def _init(cfg, args) -> None:
    path = (args.config or config.DEFAULT_CONFIG).expanduser()
    if path.exists():
        print(f"Keeping your config at {path}")
    else:
        print(f"Created {config.create(path)}")
    print("Getting the browser...", flush=True)
    if subprocess.run([sys.executable, "-m", "playwright", "install", "chromium"]).returncode:
        raise Error("Could not download the browser")


def _cookies(cfg, args) -> None:
    if args.push and not cfg.push_host:
        raise Error("--push needs a [push] host in the config")
    profile = cookies.find_profile(cfg.firefox_profile)
    jar = cookies.read_firefox(profile)
    if not args.force and not cookies.is_live(jar):
        raise Error(
            f"Firefox profile {profile.name} is signed out of YouTube, so nothing was saved. "
            "Sign in at music.youtube.com and try again."
        )
    cookies.save(jar, cfg.cookies_file)
    print(f"Saved {len(jar)} cookies from {profile.name}")
    if args.push:
        cookies.push(cfg.cookies_file, cfg.push_host, cfg.push_path)
        print(f"Copied to {cfg.push_host}")


def _check(cfg, args) -> list[str]:
    from ytm_offline.check import check

    return check(cfg, firefox=args.firefox)


def _list(cfg, args) -> None:
    if not cfg.playlists:
        print("No playlists selected. Try `ytm-offline playlists pick`.")
    for playlist_id, name in cfg.playlists.items():
        print(f"{name}  ({playlist_id})")


def _pick(cfg, args) -> None:
    from ytm_offline.scrape import available_playlists

    if not cookies.is_live(cookies.load(cfg.cookies_file)):
        raise Error("The saved cookies are signed out. Run `ytm-offline cookies` first.")
    print("Reading your library and mixes...")
    # Selected playlists that weren't found must stay on the list, under your own names.
    found = available_playlists(cfg, args.show_browser)
    choices = {**cfg.playlists, "LM": "Liked Music", **found, **cfg.playlists}
    selected = pick(choices, set(cfg.playlists))
    if selected is None:
        print("Nothing changed.")
        return
    config.save_playlists({k: v for k, v in choices.items() if k in selected}, args.config)
    print(f"Saved. {len(selected)} playlist(s) selected.")


def pick(choices: dict[str, str], selected: set[str]) -> set[str] | None:
    """Let the user toggle playlists by number; None means cancelled."""
    ids, selected = list(choices), set(selected)
    while True:
        print()
        for number, playlist_id in enumerate(ids, 1):
            mark = "x" if playlist_id in selected else " "
            print(f"{number:3} [{mark}] {choices[playlist_id]}")
        answer = input("\nToggle (e.g. 1 3-5), a = all, n = none, Enter = save, q = quit: ")
        match answer.strip().lower():
            case "":
                return selected
            case "q":
                return None
            case "a":
                selected = set(ids)
            case "n":
                selected = set()
            case text:
                try:
                    selected ^= {ids[n - 1] for n in parse_numbers(text, len(ids))}
                except Error as e:
                    print(e)


def parse_numbers(text: str, highest: int) -> set[int]:
    """'1 3-5' -> {1, 3, 4, 5}"""
    numbers = set()
    for part in re.split(r"[\s,]+", text.strip()):
        match = re.fullmatch(r"(\d+)(?:-(\d+))?", part)
        first, last = (int(match[1]), int(match[2] or match[1])) if match else (0, 0)
        if not 1 <= first <= last <= highest:
            raise Error(f"Not a number or range from 1 to {highest}: {part}")
        numbers.update(range(first, last + 1))
    return numbers


def _add(cfg, args) -> None:
    playlist_id = config.playlist_id(args.playlist)
    name = args.name or cfg.playlists.get(playlist_id) or playlist_id
    config.save_playlists({**cfg.playlists, playlist_id: name}, args.config)
    print(f"Added {name}")


def _remove(cfg, args) -> None:
    playlist_id = find_playlist(cfg.playlists, args.playlist)
    name = cfg.playlists[playlist_id]
    config.save_playlists({k: v for k, v in cfg.playlists.items() if k != playlist_id}, args.config)
    print(f"Removed {name}")


def find_playlist(playlists: dict[str, str], wanted: str) -> str:
    """Resolve a name, ID or URL to the ID of a selected playlist."""
    matches = [k for k, name in playlists.items() if name.casefold() == wanted.casefold()]
    if wanted in playlists:
        matches = [wanted]
    elif not matches and "list=" in wanted:
        matches = [k for k in playlists if k == config.playlist_id(wanted)]
    if not matches:
        raise Error(f"Not a selected playlist: {wanted}")
    if len(matches) > 1:
        raise Error(f"Several playlists are called {wanted}; use the ID")
    return matches[0]


def _status(cfg, args) -> None:
    from ytm_offline.download import index_library

    cfg = _narrow(cfg, args)
    library = index_library(cfg.music_dir)
    for playlist_id, name in cfg.playlists.items():
        manifest = cfg.manifest_dir / f"{playlist_id}.json"
        if not manifest.exists():
            print(f"{name}: not scraped yet")
            continue
        playlist = Playlist.load(manifest)
        have = sum(t.video_id in library for t in playlist.tracks)
        print(
            f"{name}: {have} of {len(playlist.tracks)} downloaded, "
            f"scraped {playlist.scraped_at[:10]}"
        )
    print(f"{len(library)} tracks in {cfg.music_dir}")


def _scrape(cfg, args) -> list[str]:
    from ytm_offline.scrape import scrape  # Playwright isn't needed by most commands

    return scrape(_narrow(cfg, args), show_browser=args.show_browser)


def _download(cfg, args) -> list[str]:
    from ytm_offline.download import download

    return download(_narrow(cfg, args))


def _sync(cfg, args) -> list[str]:
    # A playlist that fails to scrape keeps its last manifest, so still download.
    problems = _scrape(cfg, args) + _download(cfg, args)
    if cfg.plex_url:
        try:
            problems += _plex(cfg, args)
        except Error as e:
            problems.append(str(e))
    return problems


def _plex(cfg, args) -> list[str]:
    from ytm_offline.plex import update

    if not cfg.plex_url:
        raise Error("Add a [plex] section to the config first")
    return update(_narrow(cfg, args))


def _narrow(cfg, args):
    """Limit the config to the playlists named on the command line."""
    if not cfg.playlists:
        raise Error("No playlists selected. Try `ytm-offline playlists pick`.")
    if not args.only:
        return cfg
    ids = [find_playlist(cfg.playlists, wanted) for wanted in args.only]
    return replace(cfg, playlists={k: cfg.playlists[k] for k in ids})
