"""Finalization failures are returned as failed snapshots."""

import pytest
from playwright.async_api import BrowserContext

import pravda.pravda as pravda_module
from pravda import Pravda
from pravda.capture import capture_page
from tests.helpers import FIXTURES, fulfill_html


async def _record_example(browser, tmp_path, timeouts):
    http_archive_path = tmp_path / "record.zip"
    context = await browser.new_context(
        record_har_path=str(http_archive_path),
        record_har_content="attach",
    )
    page = await context.new_page()
    await page.route("https://example.com", fulfill_html)
    result = await capture_page(page, "https://example.com", timeouts)
    return context, result, http_archive_path


@pytest.mark.asyncio
async def test_context_close_failure_returns_failed_snapshot(
    pravda: Pravda, monkeypatch
):
    """A context.close failure finalizes nothing: a failed snapshot returns."""

    async def failing_close(self):
        raise OSError("context teardown lost the connection")

    monkeypatch.setattr(BrowserContext, "close", failing_close)

    async def drive(page, url):
        await page.route(url, fulfill_html)
        await page.goto(url, wait_until="load")

    snapshot = await pravda.capture("https://example.com", drive=drive)

    assert "browser context close failed" in snapshot.error
    assert "context teardown lost the connection" in snapshot.error
    assert snapshot.http_status is None
    assert snapshot.rendered_html is None
    assert snapshot.http_archive is None


@pytest.mark.asyncio
async def test_missing_http_archive_fails_finalization(
    browser, storage, tmp_path, timeouts
):
    """A close that leaves no HAR fails finalization; capture records it."""
    context, captured, path = await _record_example(browser, tmp_path, timeouts)
    await context.close()
    path.unlink()

    with pytest.raises(
        pravda_module._FinalizationError,
        match="closed without producing an HTTP archive",
    ):
        await pravda_module._store_artifacts(captured, path, storage)


@pytest.mark.asyncio
async def test_capture_har_storage_failure_propagates(
    pravda: Pravda, storage, monkeypatch
):
    """A storage failure during HAR processing propagates."""

    async def drive(page, url):
        await page.route(url, fulfill_html)
        await page.goto(url, wait_until="load")

    original_pipe_file = storage.fs._pipe_file
    response_body = (FIXTURES / "example.html").read_bytes()

    async def fail_har_pipe_file(path, value, **kwargs):
        if value == response_body:
            raise OSError("storage backend down")
        await original_pipe_file(path, value, **kwargs)

    monkeypatch.setattr(storage.fs, "_pipe_file", fail_har_pipe_file)

    with pytest.raises(OSError, match="storage backend down"):
        await pravda.capture("https://example.com", drive=drive)
