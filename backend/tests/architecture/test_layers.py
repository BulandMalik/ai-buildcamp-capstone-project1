"""Enforce the architecture in docs/architecture.md section 3.

Bounded contexts: library, qa, diagram. Shared kernel: shared.
Inside each context (hexagonal):
    domain      -> stdlib, shared
    application -> stdlib, shared, own domain/application
    adapters    -> third-party, shared, own context; never bootstrap
Between contexts: no imports at all. Only bootstrap wires them together.
"""

from __future__ import annotations

import ast
import sys
from pathlib import Path

import pytest

PKG = "procurement_app"
SRC = Path(__file__).resolve().parents[2] / "src" / PKG
CONTEXTS = ("library", "qa", "diagram")
CORE_LAYERS = {"domain": {"domain"}, "application": {"domain", "application"}}


def _imports(path: Path) -> set[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    names: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
            names.add(node.module)
    return names


def _internal(name: str) -> list[str] | None:
    parts = name.split(".")
    return parts[1:] if parts[0] == PKG and len(parts) > 1 else None


def _violations(root: Path, allowed: object) -> list[str]:
    assert callable(allowed)
    out = []
    for path in sorted(root.rglob("*.py")):
        out += [f"{path.relative_to(SRC)} imports {n}" for n in _imports(path) if not allowed(n)]
    return out


def _is_stdlib(name: str) -> bool:
    return name.split(".")[0] in sys.stdlib_module_names or name == "__future__"


def test_shared_kernel_is_stdlib_only() -> None:
    def ok(n: str) -> bool:
        inner = _internal(n)
        return _is_stdlib(n) or (inner is not None and inner[0] == "shared")

    assert not _violations(SRC / "shared", ok)


@pytest.mark.parametrize("context", CONTEXTS)
def test_contexts_never_import_each_other_or_bootstrap(context: str) -> None:
    def ok(n: str) -> bool:
        inner = _internal(n)
        return inner is None or inner[0] in {context, "shared"}

    assert not _violations(SRC / context, ok)


@pytest.mark.parametrize("context", CONTEXTS)
@pytest.mark.parametrize("layer", sorted(CORE_LAYERS))
def test_core_layers_are_pure(context: str, layer: str) -> None:
    def ok(n: str) -> bool:
        inner = _internal(n)
        if inner is None:
            return _is_stdlib(n)
        if inner[0] == "shared":
            return True
        return inner[0] == context and len(inner) > 1 and inner[1] in CORE_LAYERS[layer]

    assert not _violations(SRC / context / layer, ok)


@pytest.mark.parametrize("context", CONTEXTS)
def test_every_context_has_the_hexagonal_layout(context: str) -> None:
    for part in ("domain", "application", "adapters/inbound", "adapters/outbound"):
        assert (SRC / context / part / "__init__.py").exists(), f"{context}/{part}"


def test_checker_catches_violations(tmp_path: Path) -> None:
    bad = tmp_path / "bad.py"
    bad.write_text("import fastapi\nfrom procurement_app.qa.domain import models\n")
    assert _imports(bad) == {"fastapi", "procurement_app.qa.domain"}
    assert not _is_stdlib("fastapi")
    assert _internal("procurement_app.qa.domain") == ["qa", "domain"]
