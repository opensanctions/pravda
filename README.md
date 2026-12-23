# Pravda

Pravda is a Python library for capturing web pages as evidence.

Web pages change and disappear. Pravda preserves a page as it appeared
at the time of capture. It loads the page in Chromium, saves the rendered
HTML and records the HTTP traffic. From a single snapshot, you can derive:

- **Standalone HTML** — a self-contained copy of the page you can open
  without revisiting the website.
- **Addressable text** — ordered segments that point to exact ranges in the
  standalone HTML.

## Installation

Requires Python 3.12 or later and a Chromium WebSocket endpoint compatible
with [Playwright](https://playwright.dev/python/docs/api/class-browsertype#browser-type-connect).

```bash
pip install 'opensanctions-pravda[unmhtml]'
```

If you only need to capture pages, omit the `unmhtml` extra.

## Capture a page

```python
from pravda import Pravda, Storage

storage = Storage.from_url("./data")
pravda = Pravda("ws://localhost:9222", storage)

snapshot = await pravda.capture("https://example.com")
print(snapshot.captured_at, snapshot.final_url, snapshot.http_status)
```

You can reuse the same `Pravda` instance for concurrent captures.
By default, Pravda uses the browser's User-Agent. To identify your application
on every capture, including those using `drive`, set `user_agent` on the client:

```python
pravda = Pravda(
    "ws://localhost:9222",
    storage,
    user_agent="example-bot/1.0 (https://example.org/bot)",
)
```

A page can time out and still yield useful evidence. Pravda records capture
failures in `snapshot.error`, so check for the artifact you need:

```python
if snapshot.rendered_html is not None:
    html = await storage.read_artifact(snapshot.rendered_html)
```

Browser connection and storage failures raise exceptions.

## Storage

Pravda stores files through [fsspec](https://filesystem-spec.readthedocs.io/).
You can use a local directory or an object store such as `gs://bucket/data`.
Files are named by content under the page's hostname (`example.com/<sha1>.html`),
so repeated captures of an unchanged page share the same HTML file.

Pravda stores the files. **Your application saves the `Snapshot`** that
refers to them. It contains capture metadata and storage-relative paths to
both the rendered HTML and the HTTP archive (`.har`). The archive references
stored request and response bodies, including downloads such as PDFs.

```python
import json

if snapshot.http_archive is not None:
    archive = json.loads(await storage.read_artifact(snapshot.http_archive))
```

`Snapshot` is a Python dataclass. If you use [Pydantic](https://docs.pydantic.dev/latest/concepts/type_adapter/),
you can save it as JSON and load it again later:

```python
from pathlib import Path

from pydantic import TypeAdapter

from pravda import Snapshot

adapter = TypeAdapter(Snapshot)
path = Path(f"{snapshot.id}.json")
path.write_bytes(adapter.dump_json(snapshot))

snapshot = adapter.validate_json(path.read_bytes())
```

Keep snapshots and files private. Recorded requests can contain cookies,
credentials and submitted form data.

## Derive standalone HTML

For an HTML page, [unmhtml](https://pypi.org/project/unmhtml/) combines the
rendered HTML with captured resources such as stylesheets, images and fonts.
This works entirely from storage, without a browser.

```python
from pathlib import Path

html_path = await snapshot.derive_standalone_html(storage)
Path("page.html").write_bytes(await storage.read_artifact(html_path))
```

## Derive addressable text

`segment_html` takes the exact UTF-8 bytes of the standalone HTML and returns
an immutable tuple of `Segment` dataclasses in document order. It needs no
browser or storage access. Save the tuple alongside the HTML if you cite
segments by index: future versions may split the same text differently.

```python
from pravda import segment_html

html = await storage.read_artifact(html_path)
segments = segment_html(html)
```

[JustHTML](https://github.com/EmilStenstrom/justhtml) separates structural
blocks such as headings, paragraphs and individual table cells. Within each
block, [uniseg](https://pypi.org/project/uniseg/) applies Unicode sentence
boundaries. Segments also split at the start and end of each hyperlink
(`a[href]`), so one segment never mixes linked and unlinked text. A link can
span multiple sentences or blocks; each linked segment carries the same
`href`. Hidden text is included. A document without a body or eligible text
yields an empty tuple.

- `text` collapses whitespace runs to single spaces. A space between segments
  stays on the preceding segment, even across a link boundary. No space is
  added where there was none. Between nonempty blocks, the preceding segment
  ends with `\n` instead.
- `href` is the attribute value in the standalone HTML, or `None` for unlinked
  text. Fragment references such as `#notes` are preserved. Links without
  text, such as image-only links, produce no segments.
- `start` (inclusive) and `end` (exclusive) are `(node_index, offset)` pairs
  pointing to the original, uncollapsed text, excluding surrounding whitespace
  and the added newlines.
  Both numbers are zero-based. Offsets count UTF-16 code units within the node.

To reconstruct a passage from any contiguous selection, join first, then trim:

```python
selected = segments[start:stop]
passage = "".join(s.text for s in selected).strip()
```

### Resolve positions in a browser

Load the same UTF-8 HTML without modifying the body. Call `document.body.normalize()`
to merge adjacent text nodes, then use a `TreeWalker` with `NodeFilter.SHOW_TEXT`
rooted at `document.body`. Number its text nodes in order, **skipping** nodes
whose `parentElement.closest("script, style, noscript, template")` matches.
Count all other nodes, including whitespace-only and hidden ones. Do not remove
excluded elements before normalizing: that can merge unrelated nodes.

For a selection from the first through the last chosen segment, pass the
first `start` and last `end` to `Range.setStart(nodes[i], offset)` and
`Range.setEnd(nodes[j], offset)` respectively. The range identifies the original
occurrence without searching for the segment text.

## Interact with a page

If a site requires an action before the content you want is available, pass
an async `drive` callback. It takes over navigation on the supplied Playwright
page. Pravda records the session and captures the page when you return.

```python
async def drive(page, url):
    await page.goto(url)
    await page.get_by_role("button", name="Show all members").click()


snapshot = await pravda.capture("https://example.com/members", drive=drive)
```

## Development

```bash
uv sync
cp .env.example .env  # Set PRAVDA_TEST_BROWSER_WS_URL in .env
uv run --env-file .env pytest
uv run ruff check .
uv run ruff format --check .
```

## License

[MIT](LICENSE)
