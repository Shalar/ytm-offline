"""Read YouTube cookies from Firefox, and store them as a Netscape cookies.txt."""

import os
import re
import shlex
import shutil
import sqlite3
import subprocess
import tempfile
import urllib.request
from dataclasses import dataclass
from pathlib import Path

from ytm_offline import Error

FIREFOX_ROOTS = [
    "~/.config/mozilla/firefox",
    "~/.mozilla/firefox",
    "~/snap/firefox/common/.mozilla/firefox",
    "~/.var/app/org.mozilla.firefox/.mozilla/firefox",
    "~/Library/Application Support/Firefox/Profiles",
    "~/AppData/Roaming/Mozilla/Firefox/Profiles",
]
HEADER = "# Netscape HTTP Cookie File"
HTTP_ONLY = "#HttpOnly_"
LOGIN_COOKIE = "LOGIN_INFO"


@dataclass(frozen=True)
class Cookie:
    domain: str
    path: str
    secure: bool
    http_only: bool
    expires: int  # Unix seconds; 0 for a session cookie
    name: str
    value: str

    @classmethod
    def from_playwright(cls, c: dict) -> "Cookie":
        return cls(
            domain=c["domain"],
            path=c["path"],
            secure=c["secure"],
            http_only=c["httpOnly"],
            expires=max(0, int(c["expires"])),
            name=c["name"],
            value=c["value"],
        )

    def for_playwright(self) -> dict:
        return {
            "name": self.name,
            "value": self.value,
            "domain": self.domain,
            "path": self.path,
            "secure": self.secure,
            "httpOnly": self.http_only,
            "expires": self.expires or -1,
        }


def read_firefox(profile: Path) -> list[Cookie]:
    db = profile / "cookies.sqlite"
    if not db.exists():
        raise Error(f"No cookies.sqlite in {profile}")
    # Firefox locks the database while it runs, so read a copy. Recent changes
    # are still in the -wal file, so that has to come along.
    with tempfile.TemporaryDirectory(prefix="ytm-offline-") as tmp:
        for suffix in ("", "-wal"):
            source = db.with_name(db.name + suffix)
            if source.exists():
                shutil.copyfile(source, Path(tmp) / source.name)
        conn = sqlite3.connect(Path(tmp) / db.name)
        try:
            # Non-empty originAttributes means a container tab or partitioned cookie.
            rows = conn.execute(
                """SELECT host, path, isSecure, isHttpOnly, expiry, name, value
                   FROM moz_cookies
                   WHERE (host = 'youtube.com' OR host LIKE '%.youtube.com')
                     AND originAttributes = ''"""
            ).fetchall()
        except sqlite3.Error as e:
            raise Error(f"Could not read {db}: {e}") from None
        finally:
            conn.close()
    return [
        Cookie(host, path, bool(secure), bool(http_only), _seconds(expiry), name, value)
        for host, path, secure, http_only, expiry, name, value in rows
    ]


def _seconds(expiry: int) -> int:
    """Newer Firefox versions store the expiry in milliseconds, older ones in seconds."""
    return expiry // 1000 if expiry > 100_000_000_000 else expiry


def is_signed_in(cookies: list[Cookie]) -> bool:
    return any(c.name == LOGIN_COOKIE for c in cookies)


def is_live(cookies: list[Cookie]) -> bool:
    """Ask YouTube Music whether it still accepts this session."""
    request = urllib.request.Request(
        "https://music.youtube.com/",
        headers={
            # An unknown client gets an "unsupported browser" page instead.
            "User-Agent": "Mozilla/5.0 (X11; Linux x86_64; rv:140.0) Gecko/20100101 Firefox/140.0",
            "Cookie": "; ".join(f"{c.name}={c.value}" for c in cookies),
        },
    )
    try:
        with urllib.request.urlopen(request, timeout=20) as response:
            page = response.read().decode("utf-8", errors="replace")
    except OSError as e:
        raise Error(f"Could not reach YouTube Music: {e}") from None
    match = re.search(r'"LOGGED_IN":\s*(true|false)', page)
    if not match:
        raise Error("YouTube Music's page did not say whether the session is signed in")
    return match[1] == "true"


def find_profile(wanted: str | None) -> Path:
    roots = [Path(r).expanduser() for r in FIREFOX_ROOTS]
    if wanted:
        candidates = [Path(wanted).expanduser(), *(root / wanted for root in roots)]
        for candidate in candidates:
            if (candidate / "cookies.sqlite").exists():
                return candidate
        raise Error(f"Firefox profile not found: {wanted}")

    profiles = [db.parent for root in roots for db in sorted(root.glob("*/cookies.sqlite"))]
    signed_in = [p for p in profiles if is_signed_in(read_firefox(p))]
    if len(signed_in) == 1:
        return signed_in[0]
    if not signed_in:
        raise Error("No Firefox profile is signed in to YouTube. Sign in at music.youtube.com.")
    names = "\n".join(f"  {p.name}" for p in signed_in)
    raise Error(f"Several Firefox profiles are signed in; set firefox.profile to one of:\n{names}")


def save(cookies: list[Cookie], path: Path) -> None:
    lines = [HEADER]
    for c in cookies:
        prefix = HTTP_ONLY if c.http_only else ""
        fields = [
            prefix + c.domain,
            _flag(c.domain.startswith(".")),
            c.path,
            _flag(c.secure),
            str(c.expires),
            c.name,
            c.value,
        ]
        lines.append("\t".join(fields))
    path.parent.mkdir(parents=True, exist_ok=True)
    # These cookies are a login: write them owner-only, and swap the file in whole.
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".cookies-")
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")
    os.replace(tmp, path)


def _flag(value: bool) -> str:
    return "TRUE" if value else "FALSE"


def load(path: Path) -> list[Cookie]:
    if not path.exists():
        raise Error(f"No cookies at {path}. Run `ytm-offline cookies` first.")
    cookies = []
    for line in path.read_text(encoding="utf-8").splitlines():
        http_only = line.startswith(HTTP_ONLY)
        line = line.removeprefix(HTTP_ONLY)
        fields = line.split("\t")
        if line.startswith("#") or len(fields) != 7:
            continue
        domain, _, cookie_path, secure, expires, name, value = fields
        cookies.append(
            Cookie(
                domain,
                cookie_path,
                secure == "TRUE",
                http_only,
                _seconds(int(expires or 0)),
                name,
                value,
            )
        )
    return cookies


def push(path: Path, host: str, remote_path: str) -> None:
    """Copy the cookies over ssh, owner-only and atomically."""
    target = shlex.quote(remote_path)
    script = (
        f'umask 077 && mkdir -p "$(dirname {target})" '
        f"&& cat > {target}.new && mv {target}.new {target}"
    )
    with open(path, "rb") as f:
        result = subprocess.run(["ssh", "-o", "BatchMode=yes", "--", host, script], stdin=f)
    if result.returncode:
        raise Error(f"Could not copy the cookies to {host}")
