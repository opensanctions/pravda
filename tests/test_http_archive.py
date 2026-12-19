"""HAR attachment paths resolve to stored request and response bytes."""

import json
import zipfile
from functools import partial

import pytest
from playwright.async_api import Download
from playwright.async_api import Error as PlaywrightError

from pravda import Pravda
from pravda.http_archive import capture_http_archive
from pravda.storage import Storage, cas_name
from tests.helpers import FIXTURES, fulfill_html, fulfill_pdf, read_har_entries

PDF_URL = "https://example.com/doc.pdf"


@pytest.mark.asyncio
async def test_capture_stores_repeated_post_bodies_once(
    pravda: Pravda, storage: Storage, monkeypatch
):
    # Make the store reject any second write to the same artifact.
    monkeypatch.setattr(
        storage.fs, "_pipe_file", partial(storage.fs._pipe_file, mode="create")
    )
    post_url = "https://example.com/submit"
    request_body = b"\x00\x7f\x80\xff"
    response_body = b"\xff\x80\x7f\x00"

    async def drive(page, url):
        await page.route(url, fulfill_html)
        await page.route(
            post_url,
            lambda route: route.fulfill(
                body=response_body, content_type="application/octet-stream"
            ),
        )
        await page.goto(url)
        await page.evaluate(
            """async ([url, body]) => {
                for (let i = 0; i < 2; i++) {
                    const response = await fetch(url, {
                        method: 'POST',
                        headers: {'Content-Type': 'application/octet-stream'},
                        body: new Uint8Array(body),
                    });
                    await response.arrayBuffer();
                }
            }""",
            [post_url, list(request_body)],
        )

    snapshot = await pravda.capture("https://example.com/", drive=drive)

    assert snapshot.error is None
    har = await storage.read_artifact(snapshot.http_archive)
    assert snapshot.http_archive == f"example.com/{cas_name(har, 'har')}"
    posts = [
        entry
        for entry in json.loads(har)["log"]["entries"]
        if entry["request"]["url"] == post_url and entry["request"]["method"] == "POST"
    ]
    assert len(posts) == 2
    for entry in posts:
        request_path = entry["request"]["postData"]["_file"]
        response_path = entry["response"]["content"]["_file"]
        assert await storage.read_artifact(request_path) == request_body
        assert await storage.read_artifact(response_path) == response_body


async def _drive_pdf_download(page, url):
    await page.route(url, fulfill_pdf)
    with pytest.raises(PlaywrightError, match="Download is starting"):
        await page.goto(url, wait_until="commit")


@pytest.mark.asyncio
async def test_download_body_folded_into_har(pravda: Pravda, storage: Storage):
    """A downloaded body is stored and linked from the HAR response."""
    pdf_bytes = (FIXTURES / "sample.pdf").read_bytes()
    snapshot = await pravda.capture(PDF_URL, drive=_drive_pdf_download)

    assert snapshot.url == PDF_URL
    assert snapshot.final_url == PDF_URL
    assert snapshot.http_status == 200
    assert snapshot.rendered_html is None
    assert snapshot.error is None
    entries = await read_har_entries(storage, snapshot)
    entry = next(entry for entry in entries if entry["request"]["url"] == PDF_URL)
    content = entry["response"]["content"]
    assert content["mimeType"] == "application/pdf"
    assert content["size"] == len(pdf_bytes)
    assert content["_file"] == f"example.com/{cas_name(pdf_bytes, 'pdf')}"
    assert await storage.read_artifact(content["_file"]) == pdf_bytes


@pytest.mark.asyncio
async def test_first_download_keeps_its_response(pravda: Pravda, storage: Storage):
    first_url = PDF_URL + "#page=2"
    second_url = "https://example.com/second.pdf"
    seen = []

    async def drive(page, url):
        page.on("download", lambda download: seen.append(download.url))
        await page.route(PDF_URL, fulfill_pdf)
        await page.route(
            second_url,
            lambda route: route.fulfill(
                status=203, content_type="application/pdf", body=b"second"
            ),
        )
        for target in (url, second_url):
            async with page.expect_download():
                with pytest.raises(PlaywrightError, match="Download is starting"):
                    await page.goto(target, wait_until="commit")

    snapshot = await pravda.capture(first_url, drive=drive)

    assert seen == [first_url, second_url]
    assert snapshot.error is None
    assert snapshot.final_url == first_url
    assert snapshot.http_status == 200
    first, second = await read_har_entries(storage, snapshot)
    path = first["response"]["content"]["_file"]
    assert await storage.read_artifact(path) == (FIXTURES / "sample.pdf").read_bytes()
    assert "_file" not in second["response"]["content"]


@pytest.mark.asyncio
async def test_download_save_failure_propagates(pravda, monkeypatch):
    async def fail_save(self, path):
        raise OSError("disk full")

    monkeypatch.setattr(Download, "save_as", fail_save)
    with pytest.raises(OSError, match="disk full"):
        await pravda.capture(PDF_URL, drive=_drive_pdf_download)


@pytest.mark.asyncio
async def test_download_body_storage_failure_propagates(pravda, storage, monkeypatch):
    async def fail_pipe_file(path, value, **kwargs):
        raise OSError("storage backend down")

    monkeypatch.setattr(storage.fs, "_pipe_file", fail_pipe_file)

    with pytest.raises(OSError, match="storage backend down"):
        await pravda.capture(PDF_URL, drive=_drive_pdf_download)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "side, section", [("request", "postData"), ("response", "content")]
)
async def test_missing_har_attachment_invalidates_archive(
    storage, tmp_path, side, section
):
    entry = {"request": {"method": "POST", "url": PDF_URL}, "response": {"content": {}}}
    entry[side][section] = {"_file": "missing.bin"}
    zip_path = tmp_path / "record.zip"
    with zipfile.ZipFile(zip_path, "w") as archive:
        archive.writestr("har.har", json.dumps({"log": {"entries": [entry]}}))

    assert await capture_http_archive(zip_path, PDF_URL, storage) is None
