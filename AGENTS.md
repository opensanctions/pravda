# Pravda

## Purpose

Pravda turns a URL into a durable snapshot. For ordinary pages, applications
should only need `await pravda.capture(url)`. Pravda is responsible for
navigation, page readiness, downloads, recording, artifact storage and cleanup.

Fix general capture problems in the default path so every caller benefits.
Reserve `drive` for site-specific actions, such as dismissing a cookie banner
or expanding a roster. Applications choose the URLs, decide whether the evidence
is sufficient and persist the snapshots they need.

## Principles

- Keep the public API small. Prefer reliable defaults over new configuration.
- Prefer upstream ownership. Implement only what’s specific to Pravda. Use
  Playwright and fsspec directly rather than duplicating their behavior.
  For example, Pravda decides which artifacts to read; fsspec handles batching
  and concurrency. Investigate upstream defects before adding workarounds.
- Preserve useful evidence when part of a capture fails.
- Prefer direct code over abstractions made for hypothetical reuse.
- This is an early-stage project: do not preserve compatibility or add fallback behavior without a current need.

## Architecture

- Use async APIs only; do not add sync wrappers.
- The Playwright package is a client. Pravda connects to an externally provisioned browser over WebSocket and never launches one; the endpoint owns its launch configuration.
- Store artifacts through fsspec using content-addressed filenames.
- Runtime configuration is explicit and instance-scoped: constructor parameters on `Pravda` and `Storage.from_url`, documented in the `pravda` package docstring. Storage is injected — the caller's handle is shared by capture and reads.
- Pravda has no database: `capture()` returns `Snapshot` values with client-minted `id` and `captured_at`, and the application owns any schema for persisting them.
- Add dependencies with `uv add`; do not edit `pyproject.toml` manually.

## Public behavior

`Pravda` is a long-lived object that exposes an async `capture()` method.
Standalone HTML — a self-contained page rendering — is derived from a
snapshot's stored evidence by the async method
`snapshot.derive_standalone_html(storage)`.

- With `drive(page, url)`, the callback owns initial navigation and interaction on the supplied Playwright page. Pravda still owns recording, capture, storage and cleanup.
- Bound each capture attempt with one wall-clock timeout, including
  closing the recording context.
  Storage carries no budget: dead infrastructure fails on its own
  errors, and a wedged-but-alive backend hangs until the caller cancels.
- Return page and recording failures as snapshots with `error` set. An error can coexist with useful artifacts. Propagate failures unrelated to the URL: browser setup, storage, non-Playwright callback exceptions and cancellation.
- Concurrent `capture()` calls are safe: each opens its own browser connection, recording context, and temporary directory.

## Downloads

When the browser endpoint sends viewer-handled responses such as PDFs as downloads (`AlwaysOpenPdfExternally`), capture code must recover the download bytes and associate them with the matching HAR entry as `content._file`; do not introduce a separate PDF artifact model.

## Testing

Trust upstream to test its documented behavior. Test what Pravda decides
at the dependency boundary, not whether a library keeps its promises.

- Run against the configured browser endpoint; do not use the public internet.
- Use Playwright `page.route()` and files in `tests/fixtures/` for web content.
- Use the configured client fixtures; assert returned values and stored artifacts.
- Use mocks to inject failure or delay in a dependency, never to fake working behavior.
- Test public behavior rather than implementation details.
- Keep the test suite small and meaningful.

## Validation

```bash
uv run --env-file .env pytest
uv run ruff check .
uv run ruff format --check .
```
