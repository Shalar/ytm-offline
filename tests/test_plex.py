import json
import re
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Thread
from urllib.parse import parse_qs, urlparse

import pytest

from ytm_offline import plex
from ytm_offline.config import Config
from ytm_offline.manifest import Playlist, Track

IDS = [f"{n:011}" for n in range(250)]


class FakePlex(BaseHTTPRequestHandler):
    """The few Plex endpoints we use. New files only show up after a refresh."""

    def handle_any(self):
        url = urlparse(self.path)
        q = {k: v[0] for k, v in parse_qs(url.query).items()}
        s, route = self.server, f"{self.command} {url.path}"
        s.log.append(route)
        if self.headers["X-Plex-Token"] != "secret":
            return self.send_error(401)
        keys = q.get("uri", "").rpartition("/")[2].split(",")
        body = {}
        if route == "GET /identity":
            body = {"machineIdentifier": "m"}
        elif route == "GET /library/sections":
            body = {"Directory": [{"key": "8", "type": "artist"}, {"key": "1", "type": "movie"}]}
        elif route == "GET /library/sections/8/refresh":
            s.known = s.files
        elif route == "GET /library/sections/8/all":
            files = [(f"k{int(v)}", f"/media/A - B [{v}].m4a") for v in s.known]
            body = {
                "Metadata": [{"ratingKey": k, "Media": [{"Part": [{"file": f}]}]} for k, f in files]
            }
        elif route == "GET /playlists":
            body = {"Metadata": [{"ratingKey": k, "title": t} for k, (t, _) in s.lists.items()]}
        elif route == "POST /playlists":
            s.lists["p1"] = (q["title"], keys)
            body = {"Metadata": [{"ratingKey": "p1"}]}
        elif match := re.fullmatch(r"/playlists/(\w+)/items", url.path):
            items = s.lists[match[1]][1]
            if self.command == "PUT":
                items += keys
            elif self.command == "DELETE":
                items.clear()
            body = {"Metadata": [{"ratingKey": k} for k in items]}
        self.send_response(200)
        self.end_headers()
        self.wfile.write(json.dumps({"MediaContainer": body}).encode())

    do_GET = do_POST = do_PUT = do_DELETE = handle_any

    def log_message(self, *args):
        pass


@pytest.fixture
def server(monkeypatch):
    monkeypatch.setattr(plex, "POLL_SECONDS", 0)
    server = ThreadingHTTPServer(("127.0.0.1", 0), FakePlex)
    server.known, server.files, server.lists, server.log = IDS[:200], IDS, {}, []
    Thread(target=server.serve_forever, daemon=True).start()
    yield server
    server.shutdown()


@pytest.fixture
def cfg(tmp_path, server):
    preferences = tmp_path / "Preferences.xml"
    preferences.write_text('<Preferences PlexOnlineToken="secret"/>')
    music = tmp_path / "music"
    music.mkdir()
    for video_id in IDS:
        (music / f"A - B [{video_id}].m4a").touch()
    return Config(
        playlists={"PL1": "Road Trip"},
        music_dir=music,
        data_dir=tmp_path,
        plex_url=f"http://127.0.0.1:{server.server_port}",
        plex_preferences=preferences,
    )


def save(cfg, ids):
    Playlist("PL1", "Road Trip", "2026", [Track(i, "T") for i in ids]).save(cfg.manifest_dir)


def test_create_scan_replace_and_leave_alone(cfg, server):
    save(cfg, IDS)
    assert plex.update(cfg) == []
    assert server.lists["p1"] == ("Road Trip", [f"k{n}" for n in range(250)])
    assert "GET /library/sections/8/refresh" in server.log

    server.log.clear()
    assert plex.update(cfg) == []
    assert not [r for r in server.log if not r.startswith("GET")]
    assert "GET /library/sections/8/refresh" in server.log  # every run asks for a scan

    save(cfg, IDS[5:2:-1])
    assert plex.update(cfg) == []
    assert server.lists == {"p1": ("Road Trip", ["k5", "k4", "k3"])}


def test_never_touches_a_playlist_it_did_not_make(cfg, server):
    server.lists["mine"] = ("Road Trip", ["k1"])
    save(cfg, IDS[:3])
    assert "didn't make" in plex.update(cfg)[0]
    assert server.lists == {"mine": ("Road Trip", ["k1"])}


def test_tracks_plex_lacks_are_reported(cfg, server):
    server.files = IDS[:200]
    save(cfg, IDS[198:202])
    assert "hasn't added 2" in plex.update(cfg)[0]
    assert server.lists["p1"][1] == ["k198", "k199"]
