# Security report: 20261205-phase4-assistant-evals

Full scanner results and the process incident are in
`../20261205-phase3-chunking-indexing/04-security-report.md` (same branch, same run).

## Phase 4 specifics
- `POST /api/chat`: pydantic validation at the boundary (question length, document ids, at most 20 documents, at most 20 history turns). Document ids are checked against the ready-document catalog before retrieval.
- Errors: provider exceptions are logged with `logger.exception`; the client receives a fixed message (`UNAVAILABLE_MESSAGE`). No stack trace or key reaches the stream.
- Tools are read-only and limited to the user's selected documents (agent engine; unchanged rule).
- `make eval`: reads `docs/eval/*.yaml`, uploads only fixture files from `backend/tests/fixtures/` that a set names. It sends the app's own HTTP requests; the Langfuse keys are read through `Settings` only when tracing is on, and `Settings` already checks them.
- Langfuse SDK is imported only inside `evaluation/runner.py` (tooling, not a context) and `bootstrap/`; qa adapters keep the existing LangChain/Langfuse boundary.
- No new listener, no new dependency for Phase 4.

## Scanners
Same as Phase 3: gitleaks, bandit, pip-audit, npm audit ok; semgrep has one pre-existing finding in an unchanged workflow file (`github-actions-mutable-action-tag`); re-scan of changed code: 0 findings.

## Accepted risks
- Pre-existing semgrep finding: not accepted by the orchestrator; needs a human decision.

Verdict: PASS (no High or Critical in changed code). Same caveat as Phase 3 about `make ai-security` exiting non-zero.
