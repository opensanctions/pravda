"""Addressable text from stored standalone HTML."""

import json

from pravda.storage import cas_name
from tests.helpers import FIXTURES


async def test_text_ranges_after_reloading_standalone_html(pravda, storage, browser):
    async def drive(page, url):
        await page.route(url, lambda route: route.fulfill(path=FIXTURES / "text.html"))
        await page.goto(url)

    snapshot = await pravda.capture("https://example.com/", drive=drive)
    html_path = await snapshot.derive_standalone_html(storage)
    text_path = await pravda.derive_text(html_path)
    data = await storage.read_artifact(text_path)
    assert text_path == f"example.com/{cas_name(data, 'json')}"
    segments = json.loads(data)
    assert [s["text"] for s in segments] == [
        "About. Our team.",
        "Meet Zoë 😀.",
        "She leads our team.",
        "North America",
        "Europe",
        "Name Title",
        "Ada Lovelace Dr. of Computing",
    ]

    # The narrower review viewport shows an extra block before the paragraph.
    html = (await storage.read_artifact(html_path)).decode()
    async with await browser.new_page(viewport={"width": 400, "height": 600}) as page:
        await page.set_content(html)
        raw = await page.evaluate(
            """segments => {
                document.body.normalize();
                const walk = document.createTreeWalker(
                    document.body, NodeFilter.SHOW_TEXT
                );
                const nodes = [];
                while (walk.nextNode()) nodes.push(walk.currentNode);
                function read({start: [i, a], end: [j, b]}) {
                    const range = document.createRange();
                    range.setStart(nodes[i], a);
                    range.setEnd(nodes[j], b);
                    return range.toString();
                }
                const passage = {start: segments[1].start, end: segments[2].end};
                return [...segments.map(read), read(passage)];
            }""",
            segments,
        )
    assert raw == [
        "About. Our team.",
        "Meet Zoë 😀.",
        "She\n    leads our team.",
        "NorthAmerica",
        "Europe",
        "NameTitle",
        "Ada LovelaceDr. of Computing",
        "Meet Zoë 😀. She\n    leads our team.",
    ]


async def test_historical_html_counts_all_normalized_nodes(pravda, storage):
    # Long text can be split into adjacent text nodes by the HTML parser.
    html = (
        '<html lang="not_a_locale"><body>'
        "<style>.secret { display: none }</style>"
        f'<p>{" " * 70000}One<span class="secret">hidden</span> word.</p>'
    )
    path = await storage.put_artifact(html.encode(), "html", "https://example.com/")
    text_path = await pravda.derive_text(path)
    assert json.loads(await storage.read_artifact(text_path)) == [
        {"text": "One word.", "start": [1, 70000], "end": [3, 6]}
    ]
