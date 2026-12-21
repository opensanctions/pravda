"""Addressable text from standalone HTML."""

import re
from bisect import bisect_left, bisect_right
from dataclasses import dataclass, replace
from itertools import accumulate, pairwise

from justhtml import JustHTML
from justhtml.transforms import Drop
from uniseg.sentencebreak import sentence_boundaries


@dataclass(frozen=True)
class Segment:
    """A sentence or fragment with a half-open DOM range.

    ``text`` collapses whitespace runs to single spaces and retains the
    following separator, if any: a space within a block or a newline between
    blocks. ``start`` and ``end`` are (text node index, UTF-16 offset) pairs
    that exclude surrounding whitespace and separators.
    """

    text: str
    start: tuple[int, int]
    end: tuple[int, int]


def _utf16_length(text: str) -> int:
    return len(text.encode("utf-16-le")) // 2


def _collapse_whitespace(block: str, offset: int) -> tuple[str, list[int]]:
    """Collapse whitespace runs and retain each boundary's original UTF-16 offset."""
    chars = []
    offsets = [offset]
    for match in re.finditer(r"\s+|\S", block):
        raw = match[0]
        chars.append(" " if raw.isspace() else raw)
        offsets.append(offsets[-1] + _utf16_length(raw))
    return "".join(chars), offsets


def segment_html(html: bytes) -> tuple[Segment, ...]:
    """Segment UTF-8 standalone HTML in memory, in document order.

    Unicode sentence boundaries apply within JustHTML blocks. To resolve
    positions, normalize the same HTML's DOM body and enumerate its text
    nodes from zero, including hidden and whitespace-only nodes but skipping
    descendants of script, style, noscript and template elements.
    """
    document = JustHTML(
        html.decode(),
        sanitize=False,
        transforms=[Drop("script, style, noscript, template")],
    )
    body = document.query_one("body")
    if body is None:
        return ()

    # Both views contain the same characters. Only the boundaries differ.
    # NUL cannot occur in parsed HTML text.
    nodes = body.to_text(separator="\0", strip=False).split("\0")
    blocks = body.to_text(separator="\0", strip=False, separator_blocks_only=True)
    node_starts = list(accumulate(map(_utf16_length, nodes), initial=0))

    segments = []
    offset = 0
    for block in blocks.split("\0"):
        text, offsets = _collapse_whitespace(block, offset)
        offset = offsets[-1]
        text = text.rstrip()
        if not text:
            continue
        if segments:
            previous = segments[-1]
            segments[-1] = replace(previous, text=previous.text + "\n")

        for start, end in pairwise(sentence_boundaries(text)):
            if text[start] == " ":
                start += 1
            sentence = text[start:end]
            if text[end - 1] == " ":
                end -= 1
            if start >= end:
                continue

            # At a shared boundary, start in the next node but end in the last.
            i = bisect_right(node_starts, offsets[start]) - 1
            j = bisect_left(node_starts, offsets[end]) - 1
            segments.append(
                Segment(
                    text=sentence,
                    start=(i, offsets[start] - node_starts[i]),
                    end=(j, offsets[end] - node_starts[j]),
                )
            )
    return tuple(segments)
