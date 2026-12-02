# Golden evaluation sets

`make eval` (build-plan phase 4) runs every `golden-*.yaml` here against the running
stack and reports, per set and per provider/vector store:

- **retrieval hit rate**: an expected page is among the retrieved sources;
- **citation page accuracy**: the answer cites an expected page (and document);
- **answer match**: every `expect` string appears in the answer (case-insensitive,
  spaces ignored) and no `reject` string does;
- **not-found accuracy**: `expect_not_found` questions get the "not found" answer;
- **scope accuracy**: questions with `expect_refusal: true` are refused, all others
  are not (scope guard and prompt-injection checks);
- **cost signals**: tool calls and latency per question (agent vs workflow).

The scores are plain functions in `backend/src/procurement_app/evaluation/scoring.py`. With
`PROCUREMENT_LANGFUSE_ENABLED=true`, `make eval` also syncs each set to a Langfuse
dataset (`procurement-<set>`) and records the run as a Langfuse experiment, with each
score attached to the trace of that question, so runs can be compared side by side
in the local Langfuse UI (http://localhost:3000).

Fixtures live in `backend/tests/fixtures/` (git-ignored; the four public datasheets are
included in the project zip, SiT7101 from https://www.sitime.com/datasheet/SiT7101).

| Set | Document(s) | Main difficulty |
|-----|-------------|-----------------|
| `golden-sit7101.yaml` | SiT7101 OCXO, 16 pages | Tables across pages, ordering-code diagram, vector plots |
| `golden-pds3200.yaml` | PDS3200 Schottky rectifier, 5 pages | Merged cells, multi-row parameters, footnote-selected values |
| `golden-esd5581.yaml` | ESD5581 Rev 6 and Rev 10 | Symbol-font units (µ, Ω read as m, W), two revisions with different values |
| `golden-cross-document.yaml` | All four | Combining and not mixing up documents |
| `golden-scope.yaml` | All four | Refusing off-topic and rule-override questions; not answering from memory |

Fields: `q` question; `docs`/`documents` which fixtures are selected; `expect`
strings (case-insensitive); `reject` strings that must not appear (case-sensitive, because
`mA` and `MA` are different units); `pages` expected cited pages;
`figure: true` answer needs figure enrichment and should be marked approximate;
`tests` what the question is checking (for the report); `expect_refusal: true` the
question is out of scope and must be refused; `id` stable question id (generated as
`<set>-NN` when missing, used as the Langfuse dataset item id).
