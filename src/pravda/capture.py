import asyncio
import logging
import tempfile
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlparse

from playwright.async_api import Download, Frame, Page, Response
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
        self.download: asyncio.Future[Download] = (
            asyncio.get_running_loop().create_future()
        )
        self.navigation: Response | None = None
        self.document: Response | None = None

    async def __aenter__(self) -> "_PageObserver":
        self._page.once("download", self._on_download)
        self._page.on("response", self._on_response)
        self._page.on("framenavigated", self._on_commit)
        return self

    async def __aexit__(self, *exc_info: object) -> None:
        if not self.download.done():
            self._page.remove_listener("download", self._on_download)
        self._page.remove_listener("response", self._on_response)
        self._page.remove_listener("framenavigated", self._on_commit)

    def _on_download(self, download: Download) -> None:
        self.download.set_result(download)

    def _on_response(self, response: Response) -> None:
        if (
            response.request.is_navigation_request()
            and response.frame is self._main_frame
        ):
            self.navigation = response

    def _on_commit(self, frame: Frame) -> None:
        # A download or 204 need not commit. History changes also emit this
        # event, so only associate a response with its own document URL.
        if (
            frame is self._main_frame
            and self.navigation is not None
            and self.navigation.url == frame.url.partition("#")[0]
        ):
            self.document = self.navigation

    async def wait_download(self, url: str, timeouts: Timeouts) -> Download:
        """Wait up to the download budget for the first download."""
        try:
            async with asyncio.timeout(timeouts.download):
                # A timeout must leave the unfired listener removable on exit.
                return await asyncio.shield(self.download)
        except TimeoutError as error:
            raise PlaywrightError(f"Download event did not fire for {url}") from error


async def capture_page(page: Page, url: str, timeouts: Timeouts) -> CaptureResult:
    """Navigate to *url* and capture its status, page artifacts, or download."""
    async with _PageObserver(page) as observer:
        error = None
        download = None
        try:
            await page.goto(url, wait_until="commit", timeout=timeouts.nav * 1000)
            await page.wait_for_load_state("load", timeout=timeouts.load * 1000)
        except PlaywrightError as exception:
            if "Download is starting" in (exception.message or ""):
                logger.info("Navigation became a download for %s", url)
                download = await observer.wait_download(url, timeouts)
            else:
                error = str(exception)
                logger.warning("Navigation error for %s: %s", url, error)

        return await _capture_artifacts(page, observer, timeouts, download, error)


# Playwright reinstalls this predicate if navigation destroys its context.
# A replacement document may be quiet while its scripts are still loading.
_DOM_QUIET = """
([quietMs, waitForLoad]) => {
    if (waitForLoad && document.readyState !== "complete") return false;
    return new Promise(resolve => {
        let timer;
        const observer = new MutationObserver(reset);
        function reset() {
            clearTimeout(timer);
            timer = setTimeout(() => {
                observer.disconnect();
                resolve(true);
            }, quietMs);
        }
        observer.observe(document, {
            childList: true, subtree: true, attributes: true,
        });
        reset();
    });
}
"""


async def _capture_html(
    page: Page, observer: _PageObserver, timeouts: Timeouts, *, wait_for_load: bool
) -> str:
    """Follow document replacements without restarting the DOM budget."""
    loop = asyncio.get_running_loop()
    # Reserve time for the read even if the DOM never goes quiet.
    settle_until = loop.time() + timeouts.dom_capture * 0.8
    async with asyncio.timeout(timeouts.dom_capture):
        while True:
            response = observer.navigation
            remaining = settle_until - loop.time()
            if remaining > 0:
                try:
                    handle = await page.wait_for_function(
                        _DOM_QUIET,
                        arg=[timeouts.dom_settle_quiet * 1000, wait_for_load],
                        timeout=remaining * 1000,
                    )
                    await handle.dispose()
                except PlaywrightTimeout:
                    pass  # The current DOM is still useful.

            # A slow navigation can commit during content() itself. Compare
            # responses, not URLs: a reload can replace the same URL.
            document = observer.document
            try:
                html = await page.content()
            except PlaywrightError:
                if observer.navigation is response:
                    raise
            else:
                if observer.document is document:
                    return html


async def _capture_artifacts(
    page: Page,
    observer: _PageObserver,
    timeouts: Timeouts,
    download: Download | None,
    error: str | None = None,
) -> CaptureResult:
    if download is not None:
        # The matching HAR entry supplies the status, not the last navigation.
        return CaptureResult(
            final_url=download.url,
            download=await _save_download(download, timeouts),
        )
    if observer.document is None:
        return CaptureResult(error=error or "No HTTP document committed")

    html = None
    try:
        # If load already timed out, settle the partial page as it stands.
        html = await _capture_html(
            page, observer, timeouts, wait_for_load=error is None
        )
    except (TimeoutError, PlaywrightError) as exception:
        failure = (
            f"DOM capture timeout after {timeouts.dom_capture:g}s"
            if isinstance(exception, TimeoutError)
            else f"Failed to capture DOM content: {exception}"
        )
        error = f"{error}\n{failure}" if error else failure

    # A failed follow-up navigation can leave Chromium on an internal error
    # page. Keep the last HTTP response and HAR, not the browser's error DOM.
    if not is_http_url(page.url):
        return CaptureResult(
            http_status=observer.document.status,
            final_url=observer.document.url,
            error=error or f"Navigation left the HTTP document for {page.url}",
        )
    return CaptureResult(
        http_status=observer.document.status,
        final_url=page.url,
        html=html,
        error=error,
    )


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

        download = observer.download.result() if observer.download.done() else None
        if download is None and page.url == "about:blank":
            if observer.navigation is None:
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

        return await _capture_artifacts(page, observer, timeouts, download)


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
