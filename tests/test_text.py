"""Addressable text from stored standalone HTML."""

import json

from pravda.storage import cas_name
from tests.helpers import FIXTURES


async def test_derive_text_preserves_document_blocks_including_hidden_text(
    pravda, storage
):
    html = (FIXTURES / "text.html").read_bytes()
    html_path = await storage.put_artifact(html, "html", "https://example.com/")

    text_path = await pravda.derive_text(html_path)
    data = await storage.read_artifact(text_path)

    assert text_path == f"example.com/{cas_name(data, 'json')}"
    assert json.loads(data) == [
        "About. Our team.",
        "Small screen only",
        "Meet Zoë 😀. She leads our team.",
        "Name",
        "Title",
        "Ada Lovelace",
        "Dr. of Computing",
        "Closed menu",
        "Ada Lovelace",
    ]
