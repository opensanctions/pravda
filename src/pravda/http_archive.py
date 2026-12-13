"""Store the bodies from a Playwright HAR archive."""

import json
import logging
import zipfile
from pathlib import Path

from pravda.capture import DownloadedBody
from pravda.storage import Storage

logger = logging.getLogger(__name__)


async def capture_http_archive(
    zip_path: Path, url: str, storage: Storage, download: DownloadedBody | None = None
) -> dict | None:
    """Store attached HAR bodies and any *download*, rewriting ``_file`` paths.

    Return the manifest, or None if the archive lacks a referenced file or manifest.
    """
    with zipfile.ZipFile(zip_path) as archive:
        if "har.har" not in archive.namelist():
            logger.warning("No har.har manifest in %s", zip_path)
            return None
        manifest = json.loads(archive.read("har.har"))

        for entry in manifest["log"]["entries"]:
            for body in (
                entry["request"].get("postData", {}),
                entry["response"]["content"],
            ):
                if "_file" not in body:
                    continue
                file_name = body["_file"]
                try:
                    data = archive.read(file_name)
                except KeyError:
                    logger.warning(
                        "Missing HAR attachment %r in %s", file_name, zip_path
                    )
                    return None
                body["_file"] = await storage.put_artifact(
                    data, Path(file_name).suffix, url
                )

    # The injected path points directly to storage, not to an archive member.
    if download is not None:
        await _inject_download(manifest, download, url, storage)

    return manifest


async def _inject_download(
    manifest: dict, download: DownloadedBody, url: str, storage: Storage
) -> None:
    """Store *download* and link it from its bodyless manifest entry."""
    for entry in manifest["log"]["entries"]:
        if entry["request"]["url"] != download.url:
            continue
        content = entry["response"]["content"]
        if content.get("_file"):
            continue
        ext = Path(download.suggested_filename).suffix
        content["_file"] = await storage.put_artifact(download.data, ext, url)
        content["size"] = len(download.data)
        return
