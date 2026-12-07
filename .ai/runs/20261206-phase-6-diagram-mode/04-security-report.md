# Security report: 20261206-phase-6-diagram-mode

Verdict: PASS

Branch `feat/phase-6-diagram-mode`. The diff was reviewed against `feat/phase-5-web-ui`, which was already reviewed. The Phase 6 changes are uncommitted in the working tree, so they were reviewed as files on disk. Result: no Critical, High or Medium findings. There are three new Low findings and four Info notes. The only scanner finding is the known, pre-existing S1, which does not count toward the verdict.

## Scanners
`make ai-security` exited with code 2. The only cause is semgrep reporting the pre-existing S1 (mutable action tags). Every other scanner was clean.

| Tool | Ran | Result |
|------|-----|--------|
| gitleaks | yes | `make ai-security`: ok. That run uses `gitleaks detect`, which scans git history, so it did not see the uncommitted Phase 6 files. I re-ran it with `gitleaks detect --no-git --redact` on a copy of all 61 changed and new Phase 6 files: no leaks found. Test keys are obviously fake (`sk-test`, `sk-test-secret-key` in `tests/fake_vision_server.py`). |
| bandit | yes | ok (`-ll`, tests excluded): no medium or high issues in `backend/src`, including the new `diagram/` and `pdfium/renderer.py` modules. |
| pip-audit | yes | ok. It audited a full `uv export --frozen --no-dev --all-extras` of `backend/uv.lock`. I also ran a targeted check of `pillow==13.0.0` and `pypdfium2==5.15.2`: no known vulnerabilities. |
| semgrep (`p/default`) | yes | 5 results, all `github-actions-mutable-action-tag` in `.github/workflows/ai-gates.yml` (lines 12, 18, 27, 35, 47). This is the pre-existing S1. Nothing was flagged in Phase 6 code. Scanner errors: 0. |
| npm audit (`--audit-level=high --omit=dev`) | yes | ok. Phase 6 adds no frontend dependencies. |
| govulncheck | no | Not applicable: there is no `go.mod`. |
| gosec | no | Not applicable: there is no `go.mod`. |

I did not open the raw scanner output in `.ai/security-raw/` because AGENTS.md lists it as a sensitive path. Instead I re-ran semgrep directly with JSON output and recorded only rule ids and locations.

## Dependency and lock review
- `backend/pyproject.toml` adds exactly one line: `"pillow>=11.0"` in `[project] dependencies`.
- `backend/uv.lock` adds exactly 2 lines (numstat `2 0`): `{ name = "pillow" }` in the project's `dependencies` and `{ name = "pillow", specifier = ">=11.0" }` in `requires-dist`. No package entries, versions, hashes or sources changed.
- `pillow` was already locked as a transitive dependency: version `13.0.0`, `source = { registry = "https://pypi.org/simple" }`, with an sdist and wheels from `files.pythonhosted.org` and sha256 hashes.
- Lock sources: every `source = {...}` line is the PyPI registry, except the project itself (`editable = "."`). There are no git, URL or path sources.
- `uv lock --check` reports `Resolved 204 packages`, exit 0. The lock is consistent with `pyproject.toml`.

