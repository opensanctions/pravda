"""Addressable text from standalone HTML."""

import re
from bisect import bisect_left, bisect_right
from dataclasses import dataclass, replace
from itertools import pairwise

from justhtml import Decide, Drop, Element, JustHTML, NodeType, Text
from justhtml.transforms import DecideAction
from uniseg.sentencebreak import sentence_boundaries


@dataclass(frozen=True)
class Segment:
    """A sentence or fragment with a half-open DOM range.

    ``text`` collapses whitespace runs to single spaces and retains the
    following separator, if any: a space within a block or a newline between
    blocks. ``start`` and ``end`` are (text node index, UTF-16 offset) pairs
    that exclude surrounding whitespace and separators. ``href`` is the enclosing
    anchor's destination in the standalone HTML, or None for unlinked text.
    """

    text: str
    start: tuple[int, int]
    end: tuple[int, int]
    href: str | None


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

    Split at Unicode sentence and hyperlink boundaries within JustHTML blocks.
    To resolve positions, normalize the same HTML's DOM body and enumerate its
    text nodes from zero, including hidden and whitespace-only nodes but
    skipping descendants of script, style, noscript and template elements.
    """
    node_starts = [0]
    anchors: list[Element | None] = []

    def index_text(node: NodeType) -> DecideAction:
        if not isinstance(node, Text) or not node.text:
            return Decide.KEEP

        anchor = None
        parent = node.parent
        while isinstance(parent, Element):
            if parent.name == "body":
                node_starts.append(node_starts[-1] + _utf16_length(node.text))
                anchors.append(anchor)
                break
            if anchor is None and parent.name == "a" and "href" in parent.attrs:
                anchor = parent
            parent = parent.parent
        return Decide.KEEP

    document = JustHTML(
        html.decode(),
        sanitize=False,
        transforms=[Drop("script, style, noscript, template"), Decide("*", index_text)],
    )
    body = document.query_one("body")
    if body is None:
        return ()

    # NUL cannot occur in parsed HTML text.
    blocks = body.to_text(separator="\0", strip=False, separator_blocks_only=True)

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

        boundaries = set(sentence_boundaries(text))
        first = bisect_right(node_starts, offsets[0])
        stop = bisect_left(node_starts, offsets[len(text)])
        for k in range(first, stop):
            if anchors[k] is not anchors[k - 1]:
                # A cut in or before a whitespace run belongs after the space.
                cut = bisect_left(offsets, node_starts[k])
                if text[cut] == " ":
                    cut += 1
                boundaries.add(cut)

        for start, end in pairwise(sorted(boundaries)):
            if text[start] == " ":
                start += 1
            fragment = text[start:end]
            if text[end - 1] == " ":
                end -= 1
            if start >= end:
                continue

            # At a shared boundary, start in the next node but end in the last.
            i = bisect_right(node_starts, offsets[start]) - 1
            j = bisect_left(node_starts, offsets[end]) - 1
            anchor = anchors[i]
            segments.append(
                Segment(
                    text=fragment,
                    start=(i, offsets[start] - node_starts[i]),
                    end=(j, offsets[end] - node_starts[j]),
                    href=anchor.attrs["href"] if anchor is not None else None,
                )
            )
    return tuple(segments)
