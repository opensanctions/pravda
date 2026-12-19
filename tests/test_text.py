"""Addressable text from HTML."""

from pravda import derive_text
from tests.helpers import FIXTURES


def test_derive_text_preserves_document_blocks_including_hidden_text():
    html = (FIXTURES / "text.html").read_bytes()

    assert derive_text(html) == [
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
