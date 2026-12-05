# Security report: 20261204-phase2-docling-parser

Full reviews: [`04-security-review.md`](04-security-review.md) (first pass: FAIL on M1; re-review
loop 2: PASS). This file is the final handoff summary for the PR.

## Scanners
| Tool | Ran | Result |
|------|-----|--------|
| gitleaks | yes | clean |
| bandit | yes | clean (subprocess warnings are false positives: argv list, no shell) |
| pip-audit | yes | clean (2,967 locked packages, including torch, docling, rapidocr) |
| semgrep (`p/default`, 44 changed files, 297 rules) | yes (run 2026-12-05) | 0 findings |

## Findings
| ID | Severity | Location | Issue | Exploit scenario | Fix | Status |
|----|----------|----------|-------|------------------|-----|--------|
| M1 | Medium | `library/domain/parsing.py` (regexes, `merge_continued_tables`), `adapters/outbound/docling/codec.py` (`decode_result`) | Post-parse work had no time limit and was superlinear; the parse timeout only covered the child | Crafted PDF hangs the worker for hours after the child finishes | Bounded regexes, single-pass table merge, `MAX_ELEMENTS = 200_000`, `MAX_ELEMENT_TEXT_CHARS = 100_000` | fixed (re-review: adversarial inputs now take milliseconds, 0.43 s for 200k elements) |
| L1 | Low | `isolated.py` | A compromised child runs as the same user and can read the worker's secrets from `/proc` | Needs a code-execution bug in PDFium, Docling or Tesseract | `PR_SET_DUMPABLE=0`, read-only blobs mount, drop capabilities | open (follow-up) |
| L2 | Low | `isolated.py` | No file-size or OOM limits on the child; Tesseract temp images can be left in `/tmp` | Large or pathological PDF fills disk | `TMPDIR` into the work dir, `RLIMIT_FSIZE`, kill the process group | open (follow-up) |
| L3 | Low | `application/ingestion.py` (last two saves) | Upsert `save()` can recreate a document deleted during processing | Race with delete leaves a row with no file | Use an update-only save | open (follow-up) |
| L4 | Low | elements endpoint | No response size limit | Large document returns a large JSON | Covered by the M1 caps; add pagination later | open (follow-up) |
| L5 | Low | `backend/Dockerfile` | Downloaded Docling models are not pinned or checksummed; base image is a tag | Upstream model change | Pin model revision and base image digest | open (follow-up) |
| L6 | Low | markdown rendering of table rows and footnotes | Footnote text copied into every citing row can multiply small input | Malicious parser output inflates worker memory; the worker restarts and the job fails after 2 attempts | Cap cells per table and note text per table | open (follow-up) |
| I7 | Info | decode error path | Invalid `kind`/`source` from the child goes in full into the exception (worker log only) | Only a compromised child | Truncate the value in the message | open (follow-up) |

## Manual review checklist
- [x] Injection (SQL, exec, path): all SQL through `sql()` with parameters; child started with an argv list and no shell; blob keys are UUIDs.
- [x] AuthN/AuthZ on new endpoints, ownership checks: new endpoints are read-only (`elements`); same trust model as Phase 1 (no auth in v1, local stack).
- [x] Secrets/PII in logs or responses: child environment is an allow-list with no API keys or database URL; logs and KPI labels contain ids, counts and bounded values only.
- [x] Input limits and timeouts: parse timeout kills the child's process group; caps on elements and text; `page` and `kind` validated (422).
- [x] Crypto and randomness: no new crypto; UUIDs from the standard library.

Phase 1 controls (cross-site guard, TrustedHostMiddleware, `nosniff`, filename sanitisation, blob path checks, PDFium lock) are unchanged and still tested.

Verdict: PASS (no open Critical or High; Medium M1 fixed and re-reviewed; Low and Info items are follow-ups recorded above)
