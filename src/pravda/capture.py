import asyncio
import logging
import tempfile
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlparse

from playwright.async_api import Download, Page
from playwright.async_api import Error as PlaywrightError
from playwright.async_api import TimeoutError as PlaywrightTimeout

from pravda.config import Timeouts

logger = logging.getLogger(__name__)


class DriveTimeoutError(Exception):
    """The caller's drive callback exceeded its wall-clock budget."""


def is_http_url(url: str) -> bool:
    """Whether *url* is an HTTP(S) URL with a hostname."""
    try:
        parsed = urlparse(url)
        return parsed.scheme in ("http", "https") and parsed.hostname is not None
    except ValueError:
        return False


@dataclass
class DownloadedBody:
    """A response Chrome downloaded instead of rendering or recording."""

    url: str
    data: bytes
    suggested_filename: str


@dataclass
class CaptureResult:
    """Pure evidence captured from a page — no persistence concerns."""

    http_status: int | None = None
    error: str | None = None
    final_url: str | None = None
    html: str | None = None
    download: DownloadedBody | None = None


# A callback that navigates and interacts with a fresh recording page.
DriveCallback = Callable[[Page, str], Awaitable[None]]


class _PageObserver:
    """Track the first download and main-frame navigation status."""

    def __init__(self, page: Page) -> None:
        self._page = page
        self._main_frame = page.main_frame
        self._download_seen = asyncio.Event()
        self.navigation_status: int | None = None
        self.download: Download | None = None

    async def __aenter__(self) -> "_PageObserver":
        self._page.on("download", self._on_download)
        self._page.on("response", self._on_response)
        return self

    async def __aexit__(self, *exc_info: object) -> None:
        self._page.remove_listener("download", self._on_download)
        self._page.remove_listener("response", self._on_response)

    def _on_download(self, download: Download) -> None:
        if self.download is None:
            self.download = download
            self._download_seen.set()

    def _on_response(self, response) -> None:
        if (
            response.request.is_navigation_request()
            and response.frame is self._main_frame
        ):
            self.navigation_status = response.status

    async def wait_download(self, url: str, timeouts: Timeouts) -> Download:
        """Wait up to the download budget for the first download."""
        try:
            async with asyncio.timeout(timeouts.download):
                await self._download_seen.wait()
        except asyncio.TimeoutError as error:
            raise PlaywrightError(f"Download event did not fire for {url}") from error
        assert self.download is not None
        return self.download


async def capture_page(page: Page, url: str, timeouts: Timeouts) -> CaptureResult:
    """Navigate to *url* and capture its status, page artifacts, or download."""
    async with _PageObserver(page) as observer:
        result = CaptureResult()
        download = None
        try:
            response = await page.goto(
                url, wait_until="commit", timeout=timeouts.nav * 1000
            )
            # Keep the committed response even if the load wait fails.
            result.http_status = response.status
            result.final_url = page.url
            await page.wait_for_load_state("load", timeout=timeouts.load * 1000)
        except PlaywrightError as exception:
            if "Download is starting" in (exception.message or ""):
                logger.info("Navigation became a download for %s", url)
                download = await observer.wait_download(url, timeouts)
                result.http_status = observer.navigation_status
                result.final_url = download.url
            else:
                result.error = str(exception)
                logger.warning("Navigation error for %s: %s", url, result.error)

        return await _capture_artifacts(page, timeouts, result, download)


async def _capture_html(page: Page, timeouts: Timeouts) -> str | None:
    """Give the DOM time to settle, then capture its current HTML."""
    try:
        async with asyncio.timeout(timeouts.dom_capture):
            # Reserve part of the budget for page.content() even if mutations
            # keep resetting the quiet timer until the settle deadline.
            settle_ms = timeouts.dom_capture * 1000 * 0.8
            # Attribute changes re-arm the quiet timer alongside structural ones:
            # late framework re-renders toggle layout classes long after load.
            await page.evaluate(
                """
                ([quietMs, settleMs]) => new Promise((resolve) => {
                    let quietTimer = setTimeout(finish, quietMs);
                    const deadlineTimer = setTimeout(finish, settleMs);
                    const observer = new MutationObserver(() => {
                        clearTimeout(quietTimer);
                        quietTimer = setTimeout(finish, quietMs);
                    });
                    function finish() {
                        clearTimeout(quietTimer);
                        clearTimeout(deadlineTimer);
                        observer.disconnect();
                        resolve();
                    }
                    observer.observe(document, {
                        childList: true,
                        subtree: true,
                        attributes: true,
                    });
                })
                """,
                [timeouts.dom_settle_quiet * 1000, settle_ms],
            )
            return await page.content()
    except (asyncio.TimeoutError, PlaywrightTimeout):
        logger.warning("Timeout capturing DOM content for %s", page.url)
    except PlaywrightError as exception:
        logger.warning("Failed to capture DOM content for %s: %s", page.url, exception)
    return None


async def _capture_artifacts(
    page: Page,
    timeouts: Timeouts,
    result: CaptureResult,
    download: Download | None,
) -> CaptureResult:
    if download is not None:
        result.download = await _save_download(download, timeouts)
    elif result.http_status is not None:
        result.html = await _capture_html(page, timeouts)
    return result


async def capture_driven(
    page: Page, url: str, drive: DriveCallback, timeouts: Timeouts
) -> CaptureResult:
    """Run *drive*, then capture the resulting HTTP(S) page or download."""
    async with _PageObserver(page) as observer:
        deadline = asyncio.timeout(timeouts.drive)
        try:
            async with deadline:
                await drive(page, url)
        except TimeoutError as error:
            if not deadline.expired():
                raise
            raise DriveTimeoutError(
                f"drive callback exceeded {timeouts.drive:g}s budget"
            ) from error

        download = observer.download
        if download is None and page.url == "about:blank":
            if observer.navigation_status is None:
                raise ValueError(
                    "drive returned before navigating the page; "
                    "call page.goto(...) before returning"
                )
            download = await observer.wait_download(url, timeouts)

        final_url = download.url if download is not None else page.url
        if not is_http_url(final_url):
            raise ValueError(
                f"drive ended on a non-HTTP(S) URL {final_url!r}; "
                "navigate to an http(s) URL before returning"
            )

        result = CaptureResult(
            http_status=observer.navigation_status, final_url=final_url
        )
        return await _capture_artifacts(page, timeouts, result, download)


async def _save_download(download: Download, timeouts: Timeouts) -> DownloadedBody:
    """Save a remote download or propagate the recovery failure."""
    try:
        with tempfile.TemporaryDirectory() as download_dir:
            download_path = Path(download_dir) / "download"
            async with asyncio.timeout(timeouts.download):
                await download.save_as(str(download_path))
                return DownloadedBody(
                    url=download.url,
                    data=download_path.read_bytes(),
                    suggested_filename=download.suggested_filename,
                )
    except asyncio.TimeoutError as error:
        raise PlaywrightError(
            f"Download save exceeded {timeouts.download:g}s budget for {download.url}"
        ) from error
