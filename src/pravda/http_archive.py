"""Store the bodies from a Playwright HAR archive."""

import json
import logging
import zipfile
from pathlib import Path

from pravda.capture import DownloadedBody
from pravda.storage import Storage

logger = logging.getLogger(__name__)


async def capture_http_archive(
    zip_path: Path, url: str, storage: Storage
) -> dict | None:
    """Store each attached HAR body once, rewriting all its ``_file`` references.

    Return the manifest, or None if the archive lacks a referenced file or manifest.
    """
    with zipfile.ZipFile(zip_path) as archive:
        if "har.har" not in archive.namelist():
            logger.warning("No har.har manifest in %s", zip_path)
            return None
        manifest = json.loads(archive.read("har.har"))

        stored = {}
        for entry in manifest["log"]["entries"]:
            for body in (
                entry["request"].get("postData", {}),
                entry["response"]["content"],
            ):
                if "_file" not in body:
                    continue
                file_name = body["_file"]
                if file_name not in stored:
                    try:
                        data = archive.read(file_name)
                    except KeyError:
                        logger.warning(
                            "Missing HAR attachment %r in %s", file_name, zip_path
                        )
                        return None
                    stored[file_name] = await storage.put_artifact(
                        data, Path(file_name).suffix, url
                    )
                body["_file"] = stored[file_name]

    return manifest


async def store_download(
    manifest: dict, download: DownloadedBody, storage: Storage
) -> int | None:
    """Link the downloaded body and return the status of that same response."""
    # The browser can retain the fragment on Download.url, but not on the wire.
    request_url = download.url.partition("#")[0]
    for entry in manifest["log"]["entries"]:
        if entry["request"]["url"] != request_url:
            continue
        content = entry["response"]["content"]
        if content.get("_file"):
            continue
        ext = Path(download.suggested_filename).suffix
        content["_file"] = await storage.put_artifact(download.data, ext, download.url)
        content["size"] = len(download.data)
        return entry["response"]["status"]
    return None
