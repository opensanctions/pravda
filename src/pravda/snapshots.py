"""Public capture values."""

import asyncio
import json
import uuid
from dataclasses import dataclass
from datetime import datetime

from pravda.storage import Storage


@dataclass(frozen=True)
class Snapshot:
    """A capture outcome; artifact fields are storage-relative paths.

    ``id`` and ``captured_at`` are minted at capture. A snapshot can retain
    evidence even when ``error`` is set. Read artifacts back with
    ``storage.read_artifact(path)``, or derive a self-contained rendering
    with :meth:`derive_standalone_html`, which stores the result and
    returns its path.
    """

    id: uuid.UUID
    url: str
    final_url: str | None
    captured_at: datetime
    http_status: int | None
    error: str | None
    rendered_html: str | None
    http_archive: str | None

    async def derive_standalone_html(self, storage: Storage) -> str:
        """Derive, store, and return the path of a standalone HTML artifact.

        Reads the snapshot's stored rendered HTML and recorded HAR bodies,
        inlines stylesheets, embeds images as data URIs, and sanitizes
        active content. The result is stored content-addressed like other
        artifacts and its storage-relative path returned. Requires the
        ``unmhtml`` extra. Storage failures propagate, and a
        wedged-but-alive backend hangs until the caller cancels.
        """
        if (
            self.rendered_html is None
            or self.http_archive is None
            or self.final_url is None
        ):
            raise ValueError(
                f"snapshot {self.id} lacks rendered HTML, HTTP archive, or "
                "final URL evidence to derive standalone HTML from"
            )
        try:
            from unmhtml import Document, Resource, to_standalone_html
        except ImportError as error:
            raise ImportError(
                "derive_standalone_html requires the unmhtml extra: "
                "install pravda[unmhtml]"
            ) from error
        manifest = json.loads(await storage.read_artifact(self.http_archive))
        bodies = []
        paths = [self.rendered_html]
        for entry in manifest["log"]["entries"]:
            content = entry["response"]["content"]
            if content.get("_file"):
                paths.append(content["_file"])
                bodies.append((entry["request"]["url"], content))

        artifacts = await storage._read_artifacts(paths)
        resources = {}
        for url, content in bodies:
            # A HAR MIME type may carry parameters ("text/css; charset=utf-8")
            # that would corrupt the data URIs built from it.
            mime_type = content.get("mimeType", "").partition(";")[0].strip()
            resources[url] = Resource(artifacts[content["_file"]], mime_type or None)

        html = artifacts[self.rendered_html].decode()
        document = Document(html=html, resources=resources, base_url=self.final_url)
        standalone = await asyncio.to_thread(to_standalone_html, document)
        return await storage.put_artifact(standalone.encode(), "html", self.final_url)
