import asyncio
import re
from dataclasses import replace
from pathlib import Path

import pytest
from playwright.async_api import Browser, Page
from playwright.async_api import TimeoutError as PlaywrightTimeout

from pravda import InfrastructureError, Pravda, Timeouts
from pravda.capture import _save_download, capture_page
from tests.helpers import FIXTURES, fulfill_html, fulfill_pdf


@pytest.fixture()
async def page(browser: Browser):
    context = await browser.new_context()
    page = await context.new_page()
    try:
        yield page
    finally:
        await context.close()


@pytest.mark.asyncio
async def test_capture_unreachable_browser_propagates(storage):
    """A dead browser endpoint is infrastructure: it propagates, capturing nothing."""
    pravda = Pravda("ws://127.0.0.1:1", storage)

    with pytest.raises(InfrastructureError):
        await pravda.capture("https://example.com")


@pytest.mark.asyncio
async def test_capture_page_returns_evidence(page: Page, timeouts: Timeouts):
    """Capture a page using a routed fixture and inspect the evidence."""
    await page.route("https://example.com", fulfill_html)

    result = await capture_page(page, "https://example.com", timeouts)

    assert result.http_status == 200
    assert result.error is None
    assert result.final_url == "https://example.com/"

    assert "Hello from Pravda" in result.html


@pytest.mark.asyncio
async def test_capture_page_downloads_pdf(page: Page):
    """A URL serving application/pdf is captured as a downloaded body."""
    await page.route("https://example.com/doc.pdf", fulfill_pdf)

    result = await capture_page(page, "https://example.com/doc.pdf", Timeouts())

    assert result.http_status == 200
    assert result.error is None
    assert result.final_url == "https://example.com/doc.pdf"

    assert result.download is not None
    assert result.download.url == "https://example.com/doc.pdf"
    assert result.download.data == (FIXTURES / "sample.pdf").read_bytes()
    assert result.html is None


@pytest.mark.asyncio
async def test_capture_page_goto_timeout_skips_captures(page: Page):
    """A navigation that never commits skips captures entirely."""

    async def fake_goto(*args, **kwargs):
        raise PlaywrightTimeout("Navigation timeout")

    page.goto = fake_goto

    result = await capture_page(page, "https://timeout.example.com", Timeouts())

    assert result.http_status is None
    assert result.error is not None
    assert result.final_url is None

    assert result.html is None


@pytest.mark.asyncio
async def test_http_commit_captured_when_load_times_out(page: Page):
    """HTTP status comes from commit even when load times out."""
    # Hang the image so `load` never fires, but serve the HTML fine.
    await page.route(
        "https://slow.example.com/slow-resource.png",
        lambda route: asyncio.Event().wait(),  # never resolves
    )
    await page.route(
        "https://slow.example.com",
        lambda route: route.fulfill(
            body=(FIXTURES / "blocking.html").read_text(),
            headers={"content-type": "text/html"},
        ),
    )

    timeouts = replace(Timeouts(), load=0.2, dom_settle_quiet=0.05)
    result = await capture_page(page, "https://slow.example.com", timeouts=timeouts)

    assert result.http_status == 200
    assert result.final_url == "https://slow.example.com/"

    assert result.error is not None

    assert result.html is not None


@pytest.mark.asyncio
async def test_capture_page_waits_for_dom_settle(page: Page):
    """Late DOM re-renders land in the captured HTML instead of the initial state."""
    await page.route(
        "https://example.com",
        lambda route: route.fulfill(
            body=(FIXTURES / "hydrating.html").read_text(),
            headers={"content-type": "text/html"},
        ),
    )

    # A deliberate race with the settle heuristic: the quiet window must
    # outlast the fixture's 100ms mutation gaps, or the DOM settles too
    # early and captures a pre-hydration state.
    result = await capture_page(
        page, "https://example.com", replace(Timeouts(), dom_settle_quiet=0.2)
    )

    assert "final" in result.html
    assert 'class="twelve-column-grid"' in result.html
    assert ">loading<" not in result.html
    assert ">intermediate<" not in result.html
    assert ">still-hydrating<" not in result.html


@pytest.mark.asyncio
async def test_capture_follows_slow_navigation_during_dom_read(page: Page):
    """The next document arrives after the first page's quiet window."""
    start = "https://example.com/start"
    destination = "https://example.com/roster"
    await page.route(
        start,
        lambda route: route.fulfill(status=202, path=FIXTURES / "redirect.html"),
    )

    async def slow_roster(route):
        await asyncio.sleep(0.4)
        await route.fulfill(
            content_type="text/html",
            body='<main>Loading</main><script src="/roster.js"></script>',
        )

    async def slow_script(route):
        # A quiet DOM before the new document loads is not the final roster.
        await asyncio.sleep(0.4)
        await route.fulfill(
            content_type="application/javascript",
            body="document.querySelector('main').textContent = 'final'",
        )

    await page.route(destination, slow_roster)
    await page.route("https://example.com/roster.js", slow_script)
    result = await capture_page(page, start, Timeouts(dom_settle_quiet=0.2))

    assert result.error is None
    assert result.final_url == destination
    assert result.http_status == 200
    assert ">final<" in result.html


@pytest.mark.asyncio
async def test_failed_follow_up_keeps_http_document_not_browser_error(page: Page):
    start = "https://example.com/start"
    await page.route(
        start,
        lambda route: route.fulfill(status=202, path=FIXTURES / "redirect.html"),
    )
    await page.route("https://example.com/roster", lambda route: route.abort())
    result = await capture_page(page, start, Timeouts(dom_settle_quiet=0.2))

    assert result.error is not None
    assert result.http_status == 202
    assert result.final_url == start
    assert result.html is None


@pytest.mark.asyncio
async def test_capture_page_never_settling_dom_keeps_current_html(page: Page):
    """Continuous attribute mutations delay capture, but don't lose the HTML."""
    await page.route(
        "https://example.com",
        lambda route: route.fulfill(
            body=(FIXTURES / "ticker.html").read_text(),
            headers={"content-type": "text/html"},
        ),
    )
    timeouts = replace(Timeouts(), dom_settle_quiet=0.25, dom_capture=1)
    result = await capture_page(page, "https://example.com", timeouts=timeouts)

    assert result.http_status == 200
    assert result.error is None
    assert result.html is not None
    # A quiet window alone ends after two or three ticks if attributes are ignored.
    tick = re.search(r'data-tick="(\d+)">ticker</main>', result.html)
    assert tick is not None and int(tick[1]) >= 4


class _FakeDownload:
    """Minimal duck-typed stand-in for a Playwright ``Download``."""

    def __init__(self, save_error):
        self.url = "https://example.com/file.bin"
        self.suggested_filename = "file.bin"
        self._save_error = save_error

    async def save_as(self, path):
        if self._save_error is not None:
            raise self._save_error
        Path(path).write_bytes(b"data")


@pytest.mark.asyncio
async def test_save_download_failure_propagates():
    download = _FakeDownload(save_error=OSError("disk full"))
    with pytest.raises(OSError, match="disk full"):
        await _save_download(download, Timeouts())
