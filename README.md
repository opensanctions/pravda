# Pravda

Give Pravda a URL and get a durable snapshot back. For most pages, you
don't need to write any browser automation code.

Pravda handles navigation, JavaScript rendering, downloads and evidence
storage. If a site needs a specific interaction, like clicking “Show all”,
you can supply a Playwright callback. Pravda still records the session,
stores the artifacts and cleans up.

Your application chooses what to capture, decides whether the evidence is
sufficient and saves the `Snapshot` values it needs.

- **Browser**: a remote Playwright Chromium WebSocket endpoint.
- **Storage**: any fsspec URL (`./data`, `s3://bucket`, `gs://bucket`, …).

## Installation

Python 3.12+:

```bash
pip install opensanctions-pravda
pip install opensanctions-pravda[unmhtml]  # with standalone HTML derivation
```

## Quick start

Build a `Storage` once, then a long-lived `Pravda` over it. Instances are
safe to reuse: concurrent captures each open their own connection, and the
storage handle reads artifacts back later.

```python
from pravda import Pravda, Storage

storage = Storage.from_url("./data")
pravda = Pravda("ws://localhost:3000", storage)

snapshot = await pravda.capture("https://example.com")
print(snapshot.id, snapshot.http_status, snapshot.rendered_html)
```

Each `Snapshot` has an `id` and `captured_at`. A page can time out and
still yield useful evidence, so check the artifact you need directly:

```python
if snapshot.rendered_html is not None:
    html = await storage.read_artifact(snapshot.rendered_html)
```

If the page reloads or redirects while its DOM settles, Pravda follows the
new document within the same DOM capture budget. `snapshot.final_url` and
`snapshot.http_status` describe the captured page, not the initial response.
Navigation and HTML capture failures are recorded in `snapshot.error`.
The HTTP archive can still be available when rendered HTML is missing.
Browser setup and storage failures raise exceptions.

## Configuration

`Pravda(browser_ws_url, storage, *, timeouts)`:

- `timeouts` — wall-clock budgets bounding one capture attempt. By default,
  Pravda allows 30 seconds for initial navigation, 60 seconds for page load
  and 60 seconds each to detect and save a download. The overall 240-second
  limit includes recording close. See `Timeouts` for the other budgets.

## Usage

### Interact with a site before capture

Use `drive` when a site needs an action before the content you want is
available. The callback receives a fresh Playwright page and takes over
navigation. Return when the page is ready to capture.

```python
async def drive(page, url):
    await page.goto(url)
    await page.get_by_role("button", name="Show all").click()


snapshot = await pravda.capture(roster_url, drive=drive)
```

Playwright errors from `drive` are returned as failed snapshots; other
exceptions propagate. For direct downloads such as PDFs, prefer the default
`capture(url)`, which stores the downloaded body in the HTTP archive (HAR).

### Derive standalone HTML

```python
path = await snapshot.derive_standalone_html(storage)
```

Derives a self-contained rendering — stylesheets inlined, images embedded
as data URIs, active content sanitized — from the snapshot's stored
evidence, stores it like any other artifact, and returns its path. Needs
no browser, so it works in any process. Requires the `unmhtml` extra.

## Storage

Pravda stores rendered HTML and attached HAR request and response bodies
as content-addressed files under the captured page's hostname
(`example.com/<sha1>.html`). Their storage-relative paths are in
`snapshot.rendered_html` and the HAR entries' `request.postData._file`
and `response.content._file`.

Keep snapshots and artifacts private. Requests can contain cookies,
credentials and submitted form data.

## Development

Requires [uv](https://docs.astral.sh/uv/) and a remote Playwright browser
endpoint. Environment variables live in `.env`, which `uv` does not read
automatically:

```bash
uv sync
cp .env.example .env
uv run --env-file .env pytest
uv run ruff check .
uv run ruff format --check .
```

## License

MIT — see [LICENSE](LICENSE).
