"""Durable web evidence capture for web pages.

Build a content-addressed :class:`Storage` once, then a long-lived
:class:`Pravda` over it::

    from pravda import Pravda, Storage

    storage = Storage.from_url(...)
    pravda = Pravda(browser_ws_url, storage)
    snapshot = await pravda.capture(url)

Capture returns a :class:`Snapshot` value with client-minted ``id`` and
``captured_at``; artifact fields are storage-relative paths, read back
with ``storage.read_artifact(path)``. Persisting
snapshots — including failed captures, returned with ``error`` set — is
the application's policy: Pravda owns the browser, and the storage
handle is the application's, shared by capture and later reads.

Capture budgets default to ``Timeouts()``. Pass ``user_agent=...`` to
:class:`Pravda` to identify your application on every capture, including
those using ``drive``. Omit it to keep the browser's default User-Agent.

Standalone HTML — a self-contained page rendering — is derived from a
snapshot's stored evidence and stored as a content-addressed artifact
(the ``unmhtml`` extra must be installed)::

    html_path = await snapshot.derive_standalone_html(storage)

Derive an ordered tuple of :class:`Segment` values with text and DOM
ranges, including hidden content. This works entirely in memory. Persist
it alongside the exact standalone HTML to keep positions meaningful::

    from pravda import segment_html

    html = await storage.read_artifact(html_path)
    segments = segment_html(html)

Segments split at hyperlink boundaries. ``segment.href`` is the link's
``href`` in the standalone HTML or ``None`` for unlinked text. Segment text
includes separators, but DOM ranges exclude them. Reconstruct any contiguous
passage with ``"".join(s.text for s in selected).strip()``.
"""

from pravda.config import Timeouts
from pravda.pravda import InfrastructureError, Pravda
from pravda.snapshots import Snapshot
from pravda.storage import Storage
from pravda.text import Segment, segment_html

__all__ = [
    "InfrastructureError",
    "Pravda",
    "Segment",
    "Snapshot",
    "Storage",
    "Timeouts",
    "segment_html",
]
