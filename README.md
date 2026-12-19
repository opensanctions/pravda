# Pravda

Pravda is a Python library for capturing web pages as evidence.

Web pages change and disappear. Pravda preserves a page as it appeared
at the time of capture. It loads the page in Chromium, saves the rendered
HTML and records the HTTP traffic. From a single snapshot, you can derive:

- **Standalone HTML** — a self-contained copy of the page you can open
  without revisiting the website.
- **Addressable text** — an ordered list of text blocks you can cite by index.

## Installation

Requires Python 3.12 or later and a Chromium WebSocket endpoint compatible
with [Playwright](https://playwright.dev/python/docs/api/class-browsertype#browser-type-connect).

```bash
pip install 'opensanctions-pravda[unmhtml]'
```

If you only need to capture pages, omit the `unmhtml` extra.

Use your own Playwright endpoint or run Pravda's browser (Linux x86-64):

```bash
docker run --rm --shm-size=2g -p 127.0.0.1:9222:9222 ghcr.io/opensanctions/pravda-browser:latest
```

The image runs headed Chrome with Patchright, downloads PDFs and disables
native lazy loading. Keep the port private. For a pinned version, use the
Pravda release number without the `v` prefix.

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

`derive_text` takes UTF-8 HTML bytes and returns a list of strings in
document order. It uses [JustHTML](https://github.com/EmilStenstrom/justhtml)
without a browser or storage access. Paragraphs, headings and individual table
cells are separate blocks. Hidden content is included and whitespace is collapsed.

```python
from pravda import derive_text

html = await storage.read_artifact(html_path)
blocks = derive_text(html)
```

For example, you can show a language model numbered blocks and ask for the
zero-based indices of the first and last blocks that support a claim. Use
those indices to recover the passage from the same list:

```python
passage = " ".join(blocks[first : last + 1])
```

For a durable citation, save the passage with `html_path`. If you want to
cite by index instead, save the block list too: changes to text extraction
can shift indices. Block indices are not positions in the HTML.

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

To build the browser locally, run `docker build -t pravda-browser browser`.

```bash
uv sync
cp .env.example .env  # Set PRAVDA_TEST_BROWSER_WS_URL in .env
uv run --env-file .env pytest
uv run ruff check .
uv run ruff format --check .
```

## License

[MIT](LICENSE)
