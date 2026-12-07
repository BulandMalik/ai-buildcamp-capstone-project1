# Implementation notes: 20261206-phase-6-diagram-mode

Branch `feat/phase-6-diagram-mode`. Nothing is committed or pushed. Plan status untouched.

## Files changed

### Backend (modified)
| File | Change |
|------|--------|
| `backend/pyproject.toml`, `backend/uv.lock` | `pillow>=11.0` added to the main dependencies (crop sizing and PNG checks); lock hand-edited, see deviations |
| `shared/kernel.py` | `DocumentNotFoundError`, `DocumentNotReadyError`, `PageOutOfRangeError` (cross-context errors) |
| `library/application/published.py` | Imports those errors from the kernel and re-exports them |
| `bootstrap/model_endpoints.py` | `build_vision_model()` |
| `bootstrap/container.py` | `DiagramModule`, `build_diagram()`, `LibraryModule.files`, `Container.diagram`; `build_qa()` passes `regions=diagram.ask_region` to both engines |
| `bootstrap/main.py` | Mounts the diagram router |
| `qa/application/ports.py` | `MIN_REGION_AREA`; `SelectedRegion` and `AssistantRequest` validate the region (page, area, document among the selected ones) |
| `qa/application/workflow.py` | Optional `regions`: the region reading is source [1]; falls back to search when unavailable |
| `qa/adapters/outbound/langgraph_assistant.py` | The region tool uses `region_passage` and the shared unavailable note; vision failures propagate |
| `qa/adapters/inbound/chat.py` | Optional `region` in the request body (`RegionIn`), validated against `document_ids` |
| `backend/.env.example` | Commented `PROCUREMENT_REGION_RENDER_DPI` |
| `backend/tests/fakes.py`, `backend/tests/pdfs.py` | Extended fakes (with conformance lines) and synthetic PDFs: text, pinout, rotated, quadrant |
| `backend/tests/unit/test_shared_kernel.py`, `unit/test_wiring.py`, `unit/qa/test_chat_router.py`, `unit/qa/test_langgraph_assistant.py`, `unit/qa/test_workflow_assistant.py`, `architecture/test_context_contracts.py` | New cases for the above |

### Backend (new)
| File | Change |
|------|--------|
| `library/adapters/outbound/pdfium/renderer.py` | `PdfiumRenderer`: `render_region` and `words_in_region` (under `PDFIUM_LOCK`) |
| `diagram/application/ports.py` (edit), `prompts.py`, `ask_region.py` | `VisionModelError`; vision prompt and region context; `AskAboutRegion` use case |
| `diagram/adapters/outbound/openai_compat/vision.py` | `OpenAICompatVision` (data URL image, KPIs, key-safe errors) |
| `diagram/adapters/inbound/http.py` | `POST /api/documents/{id}/regions/ask` (422, 404, 409, 503) |
| `qa/application/regions.py` | `region_passage`, `REGION_UNAVAILABLE`, `region_unavailable_note` |
| `tests/fake_vision_server.py` | Fake OpenAI-compatible server |
| `tests/unit/library/test_pdfium_renderer.py`, `tests/unit/diagram/test_{vision_adapter,ask_region,diagram_api}.py` | Unit tests on generated PDFs and the fake server |
| `tests/integration/test_diagram_sit7101.py` | Real-fixture test; skips when `sit7101.pdf` is absent; I never opened the fixture |

### Frontend (modified)
`shared/types.ts` (`SelectedRegion`), `shared/events.tsx` (`diagram:mode`, `region:selected`, both replayed), `features/viewer/geometry.ts` (`bboxFromPoints`, `hasMinRegionArea`), `features/viewer/PdfViewer.tsx` (toggle, selector, answer card, state sync), `features/assistant/{api.ts,chatState.ts,useChat.ts,AnswerView.tsx,ChatPanel.tsx}` (toggle, region pill, `region` in the chat body, turn badge), `styles.css`, `test-setup.ts` (PointerEvent polyfill), and tests: `geometry.test.ts`, `shared/events.test.tsx`, `PdfViewer.test.tsx`, `ChatPanel.test.tsx`, `chatState.test.ts`, `App.test.tsx`.

### Frontend (new)
`features/viewer/api.ts` (`fetchPageElements`, `askRegion`, via `apiFetch`), `features/viewer/RegionSelector.tsx` (drag select and snap-to-figure), `features/viewer/RegionAnswerCard.tsx` (crop, "verify" label, answer as text only).

### Docs
`docs/verify/phase-6.md` (Chrome and Firefox checklist, all boxes unchecked), `docs/codebase-guide.md` (new files and tests).

## Key decisions
- One `PdfiumRenderer` serves both library's and diagram's ports structurally; the container wires it, so no context imports another.
- The text-layer words in the region go to the vision model as authoritative context, so pin names and numbers come from the PDF text and the model only reads layout and curves. The reply is tagged `VISION_MODEL` (approximate) everywhere.
- A region sent with `/api/chat` is validated in the HTTP model and again in `SelectedRegion`; an architecture test keeps qa's and diagram's minimum area constants equal. The frontend has its own copy in `geometry.ts` (not machine-checked).
- Provider failure messages carry no key, image or SDK text (`from None`), and routes return a fixed 503 message.
- The workflow engine got `regions` too so both engines behave the same for a region.

## Deviations from plan
- **Errors moved to `shared/kernel.py`** (`DocumentNotFoundError`, `DocumentNotReadyError`, `PageOutOfRangeError`): the diagram context must raise and map them without importing `library`; `library/application/published.py` re-exports them so existing imports keep working.
- **`pillow` added as a main dependency**: needed to size and verify crops. `uv add` could not finish in the sandbox and rewrote more of the lock than needed, so I reverted it and hand-edited `uv.lock` with only the pillow dependency and `requires-dist` entries. Please let `uv lock --check` (or a normal `uv lock`) confirm it in CI.
- **Extra module `qa/application/regions.py`**: shared by the agent and the workflow engine (DRY), instead of two copies.
- **`AssistantRequest` rejects a region whose document is not selected**: a safety check on the scope rule (tools only reach selected documents); it was implied by the plan, not listed.
- **`uv sync --frozen` removed the `worker` extra from the local `.venv`** (Docling). It does not affect tests (the real-parser tests are skipped by default); run `make setup` to restore it.

## Verify output summary
- Step verifies per the plan all passed when run.
- `make ai-test` from the repo root: **green**. ruff check and format check clean, mypy clean, `700 passed, 54 deselected`, coverage 91.35% (floor 80%); frontend typecheck clean, `11 files, 120 tests passed`.
- `tests/integration/test_diagram_sit7101.py`: **skipped** ("private fixture sit7101.pdf is not present"); not run against a real fixture or a real model.
- Not run: the real browser checklist in `docs/verify/phase-6.md` (Chrome and Firefox), a real vision model, and `make test-integration` (needs the stack).
- The frontend run needed to read `frontend/.env` through vite; I did not open or print it.
- `frontend/tsconfig.tsbuildinfo` (tracked) is rewritten by `tsc -b`; I restored it so the diff stays clean.

## Fix loops
None (this is the first implementation pass).

## Follow-ups (out of scope)
- Rotated and landscape pages: overlay accuracy with Docling frames is a known risk (recorded as a manual check, step 10).
- Real-model quality of pinout and curve reading is for the evaluation phase.
- `docs/verify/phase-3.md` and `phase-4.md` and `.ai/runs/20261206-eval-llm-judge/` are untracked files from other work, not part of this change.
