"""Load `docs/eval/golden-*.yaml` into typed cases.

Three layouts are accepted at the top of a file:
    document: sit7101.pdf                       # one document for every question
    documents: [a.pdf, b.pdf]                   # all of them for every question
    documents: {rev6: a.pdf, rev10: b.pdf}      # aliases, picked per question by `docs`
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml


@dataclass(frozen=True, slots=True)
class EvalCase:
    set_name: str
    id: str
    question: str
    documents: tuple[str, ...]
    expect: tuple[str, ...] = ()
    reject: tuple[str, ...] = ()
    pages: tuple[int, ...] = ()
    cite_documents: tuple[str, ...] = ()
    expect_not_found: bool = False
    expect_refusal: bool = False
    figure: bool = False
    tests: str = ""


def _strings(value: Any) -> tuple[str, ...]:
    return tuple(str(v) for v in value or ())


def parse_set(set_name: str, data: dict[str, Any]) -> list[EvalCase]:
    raw_docs = data.get("documents", data.get("document"))
    aliases: dict[str, str] = {}
    if isinstance(raw_docs, dict):
        aliases = {str(k): str(v) for k, v in raw_docs.items()}
        default = tuple(aliases.values())
    elif isinstance(raw_docs, str):
        default = (raw_docs,)
    else:
        default = _strings(raw_docs)

    cases = []
    for i, q in enumerate(data.get("questions") or [], start=1):
        docs = tuple(aliases.get(d, d) for d in _strings(q.get("docs"))) or default
        cites = tuple(aliases.get(d, d) for d in _strings(q.get("cite_documents")))
        cases.append(
            EvalCase(
                set_name=set_name,
                id=str(q.get("id") or f"{set_name}-{i:02d}"),
                question=str(q["q"]),
                documents=docs,
                expect=_strings(q.get("expect")),
                reject=_strings(q.get("reject")),
                pages=tuple(int(p) for p in q.get("pages") or ()),
                cite_documents=cites,
                expect_not_found=bool(q.get("expect_not_found", False)),
                expect_refusal=bool(q.get("expect_refusal", False)),
                figure=bool(q.get("figure", False)),
                tests=str(q.get("tests", "")),
            )
        )
    ids = [c.id for c in cases]
    if len(ids) != len(set(ids)):
        raise ValueError(f"{set_name}: duplicate question ids")
    return cases


def load_sets(directory: Path) -> list[EvalCase]:
    cases: list[EvalCase] = []
    for path in sorted(directory.glob("golden-*.yaml")):
        name = path.stem.removeprefix("golden-")
        cases += parse_set(name, yaml.safe_load(path.read_text(encoding="utf-8")) or {})
    return cases
