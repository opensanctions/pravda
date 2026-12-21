"""Addressable text from standalone HTML."""

from dataclasses import asdict

from pravda import segment_html
from tests.helpers import FIXTURES


def test_segments_split_sentences_within_blocks_including_hidden_text():
    segments = segment_html((FIXTURES / "text.html").read_bytes())

    assert [s.text for s in segments] == [
        "About. ",
        "Our team.\n",
        "Small screen only\n",
        "Meet Zoë 😀. ",
        "She leads our team.\n",
        "Name\n",
        "Title\n",
        "Ada Lovelace\n",
        "Dr. of Computing\n",
        "Closed menu\n",
        "Ada Lovelace\n",
        "😀 She won. ",
        "She led the city. ",
        "Later she retired.\n",
        "She won.[",
        "1] She led.\n",
        "東京。",
        "大阪。",
    ]
    assert "".join(s.text for s in segments[12:-1]).strip() == (
        "She led the city. Later she retired.\nShe won.[1] She led.\n東京。"
    )


async def test_segments_resolve_to_the_original_occurrences(browser):
    html = (FIXTURES / "text.html").read_bytes()
    segments = segment_html(html)
    url = "https://example.com/"
    async with await browser.new_page() as page:
        await page.route(
            url, lambda route: route.fulfill(body=html, content_type="text/html")
        )
        await page.goto(url)
        ranges = await page.evaluate(
            """segments => {
                document.body.normalize();
                const walker = document.createTreeWalker(
                    document.body, NodeFilter.SHOW_TEXT
                );
                const excluded = 'script, style, noscript, template';
                const nodes = [];
                while (walker.nextNode()) {
                    const node = walker.currentNode;
                    if (!node.parentElement.closest(excluded)) nodes.push(node);
                }
                return segments.map(({start: [i, a], end: [j, b]}) => {
                    const range = document.createRange();
                    range.setStart(nodes[i], a);
                    range.setEnd(nodes[j], b);
                    return [range.toString(), nodes[i].parentElement.localName,
                            nodes[j].parentElement.localName];
                });
            }""",
            [asdict(s) for s in segments],
        )

    # The ranges exclude surrounding whitespace but preserve source indentation.
    for (raw, _, _), segment in zip(ranges, segments, strict=True):
        assert raw == raw.strip()
        assert " ".join(raw.split()) == segment.text.rstrip()
    assert [first for raw, first, _ in ranges if raw == "Ada Lovelace"] == [
        "span",
        "tspan",
    ]
    assert ["She led\n    the city.", "a", "a"] in ranges
    assert ranges[-2:] == [["東京。", "span", "span"], ["大阪。", "p", "p"]]
