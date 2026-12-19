"""Configured browser capture."""

import asyncio
import json
import logging
import tempfile
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from justhtml import JustHTML
from justhtml.transforms import Drop
from playwright.async_api import BrowserContext, async_playwright
from playwright.async_api import Error as PlaywrightError

from pravda.capture import (
    CaptureResult,
    DriveCallback,
    DriveTimeoutError,
    capture_driven,
    capture_page,
    is_http_url,
)
from pravda.config import Timeouts
from pravda.http_archive import capture_http_archive, store_download
from pravda.snapshots import Snapshot
from pravda.storage import Storage

logger = logging.getLogger(__name__)

# Playwright has one Error type, so capture failures are returned as
# failed snapshots rather than raised: page failure and browser noise
# ("Target crashed") can't be told apart.

# Browser setup is Pravda's machinery, not a knob: one fixed budget, in
# seconds.
_SETUP_BUDGET = 30.0


class InfrastructureError(Exception):
    """The browser endpoint never came up; nothing about the URL was attempted."""


class _FinalizationError(Exception):
    """The recording could not be finalized."""


@dataclass
class StoredArtifacts:
    """Stored artifact paths and manifest produced by finalization."""

    rendered_html: str | None = None
    http_archive: dict | None = None


async def _close_context(context: BrowserContext, timeouts: Timeouts) -> None:
    """Close the recording context, flushing its HAR to disk."""
    try:
        async with asyncio.timeout(timeouts.close):
            await context.close()
    except TimeoutError as error:
        raise _FinalizationError(
            f"browser context close exceeded {timeouts.close:g}s budget"
        ) from error
    except Exception as error:
        raise _FinalizationError(f"browser context close failed: {error}") from error


async def _store_artifacts(
    result: CaptureResult, http_archive_path: Path, storage: Storage
) -> StoredArtifacts:
    """Store captured evidence; the context must be closed so its HAR is flushed."""
    if result.final_url is None:
        return StoredArtifacts()
    if not http_archive_path.exists():
        raise _FinalizationError(
            "browser context closed without producing an HTTP archive"
        )

    rendered_html = None
    if result.html is not None:
        rendered_html = await storage.put_artifact(
            result.html.encode(), "html", result.final_url
        )

    http_archive = await capture_http_archive(
        http_archive_path, result.final_url, storage
    )
    if http_archive is None:
        raise _FinalizationError("browser context produced an invalid HTTP archive")
    if result.download is not None:
        result.http_status = await store_download(
            http_archive, result.download, storage
        )
        if result.http_status is None:
            result.error = "No matching HAR response for download"

    return StoredArtifacts(rendered_html=rendered_html, http_archive=http_archive)


async def _capture(
    url: str,
    *,
    drive: DriveCallback | None,
    browser_ws_url: str,
    storage: Storage,
    timeouts: Timeouts,
) -> Snapshot:
    logger.info("Capturing %s", url)

    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        http_archive_path = Path(tmp) / "record.zip"
        async with async_playwright() as playwright:
            # No browser.close(): stopping the driver disconnects, and the
            # endpoint closes this connection's contexts and browsers on
            # disconnect.
            try:
                async with asyncio.timeout(_SETUP_BUDGET):
                    browser = await playwright.chromium.connect(browser_ws_url)
                    context = await browser.new_context(
                        record_har_path=str(http_archive_path),
                        record_har_content="attach",
                    )
                    page = await context.new_page()
            except TimeoutError as error:
                raise InfrastructureError(
                    f"browser connection setup exceeded {_SETUP_BUDGET:g}s budget"
                ) from error
            except Exception as error:
                raise InfrastructureError(
                    f"browser connection setup failed: {error}"
                ) from error

            artifacts = StoredArtifacts()
            deadline = asyncio.timeout(timeouts.snapshot)
            try:
                async with deadline:
                    if drive is None:
                        result = await capture_page(page, url, timeouts)
                    else:
                        result = await capture_driven(page, url, drive, timeouts)
                    await _close_context(context, timeouts)
            except TimeoutError:
                if not deadline.expired():
                    raise
                result = CaptureResult(
                    error=f"capture exceeded {timeouts.snapshot:g}s wall-clock budget"
                )
            except (DriveTimeoutError, PlaywrightError, _FinalizationError) as error:
                result = CaptureResult(error=str(error))
            else:
                # Artifact storage has no deadline and its errors propagate.
                try:
                    artifacts = await _store_artifacts(
                        result, http_archive_path, storage
                    )
                except _FinalizationError as error:
                    result = CaptureResult(error=str(error))

    snapshot = Snapshot(
        id=uuid.uuid4(),
        url=url,
        final_url=result.final_url,
        captured_at=datetime.now(timezone.utc),
        http_status=result.http_status,
        error=result.error,
        rendered_html=artifacts.rendered_html,
        http_archive=artifacts.http_archive,
    )
    logger.log(
        logging.ERROR if snapshot.error is not None else logging.INFO,
        "Captured %s id=%s: status=%s http_archive=%s error=%s",
        snapshot.url,
        snapshot.id,
        snapshot.http_status,
        snapshot.http_archive is not None,
        snapshot.error,
    )
    return snapshot


def _text_json(html: bytes) -> bytes:
    document = JustHTML(
        html.decode(),
        sanitize=False,
        scripting_enabled=False,
        transforms=[Drop("head, script, style, noscript, template")],
    )
    # NUL cannot occur in parsed HTML text. Source newlines, unlike block
    # boundaries, are ordinary whitespace within a passage.
    text = document.to_text(separator="\0", separator_blocks_only=True, strip=False)
    blocks = [" ".join(block.split()) for block in text.split("\0") if block.strip()]
    return json.dumps(blocks, ensure_ascii=False).encode()


class Pravda:
    """Configured async entry point for evidence capture.

    Each concurrent capture owns its browser connection, recording
    context, and temporary directory.
    """

    def __init__(
        self,
        browser_ws_url: str,
        storage: Storage,
        *,
        timeouts: Timeouts = Timeouts(),
    ) -> None:
        self._timeouts = timeouts
        self._storage = storage
        self._browser_ws_url = browser_ws_url

    async def capture(
        self, url: str, *, drive: DriveCallback | None = None
    ) -> Snapshot:
        """Capture an HTTP(S) URL and return the snapshot value.

        Without *drive*, Pravda navigates and waits for normal page load. With
        *drive*, the callback owns navigation and interaction on the supplied
        recording page; Pravda then captures its current state. The first
        download triggered by the callback becomes the capture subject.

        The snapshot is a value: a failed capture is returned with
        ``error`` set rather than raised; persisting snapshots is the
        caller's policy.
        """
        if not is_http_url(url):
            raise ValueError(f"capture URL must be http(s), got {url!r}")
        return await _capture(
            url,
            drive=drive,
            browser_ws_url=self._browser_ws_url,
            storage=self._storage,
            timeouts=self._timeouts,
        )

    async def derive_text(self, standalone_html: str) -> str:
        """Store the HTML's text blocks as a JSON array and return its path.

        Derivation reads only the stored HTML, including hidden content. Keep
        both artifact paths with any citations by block index.
        """
        html = await self._storage.read_artifact(standalone_html)
        data = await asyncio.to_thread(_text_json, html)
        return await self._storage.put_derived_artifact(data, "json", standalone_html)
