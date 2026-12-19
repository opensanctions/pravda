"""Addressable text from HTML."""

from justhtml import JustHTML
from justhtml.transforms import Drop


def derive_text(html: bytes) -> list[str]:
    """Return text blocks from UTF-8 HTML in document order.

    Headings, paragraphs and individual table cells form separate blocks.
    Hidden text is included and whitespace within each block is collapsed.
    """
    document = JustHTML(
        html.decode(),
        sanitize=False,
        scripting_enabled=False,
        transforms=[Drop("head, script, style, noscript, template")],
    )
    # NUL cannot occur in parsed HTML text. Source newlines, unlike block
    # boundaries, are ordinary whitespace within a passage.
    text = document.to_text(separator="\0", separator_blocks_only=True, strip=False)
    return [" ".join(block.split()) for block in text.split("\0") if block.strip()]
