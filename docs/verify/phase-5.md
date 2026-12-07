# Verify Phase 5: the web UI in Chrome and Firefox

Manual checklist for acceptance criterion AC17 of
[`.ai/runs/20261206-phase-5-web-ui/01-plan.md`](../../.ai/runs/20261206-phase-5-web-ui/01-plan.md):
the UI works in current Chrome and Firefox. Run every step once in each browser and tick the
box. The automated tests (`make ai-test`) cover the logic with a stubbed PDF renderer, so this
list is what proves the real PDF rendering, the overlay position and the live stream.

Status: **not run yet.** Every box below is unchecked on purpose.

## What you need

- The stack running (`docker compose up -d --build`) and the UI open at `http://localhost:<WEB_PORT>`
  (default 8080), or `make dev-api` plus `make dev-web` and `http://localhost:5173`.
- Working model deployments in `backend/.env` (embeddings for ingestion, chat for answers).
- Two datasheet PDFs: one with a text layer, and one that is **landscape or rotated** if you have it.
  Do not commit them.
- Developer tools open on the Network tab (to check the headers in step 3 and step 6).

Browsers tested (fill in the versions):

| Browser | Version | Date | Tester |
|---------|---------|------|--------|
| Chrome | | | |
| Firefox | | | |

## Checklist

Tick one box per browser: **C** = Chrome, **F** = Firefox.

| # | Step | Expected | C | F |
|---|------|----------|---|---|
| 1 | Open the app | Header shows the title and "API ok (v...)"; three panels: Documents, Ask your datasheets, PDF viewer; the library says "No documents yet" (or lists your documents) | [ ] | [ ] |
| 2 | Drag a PDF onto the drop area | The document appears at once as `queued` | [ ] | [ ] |
| 3 | Look at the request in Network | `POST /api/documents` is multipart and carries `X-App-Tid` and `traceparent` (same trace id) | [ ] | [ ] |
| 4 | Watch the row without reloading | The timeline moves queued, parsing (x/y pages), chunking, embedding, storing, ready; the badge ends `ready`; polling stops (no more `GET /api/documents` in Network) | [ ] | [ ] |
| 5 | Drop the same PDF again | A notice says it was already uploaded; no second row | [ ] | [ ] |
| 6 | Choose a `.txt` file with "Choose files" | The error shows the server message and "(ref ...)" with the same id as the request's `X-App-Tid` | [ ] | [ ] |
| 7 | Break a document on purpose (for example stop the embedding provider before uploading a new PDF, or set a wrong embedding deployment) and upload it | The row ends `failed`, shows the error text and "failed while ..." with the right stage; earlier stages are done, the failed stage is red | [ ] | [ ] |
| 8 | Fix the cause and click **Retry** | The button is disabled while the request runs, the row shows `queued`, the timeline restarts and the document reaches `ready` | [ ] | [ ] |
| 9 | Tick a ready document's checkbox | The question box enables; with nothing ticked it says "Select at least one ready document" | [ ] | [ ] |
| 10 | Ask a question the datasheet answers | Steps appear in order, text streams in, then the final answer replaces it with a "From your datasheets" label; the input is locked while it streams | [ ] | [ ] |
| 11 | Look at the request in Network | `POST /api/chat` is an event stream (not buffered: tokens arrive while it runs) and carries `X-App-Tid` and `traceparent` | [ ] | [ ] |
| 12 | Click a `[n]` marker or a source chip | The viewer opens that document on the cited page and draws a yellow box over the cited text; the box scrolls into view | [ ] | [ ] |
| 13 | Zoom out to 50%, then in to 200% | The box stays over the same text at both zoom levels (check at 100% and at one more level) | [ ] | [ ] |
| 14 | Open the rotated or landscape PDF and cite it (if you have one) | Note whether the box is in the right place. Known risk: boxes may be misplaced when Docling's page frame differs from the rendered rotation. Record the result; it is not fixed in this phase | [ ] | [ ] |
| 15 | Ask a question about a figure value, if a figure-based citation exists (Phase 2b) | The chip says "approximate" (skip until figures are enriched) | [ ] | [ ] |
| 16 | Ask an off-topic question ("best pizza topping?") | A red "Out of scope" answer with the scope message and no source chips | [ ] | [ ] |
| 17 | Click the PDF viewer's `›` and `‹` | Moves one page at a time; the highlight disappears on page change | [ ] | [ ] |
| 18 | Click **Delete** on the open document and confirm | The row disappears, the viewer closes, and the document is removed from the selection (the question box disables if it was the only one) | [ ] | [ ] |
| 19 | Reload the page | The library list comes back from the server | [ ] | [ ] |

## Record anything unexpected

| Browser | Step | What happened | ref (from the UI) |
|---------|------|---------------|-------------------|
| | | | |
