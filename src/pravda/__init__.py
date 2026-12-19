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

Capture budgets default to ``Timeouts()``.

Standalone HTML — a self-contained page rendering — is derived from a
snapshot's stored evidence and stored as a content-addressed artifact
(the ``unmhtml`` extra must be installed)::

    html_path = await snapshot.derive_standalone_html(storage)

Optionally use the configured Chromium endpoint to derive addressable
text from that exact stored HTML, without revisiting the site::

    text_path = await pravda.derive_text(html_path)

Keep both paths. Each segment in the JSON array has ``text``, ``start``
and ``end``. Positions are pairs of zero-based body text-node index and
UTF-16 offset (end exclusive). Normalize the review document's body first,
then count all text nodes in ``TreeWalker`` order, including skipped content.
"""

from pravda.config import Timeouts
from pravda.pravda import InfrastructureError, Pravda
from pravda.snapshots import Snapshot
from pravda.storage import Storage

__all__ = [
    "InfrastructureError",
    "Pravda",
    "Snapshot",
    "Storage",
    "Timeouts",
]
