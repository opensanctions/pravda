"""Content-addressed artifact storage over fsspec."""

import hashlib
import ipaddress
import logging
import os
import re
from dataclasses import dataclass
from typing import Self
from urllib.parse import urlparse

import fsspec
from fsspec.asyn import AsyncFileSystem
from fsspec.implementations.asyn_wrapper import AsyncFileSystemWrapper

logger = logging.getLogger(__name__)


def normalize_hostname(url: str) -> str:
    """Return a lowercase, IDNA hostname without a leading ``www`` label."""
    host = urlparse(url).hostname
    if not host:
        raise ValueError(f"URL has no hostname: {url}")
    try:
        ipaddress.ip_address(host)
        return host.lower()
    except ValueError:
        pass
    host = host.lower()
    host = re.sub(r"^www\d*\.", "", host)
    return host.encode("idna").decode("ascii")


def content_hash(data: bytes) -> str:
    """Return the SHA-1 hex digest of *data*."""
    return hashlib.sha1(data).hexdigest()


def cas_name(data: bytes, ext: str = "") -> str:
    """Return ``<sha1>.<ext>``, normalizing *ext*."""
    ext = ext.lstrip(".").lower()
    return f"{content_hash(data)}.{ext}" if ext else content_hash(data)


@dataclass(frozen=True)
class Storage:
    """An async content-addressed artifact store."""

    fs: AsyncFileSystem
    base_path: str

    @classmethod
    def from_url(cls, storage_base_path: str) -> Self:
        """Build storage from an fsspec URL, wrapping synchronous backends."""
        fs, base_path = fsspec.core.url_to_fs(storage_base_path)
        if not fs.async_impl:
            fs = AsyncFileSystemWrapper(fs)
        return cls(fs=fs, base_path=base_path)

    async def put_artifact(self, data: bytes, ext: str, url: str) -> str:
        """Store *data* content-addressed under *url*'s hostname prefix.

        Return its storage-relative path, e.g. ``example.com/<sha1>.html``.
        """
        return await self._put_artifact(data, ext, normalize_hostname(url))

    async def put_derived_artifact(self, data: bytes, ext: str, source: str) -> str:
        """Store *data* alongside the artifact at storage-relative path *source*."""
        return await self._put_artifact(data, ext, os.path.dirname(source))

    async def _put_artifact(self, data: bytes, ext: str, directory: str) -> str:
        path = os.path.join(directory, cas_name(data, ext))
        await self.fs._makedirs(os.path.join(self.base_path, directory), exist_ok=True)
        await self.fs._pipe_file(os.path.join(self.base_path, path), data)

        logger.debug("Stored artifact %s (%d bytes)", path, len(data))
        return path

    async def read_artifact(self, path: str) -> bytes:
        """Return the bytes of the artifact at storage-relative *path*."""
        return await self.fs._cat_file(os.path.join(self.base_path, path))

    async def _read_artifacts(self, paths: list[str]) -> dict[str, bytes]:
        """Batch whole-file reads without interpreting artifact paths as globs."""
        unique = list(dict.fromkeys(paths))
        files = [os.path.join(self.base_path, path) for path in unique]
        data = await self.fs._cat_ranges(files, None, None, on_error="raise")
        return dict(zip(unique, data, strict=True))
