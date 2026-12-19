# Pravda

Pravda is a Python library for capturing web pages as evidence.

Web pages change and disappear. Pravda preserves a page as it appeared
at the time of capture. It loads the page in Chromium, saves the rendered
HTML and records the HTTP traffic. From a single snapshot, you can derive:

- **Standalone HTML** — a self-contained copy of the page you can open
  without revisiting the website.
- **Addressable text** — text you can process and then highlight in the
  saved page, even when the same words appear more than once.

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
refers to them. It contains the capture metadata, the path to the rendered
HTML and the HTTP archive (`snapshot.http_archive`). The archive references
stored request and response bodies, including downloads such as PDFs.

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

Pravda loads the standalone HTML in Chromium with networking disabled and
splits the text into segments such as sentences, headings and table rows.

```python
import json

text_path = await pravda.derive_text(html_path)
segments = json.loads(await storage.read_artifact(text_path))
```

Each segment contains its text and its location in the standalone HTML:

```json
{"text": "Meet Zoë 😀.", "start": [5, 0], "end": [7, 5]}
```

Positions are `[text node index, UTF-16 offset]` with an exclusive end.
Count all text nodes in the normalized document body in document order,
starting at zero.

To cite a passage, keep `html_path`, `text_path` and the indices of its
first and last segments. You can then highlight the passage from the first
segment's `start` to the last segment's `end` without searching for the text.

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
