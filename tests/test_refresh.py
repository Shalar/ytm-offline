"""Cookies that YouTube replaces during a scrape must reach cookies.txt."""

import pytest

from ytm_offline import cookies
from ytm_offline.config import Config
from ytm_offline.scrape import open_page

URL = "https://music.youtube.com/"


def cookie(name, value):
    return cookies.Cookie(".youtube.com", "/", True, True, 4_000_000_000, name, value)


@pytest.fixture
def cfg(tmp_path):
    cfg = Config(data_dir=tmp_path)
    cookies.save([cookie("LOGIN_INFO", "login"), cookie("SIDTS", "old")], cfg.cookies_file)
    return cfg


def visit(page, set_cookie):
    headers = {"Set-Cookie": set_cookie, "Content-Type": "text/html"}
    page.route("**/*", lambda route: route.fulfill(body="hi", headers=headers))
    page.goto(URL)


def saved(cfg):
    return {c.name: c.value for c in cookies.load(cfg.cookies_file)}


def test_refreshed_cookie_is_saved(cfg):
    with open_page(cfg) as page:
        visit(page, "SIDTS=new; Domain=.youtube.com; Path=/; Secure; HttpOnly; Max-Age=9999")
    assert saved(cfg) == {"LOGIN_INFO": "login", "SIDTS": "new"}


def test_sign_out_is_not_saved(cfg):
    with open_page(cfg) as page:
        visit(page, "LOGIN_INFO=; Domain=.youtube.com; Path=/; Secure; Max-Age=0")
    assert saved(cfg) == {"LOGIN_INFO": "login", "SIDTS": "old"}


def test_cookies_pushed_meanwhile_win(cfg):
    with open_page(cfg):
        cookies.save([cookie("LOGIN_INFO", "pushed")], cfg.cookies_file)
    assert saved(cfg) == {"LOGIN_INFO": "pushed"}
