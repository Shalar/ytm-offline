"""Run the scrolling against a page built like YouTube Music's: an inner panel scrolls."""

import pytest
from playwright.sync_api import sync_playwright

from ytm_offline import Error, scrape

PAGE = """
<div style="height: 400px; overflow-y: auto">
  <ytmusic-playlist-shelf-renderer style="display: block"></ytmusic-playlist-shelf-renderer>
</div>
<script>
  const shelf = document.querySelector('ytmusic-playlist-shelf-renderer');
  const more = document.createElement('ytmusic-continuation-item-renderer');
  more.style = 'display: block; height: 20px';
  let shown = 0;
  function load() {
    for (let i = 0; i < 100 && shown < TOTAL; i++, shown++) {
      const row = document.createElement('ytmusic-responsive-list-item-renderer');
      row.style = 'display: block; height: 50px';
      const id = String(shown).padStart(11, '0');
      row.innerHTML = `<a class="title" href="https://x/watch?v=${id}">Song</a>`;
      shelf.append(row);
    }
    more.remove();
    if (shown < TOTAL) shelf.append(more);
  }
  load();
  new IntersectionObserver(e => { if (e[0].isIntersecting && !STUCK) load(); }).observe(more);
</script>
"""


@pytest.fixture
def scrape_page(monkeypatch):
    monkeypatch.setattr(scrape, "STALL_SECONDS", 2)
    with sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_page()

        def run(total, stuck=False, limit=500):
            html = PAGE.replace("TOTAL", str(total)).replace("STUCK", str(stuck).lower())
            page.unroute_all()
            page.route("**/*", lambda route: route.fulfill(body=html, content_type="text/html"))
            return scrape._scrape_playlist(page, "PL1", limit)

        yield run
        browser.close()


def test_loads_every_batch(scrape_page):
    assert len(scrape_page(250).tracks) == 250


def test_stops_at_the_limit_for_endless_mixes(scrape_page):
    assert len(scrape_page(900, limit=150).tracks) == 150


def test_half_loaded_playlist_is_an_error(scrape_page):
    with pytest.raises(Error, match="stopped loading after 100"):
        scrape_page(250, stuck=True)
