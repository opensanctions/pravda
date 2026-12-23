"""Addressable text from standalone HTML."""

from dataclasses import asdict

from pravda import segment_html
from tests.helpers import FIXTURES


def test_segments_split_sentences_within_blocks_including_hidden_text():
    segments = segment_html((FIXTURES / "text.html").read_bytes())

    assert [(s.text, s.href) for s in segments] == [
        ("About. ", None),
        ("Our team.\n", None),
        ("Small screen only\n", None),
        ("Meet Zoë 😀. ", None),
        ("She leads ", None),
        ("our team", "/team"),
        (".\n", None),
        ("See ", None),
        ("full ", "/cv"),
        ("CV ", "/cv"),
        ("now.\n", None),
        ("Name\n", None),
        ("Title\n", None),
        ("Ada Lovelace\n", None),
        ("Dr. of Computing\n", None),
        ("Closed menu\n", None),
        ("Ada Lovelace\n", None),
        ("😀 She won. ", "#win"),
        ("She ", "#win"),
        ("led ", None),
        ("the city. ", "#city"),
        ("Later ", "#city"),
        ("she retired.\n", None),
        ("She won.[", None),
        ("1] She led.\n", None),
        ("東京。", None),
        ("大阪。", None),
    ]
    assert "".join(s.text for s in segments[18:-1]).strip() == (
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
    assert ["our team", "a", "em"] in ranges
    assert ranges[-2:] == [["東京。", "span", "span"], ["大阪。", "p", "p"]]
