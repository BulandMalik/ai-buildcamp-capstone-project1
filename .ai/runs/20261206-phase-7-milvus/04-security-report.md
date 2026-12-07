# Security report: <run-id>

## Scanners
| Tool | Ran | Result |
|------|-----|--------|
| gitleaks | yes/no | |
| govulncheck | yes/no | |
| gosec | yes/no | |
| semgrep | yes/no | |

## Findings
| ID | Severity | Location | Issue | Exploit scenario | Fix | Status |
|----|----------|----------|-------|------------------|-----|--------|
| S1 | | `file.go:42` | | | | open / fixed / false positive / accepted by <human> |

## Manual review checklist
- [ ] Injection (SQL, exec, path)
- [ ] AuthN/AuthZ on new endpoints, ownership checks
- [ ] Secrets/PII in logs or responses
- [ ] Input limits and timeouts
- [ ] Crypto and randomness

Verdict: FAIL
