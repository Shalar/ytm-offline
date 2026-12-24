# ytm-offline

Keeps a local copy of your YouTube Music playlists, private ones and personal mixes included, for Plex
or any other music player.

It reads your playlists from the YouTube Music website, has [yt-dlp](https://github.com/yt-dlp/yt-dlp)
download the songs you don't have yet, adds tags and album art, and writes an `.m3u` for each
playlist. It can also create the playlists in Plex.

> [!NOTE]
> **This is a personal project, and it comes with no support.** I made it for my own setup, and it
> will break whenever YouTube changes something. I don't plan to answer issues or feature requests.
> You're welcome to take it, change it and make it your own.

## What you need

Everything runs on one ordinary computer. You don't need a server.

- **Linux.** That is all I've tested. macOS may work.
- **Python 3.11 or newer**, [pipx](https://pipx.pypa.io) and **ffmpeg**.
- **Firefox, signed in to [music.youtube.com](https://music.youtube.com).** Your sign-in is read from
  Firefox; the tool never asks for your password. Other browsers aren't supported.
- **A folder for the music**, with room for about 10 MB per song.
- **Plex** is optional.

## Set up

**1. Install it.**

```sh
pipx install git+https://github.com/Shalar/ytm-offline
```

**2. Create the config file and download the browser it uses.**

```sh
ytm-offline init
```

**3. Say where the music goes.** Open `~/.config/ytm-offline/config.toml` and set `music_dir`:

```toml
music_dir = "~/Music"
```

**4. Save your YouTube sign-in** from Firefox.

```sh
ytm-offline cookies
```

**5. Choose playlists.** Type the numbers of the ones you want, then press Enter on an empty line to
save. Liked Music is selected to begin with.

```sh
ytm-offline playlists pick
```

**6. Check that everything is ready.** Every line should start with `ok`.

```sh
ytm-offline check
```

## Use it

```sh
ytm-offline sync
```

The first sync takes a while, at roughly 15 seconds per new song. Later ones only fetch what's new. You
can stop it at any time and run it again to continue.

To sync every night, add a line like this with `crontab -e`:

```
30 4 * * * $HOME/.local/bin/ytm-offline sync > $HOME/ytm-offline.log 2>&1
```

### All commands

| Command | What it does |
| --- | --- |
| `init` | Create the config file and download the browser |
| `cookies` | Save your YouTube sign-in from Firefox, if YouTube still accepts it |
| `check` | Test the sign-in, browser, ffmpeg and music folder. `--firefox` tests Firefox's own sign-in too |
| `playlists` | List the selected playlists |
| `playlists pick` | Choose from your library and the mixes YouTube makes for you |
| `playlists add URL [NAME]` | Add one by link |
| `playlists remove NAME` | Stop syncing one; its songs are kept |
| `status` | Show how much of each playlist you have |
| `sync` | Do everything: the next three commands in order |
| `scrape` | Read the playlists |
| `download` | Download missing songs and write the `.m3u` files |
| `plex` | Create or replace the playlists in Plex |

`status`, `sync`, `scrape`, `download` and `plex` work on all selected playlists, or only the ones you
name: `ytm-offline sync "Road Trip"`. The exit code is 1 if anything failed, and the failures are listed
at the end.

## What you get

```
Music/
├── Road Trip.m3u
└── The Placeholders/
    └── Lanterns/
        └── The Placeholders - Paper Lanterns [aaaaaaaaa-1].m4a
```

- The code in brackets is the YouTube video ID. It's how a song is recognised as already downloaded, so
  you can move files around, but keep that part of the name.
- Songs are never deleted, even when they leave a playlist.
- The `.m3u` is rewritten on every sync to match the playlist.
- Personal mixes have no end, so they stop at `endless_limit` songs (500 unless you change it).
- Playlists are named after the names under `[playlists]` in the config, which you can edit.

## Optional extras

### Plex

Plex ignores `.m3u` files when it scans, so the playlists are created through its API instead. Add this
to the config:

```toml
[plex]
url = "http://127.0.0.1:32400"
preferences = "/path/to/Plex Media Server/Preferences.xml"
```

`preferences` is Plex's own settings file, which its access token is read from. If you can't read that
file, set `token = "..."` instead, and keep the config private: the token gives full access to your Plex
server.

Your music folder must already be in a Plex music library. Each sync then ends by having Plex scan its
music libraries and updating the playlists. It only replaces playlists that it made itself.

### Music on a different computer

Most people can skip this. If your music lives on another machine, such as a home server, install the
tool on both. On the one with Firefox, set `host` under `[push]` in the config, then run
`ytm-offline cookies --push` to copy your sign-in over SSH. Do everything else on the other machine.
Push once each time you sign in, not on a schedule: the other machine keeps its copy fresh, and a later
push would replace it with an older one.

## When something goes wrong

Start with `ytm-offline check`.

- **"The session is signed out"**: sign in again in Firefox, then repeat `ytm-offline cookies`.
  YouTube replaces its cookies as they are used, and older copies can stop
  working. To make a sign-in last, use a separate Firefox profile only for this, and leave YouTube closed
  there afterwards. Don't sign out, as that ends the session everywhere.
- **"Several Firefox profiles are signed in"**: set `profile` under `[firefox]` in the config to one of
  the names it lists.
- **Downloads fail**: yt-dlp probably needs an update:
  `pipx runpip ytm-offline install -U "yt-dlp[default,deno]"`
- **Chromium won't start**: run `ytm-offline init` again. If it still won't start, your system may lack
  libraries it needs; Playwright can install them on Debian and Ubuntu:
  `sudo ~/.local/share/pipx/venvs/ytm-offline/bin/playwright install-deps chromium`
- **"No tracks found"**: YouTube has probably changed its page. What the tool looks for is at the top of
  [`scrape.py`](src/ytm_offline/scrape.py).

## Keep in mind

`~/.local/share/ytm-offline/cookies.txt` lets anyone who has it use YouTube as you. Don't share it.

Downloading may break YouTube's terms of service and, depending on where you live and what you download,
copyright law. What you use this for is up to you. It isn't affiliated with YouTube, Google or Plex.

## Changing it

```sh
git clone https://github.com/Shalar/ytm-offline && cd ytm-offline
python3 -m venv .venv && .venv/bin/pip install -e '.[dev]'
.venv/bin/playwright install chromium
.venv/bin/pytest && .venv/bin/ruff check .
```

| File | Job |
| --- | --- |
| `cookies.py` | Read the sign-in from Firefox, test it, copy it |
| `scrape.py` | Read playlists from the website |
| `manifest.py` | The JSON saved for each playlist, between scraping and downloading |
| `download.py` | Run yt-dlp, add tags and art, write the `.m3u` |
| `plex.py` | Update Plex |

## License

[GPL-3.0-or-later](LICENSE)