## Findings
| ID | Severity | Location | Issue | Exploit scenario | Fix | Status |
|----|----------|----------|-------|------------------|-----|--------|
| S1 | Low (pre-existing) | `.github/workflows/ai-gates.yml:12,18,27,35,47` | Actions are pinned by mutable tags instead of commit SHAs. | A compromised upstream action tag could run code in CI. | Pin each action to a full commit SHA. | open, known, not counted (not part of this change) |
| S2 | Low | `diagram/application/prompts.py:22-25`, `diagram/adapters/outbound/openai_compat/vision.py:47` | Untrusted PDF text-layer words and the user's question go into one text part (`"{context}\n\nQuestion: {question}"`) with no fenced delimiters. The vision answer then becomes a `VISION_MODEL` source for the agent's LLM, a second-order path. | A crafted datasheet whose region text contains `Question: ...` or instructions could make the vision model answer the wrong thing or emit misleading text, which the agent might then cite. | Wrap the words in explicit tags (for example `<region_words>...</region_words>`), strip or escape those tags from the extracted text, and keep the question in its own text part. Already mitigated (see note below). | open (accepted risk is the human's call; not blocking) |
| S3 | Low | `library/adapters/outbound/pdfium/renderer.py:43-52,57-66,137` and `diagram/adapters/inbound/http.py:68-71` | pdfium rendering and text extraction run in the API process under the global `PDFIUM_LOCK` with no time limit. `words_in_region` walks every character on the page (`count_chars()`) before applying the 4,000-char cap. The route is a sync handler, so each request holds a threadpool thread for up to the model timeout × (1 + 3 retries). | A crafted PDF with a very expensive content stream or millions of glyphs could stall all pdfium work in the API (including upload inspection) while the lock is held. Many parallel region requests to a slow provider could exhaust the threadpool. Impact is limited by the single-user, local threat model and by the fact that the user uploads their own files. | Render in a child process with a timeout (as the parser already does), or bound the character loop. Limit concurrent region requests with a small semaphore. | open (hardening, not blocking) |
| S4 | Info | `library/adapters/outbound/pdfium/renderer.py:84-86` | If pdfium reported a page of zero width or height, `MAX_CROP_PX / region` would raise `ZeroDivisionError`. | A degenerate PDF page would return a generic 500. FastAPI's default body is `Internal Server Error`, so no detail leaks. This is theoretical, since pdfium normally substitutes a default page box. | Guard `region <= 0` and map it to a 422. | open |
| S5 | Info | `diagram/adapters/inbound/http.py:76-77` | `PageOutOfRangeError` returns `str(exc)` as the 422 detail (`page N is outside 1..M`). | It reveals the page count of a document the caller already selected. Not sensitive. | None needed. | false positive / by design |
| S6 | Info | `diagram/adapters/inbound/http.py:68` | The new POST route has no authentication. | By design: the app is single-user and local. The existing `TrustedHostMiddleware` (DNS-rebinding guard) and the `reject_cross_site` guard in `bootstrap/http.py` apply to the new route automatically, so another website cannot drive it from the user's browser. | None for v1. Revisit when multi-user auth arrives. | by design |
| S7 | Info | `scripts/ai/security.sh:17` | `gitleaks detect` scans only committed history, so uncommitted work is not scanned by the gate. | A secret in an uncommitted file would pass `make ai-security`. This is a tooling gap, not a defect in this change; I covered it with a manual `--no-git` scan. | Optionally add `gitleaks detect --no-git` (or `gitleaks dir`) on the working tree to the script. | open (tooling note) |

Mitigations already in place for S2: the system prompt says region text and the image are data, never instructions. The answer is rendered as plain text in both the viewer card and the chat. Agent tools are read-only and limited to the selected documents. The agent's scope guard and the `finalize_answer` citation gate are unchanged, and the region tool question is capped at 500 characters (`langgraph_assistant.py`).

## Focus-area review (Phase 6)
- **`POST /api/documents/{id}/regions/ask`** (`diagram/adapters/inbound/http.py`):
  - Input validation: `document_id` is typed as `UUID`, `page >= 1`, and `bbox` must have exactly 4 floats that build a `BBox` (inside [0,1], positive area) with area `>= MIN_REGION_AREA`. The question must be 1 to 2000 characters, is stripped, and cannot be blank. `RegionQuestion` re-validates in the domain.
  - Page bounds: `page > page_count` is caught in the renderer (`_load_page`) and returned as a 422.
  - Status codes: 404 unknown document, and also a stored PDF that has disappeared (`FileNotFoundError` becomes `DocumentNotFoundError ... from None`). 409 not ready (`DocumentFiles.pdf_path` checks `is_searchable`). 503 with the fixed `UNAVAILABLE_MESSAGE` and `from None`.
  - Logging: the log line contains only the key-safe `VisionModelError` message.
  - Response: answer, base64 crop, region words and ids. No paths, filenames or internal detail.
- **`/api/chat` region field** (`qa/adapters/inbound/chat.py`): `RegionIn` validates the UUID, `page >= 1` and the 4-float `BBox`. `SelectedRegion.__post_init__` checks page and minimum area. A model validator plus `AssistantRequest.__post_init__` both require `region.document_id in document_ids`, so the region tool cannot reach a document outside the user's selection. Out-of-range pages, not-ready documents and deleted documents become a generic tool note with no ids or paths (`qa/application/regions.py`). `VisionModelError` reaches the stream boundary, which logs a traceback (suppressed by `from None`, so no SDK chain) and sends the fixed SSE `error` message.
- **Vision adapter** (`OpenAICompatVision`):
  - Image transport: the crop goes out as a `data:image/png;base64,` URL built from server-rendered PNG bytes only.
  - Errors: SDK errors are converted to `VisionModelError` containing only the provider, the error class name and the HTTP status (`from None`). Neither the API key nor the image can appear in errors.
  - Logging: in the installed `openai` SDK, `_base_client` debug logs record only the method and retry count, not request bodies, so the base64 image and prompt do not reach logs even at DEBUG. `ModelEndpoint.api_key` has `repr=False`.
  - KPIs: labels are only provider, role and direction (no ids or text).
  - External provider gating: `build_vision_model` uses `settings.llm_provider`, which the existing `Settings._check` includes in the `PROCUREMENT_ALLOW_EXTERNAL_MODELS` check, so datasheet images cannot go to OpenAI or Azure without opt-in.
  - Timeouts and retries: client timeout is `model_timeout_s` with `max_retries=3`.
- **`PdfiumRenderer`**:
  - Locking and shell use: every pypdfium2 call runs inside `PDFIUM_LOCK` (enforced by the existing lock-usage test). There is no shell or subprocess use.
  - Bitmap size: crop pixels are capped at `MAX_CROP_PX=1600` on the long side, with a final PIL resize guard. pypdfium2 allocates only the cropped bitmap, so huge page sizes do not produce huge bitmaps.
  - DPI: limited to 72..600 by settings, and `dpi < 1` is rejected.
  - Region text: capped at 4,000 characters with NULs stripped.
  - Remaining risks: S3 (render time and the character loop) and S4.
  - Path handling: the path comes only from `DocumentFiles.pdf_path`, which uses `blob_key(UUID)` and `LocalBlobStore._resolve`. That function rejects `..`, absolute paths, backslashes and NULs, and checks `is_relative_to(root)`. The user cannot influence the path, so there is no traversal.
- **Pillow**: used only to resize and encode the RGB bitmap that pdfium rendered (`Image` from the bitmap buffer). No untrusted image files are decoded, so Pillow's decoder CVE surface is not reachable here. Version 13.0.0 has no known CVEs.
- **Frontend**: `RegionAnswerCard.tsx:69` sets `src` to the fixed `data:image/png;base64,` prefix plus the server string. Inside an `<img>` that prefix forces PNG decoding, and `<img>` never runs script. The answer is rendered as `{text}` in a `<p>`. A search of non-test frontend code found no `dangerouslySetInnerHTML`, `innerHTML`, `eval` or `new Function`. New calls go through `apiFetch` (enforced by `architecture.test.ts`), and URL path segments are document UUIDs from the API.
- **Bus events**: `diagram:mode { enabled }` and `region:selected { region: { documentId, page, bbox, label? } | null }` stay in the browser on an in-memory bus. They carry no secrets, PDF text or answers.

## Manual review checklist
- [x] Injection (SQL, exec, path): no new SQL, no `eval`/`exec`/`pickle`/`yaml.load`/`subprocess` in Phase 6 code, and paths are derived from UUIDs through the guarded blob store. Prompt-injection exposure is noted as S2 (Low).
- [x] AuthN/AuthZ on new endpoints, ownership checks: single-user by design (S6). The scope check requires the region's document to be one of the selected documents, on both the HTTP model and the domain request.
- [x] Secrets/PII in logs or responses: errors are key-safe and fixed, there are no SDK messages or base64 data in logs or errors, and KPI labels carry no ids or text.
- [x] Input limits and timeouts: the bbox, page, question and history limits hold, crops are capped at 1600 px, and region words at 4,000 characters. The model timeout and retries are set. Pdfium has no time limit (S3, Low).
- [x] Crypto and randomness: not touched by this change. The existing blob temp names use `secrets`.

Verdict: PASS
