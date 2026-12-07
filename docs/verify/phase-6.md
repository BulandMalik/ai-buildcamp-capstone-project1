# Verify Phase 6: diagram mode in Chrome and Firefox

Manual checklist for acceptance criteria AC6 and AC7 of
[`.ai/runs/20261206-phase-6-diagram-mode/01-plan.md`](../../.ai/runs/20261206-phase-6-diagram-mode/01-plan.md):
selecting a region of a page, getting a vision-model answer next to the exact crop, and asking
about the region in chat, in current Chrome and Firefox. Run every step once in each browser and
tick the box. The automated tests (`make ai-test`) cover the logic with a stubbed PDF renderer,
generated PDFs and a fake model server, so this list is what proves the real pointer
interaction, the real PDF crop and a real vision model.

Status: **not run yet.** Every box below is unchecked on purpose.

## What you need

- The stack running (`docker compose up -d --build`) and the UI open at `http://localhost:<WEB_PORT>`
  (default 8080), or `make dev-api` plus `make dev-web` and `http://localhost:5173`.
- Working model deployments in `backend/.env`: embeddings for ingestion, chat for answers, and a
  **vision-capable** deployment for `PROCUREMENT_VISION_MODEL` (the chat deployment works if it
  accepts images). Optionally `PROCUREMENT_REGION_RENDER_DPI` (default 220).
- A ready datasheet with a pinout or block diagram on a page, and ideally one with a graph
  (for example a curve with labelled axes) and one **landscape or rotated** page. Do not commit them.
- Developer tools open on the Network tab (for steps 11 and 13).

Browsers tested (fill in the versions):

| Browser | Version | Date | Tester |
|---------|---------|------|--------|
| Chrome | | | |
| Firefox | | | |

## Checklist

Tick one box per browser: **C** = Chrome, **F** = Firefox.

| # | Step | Expected | C | F |
|---|------|----------|---|---|
| 1 | Open a ready document in the viewer and go to a page with a figure | The page shows; the viewer bar has a **Diagram mode** button (not pressed) | [ ] | [ ] |
| 2 | Click **Diagram mode** in the viewer | The button is pressed, a hint says to drag a box or click an outlined area, the page cursor is a crosshair, and the same toggle in the Ask panel is pressed too | [ ] | [ ] |
| 3 | Look at the page | Detected figures and tables have a blue dashed outline (the page request is `GET /api/documents/<id>/elements?page=N&kind=figure,table`); a page without any has no outlines but dragging still works | [ ] | [ ] |
| 4 | Drag a rectangle over the pinout, in each of the four directions | A dotted rectangle follows the pointer; on release a solid blue outline stays and the "Selected region" card appears | [ ] | [ ] |
| 5 | Click once on the page without dragging, then drag a tiny box | Nothing is selected (a click or a sliver is not a region) | [ ] | [ ] |
| 6 | Click a dashed figure outline | The whole figure is selected and the card says "Figure on page N" | [ ] | [ ] |
| 7 | Zoom out to 50% and in to 200% with a region selected | The outline stays over the same part of the page | [ ] | [ ] |
| 8 | In the card type "which pin is CLK?" (or a question about your figure) and click **Ask region** | The button shows "Asking…"; then the card shows a crop image, the label "Vision model reading — verify against the figure" and the answer; the crop is exactly the part you selected and sharp | [ ] | [ ] |
| 9 | Compare the answer with the page | Pin names and numbers match the figure's text exactly; values read from a curve are worded as approximate | [ ] | [ ] |
| 10 | Open the rotated or landscape page, select a region and ask | The crop shows the region as displayed (not mirrored or shifted). Record any misplacement; it is a known risk for rotated pages | [ ] | [ ] |
| 11 | Look at the request in Network | `POST /api/documents/<id>/regions/ask` is JSON with `page`, `bbox` and `question`, and carries `X-App-Tid` and `traceparent` (same trace id); the response has `crop_png_base64`, `region_text` and `source: "vision_model"` | [ ] | [ ] |
| 12 | Stop the vision provider (or set a wrong `PROCUREMENT_VISION_MODEL`), restart the API, and ask again | The card shows "The vision model could not answer right now..." with "(ref ...)"; the response is 503 and shows no key and no image data | [ ] | [ ] |
| 13 | Fix the provider, tick the document in the library, with the region still selected look at the Ask panel | A pill reads "Region: <title>, page N (figure)" with a clear button | [ ] | [ ] |
| 14 | Ask in chat "which pin is CLK?" | `POST /api/chat` carries `region` (`document_id`, `page`, `bbox`); the steps include reading the datasheets; the turn has a "Diagram region · p.N" badge; the answer has a chip marked "approximate" | [ ] | [ ] |
| 15 | Click the `[n]` marker of that answer | The viewer shows the page with the yellow box exactly over the selected region, labelled "Approximate: read from a figure" | [ ] | [ ] |
| 16 | Click the pill's **×** | The pill and the outline in the viewer disappear; the next question has no `region` in `POST /api/chat` | [ ] | [ ] |
| 17 | Select a region, then untick its document in the library | The pill is replaced by a hint to tick the document; asking sends no `region` | [ ] | [ ] |
| 18 | Select a region, then go to the next page | The selection and the card disappear (and the pill) | [ ] | [ ] |
| 19 | Select a region, then click **Diagram mode** off | The selection layer, card and pill disappear; a normal question has no `region` | [ ] | [ ] |
| 20 | Select a region and delete the open document | The viewer closes and the pill disappears | [ ] | [ ] |
| 21 | Toggle **Diagram mode** from the Ask panel instead | The viewer's toggle follows it | [ ] | [ ] |

## Record anything unexpected

| Browser | Step | What happened | ref (from the UI) |
|---------|------|---------------|-------------------|
| | | | |
