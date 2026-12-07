#!/usr/bin/env bash
# Smoke test of the API with synthetic input (docs/kb/06-build-test-run-deploy.html#local-loop).
# Needs a running API (make dev-api, or `make up` with API=http://127.0.0.1:8080/api).
# Usage: docs/kb/samples/smoke.sh /path/to/example-osc100.pdf
set -euo pipefail
API="${API:-http://127.0.0.1:8000/api}"
PDF="${1:?usage: smoke.sh <pdf>}"
TID="$(openssl rand -hex 16)"   # one app_tid for the whole run: grep the logs for it

echo "== health";        curl -fsS "$API/health"; echo
echo "== upload (202 new, 200 duplicate)"
UP="$(curl -sS -w '\n%{http_code}' -H "X-App-Tid: $TID" -F "file=@$PDF;type=application/pdf" "$API/documents")"
echo "$UP" | tail -1
ID="$(echo "$UP" | head -1 | python3 -c 'import json,sys; print(json.load(sys.stdin)["id"])')"
echo "document id: $ID"
echo "== status";        curl -fsS "$API/documents/$ID" | python3 -m json.tool
echo "== not a PDF (400)"; printf 'hello' > /tmp/kb-not-a-pdf.txt
curl -sS -o /dev/null -w '%{http_code}\n' -F "file=@/tmp/kb-not-a-pdf.txt" "$API/documents"
echo "== retry a non-failed document (409)"
curl -sS -o /dev/null -w '%{http_code}\n' -X POST "$API/documents/$ID/retry"
echo "== region question on a document that is not ready (409)"
curl -sS -o /dev/null -w '%{http_code}\n' -H 'Content-Type: application/json' \
  -d '{"page":1,"bbox":[0.1,0.05,0.9,0.4],"question":"Which pin is CLK?"}' \
  "$API/documents/$ID/regions/ask"
echo "== cross-site POST is refused (403)"
curl -sS -o /dev/null -w '%{http_code}\n' -X POST -H 'Origin: https://evil.example' "$API/documents/$ID/retry"
echo "== chat (SSE; without a model provider it ends with an error event)"
curl -sS -N -H 'Content-Type: application/json' \
  -d "{\"question\":\"What is the max VDD?\",\"document_ids\":[\"$ID\"]}" "$API/chat" | head -20
echo "app_tid used for the upload: $TID"
