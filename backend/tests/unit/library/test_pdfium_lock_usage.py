"""Static check: every pypdfium2 call in the application runs under a PDFium lock.

PDFium is not thread-safe. The API and worker parent use `PDFIUM_LOCK`; the parser child
must use Docling's own `docling.utils.locks.pypdfium2_lock`, because Docling's backends
serialize their pypdfium2 calls on that one (plan 20261204-phase2-docling-parser, Design).

A call counts as locked when it sits inside `with <lock>:`, or inside a module-level
function that is itself only called from inside `with <lock>:` in the same module.
"""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

SRC = Path(__file__).resolve().parents[3] / "src" / "procurement_app"
LOCK_NAMES = {"PDFIUM_LOCK", "pypdfium2_lock"}


def _pdfium_aliases(tree: ast.Module) -> set[str]:
    aliases: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for a in node.names:
                if a.name == "pypdfium2" or a.name.startswith("pypdfium2."):
                    aliases.add(a.asname or a.name.split(".")[0])
        elif isinstance(node, ast.ImportFrom) and (node.module or "").startswith("pypdfium2"):
            aliases.update(a.asname or a.name for a in node.names)
    return aliases


def _root_name(expr: ast.expr) -> str | None:
    while isinstance(expr, ast.Attribute):
        expr = expr.value
    if isinstance(expr, ast.Call):
        return _root_name(expr.func)
    return expr.id if isinstance(expr, ast.Name) else None


def _is_lock(expr: ast.expr) -> bool:
    if isinstance(expr, ast.Name):
        return expr.id in LOCK_NAMES
    return isinstance(expr, ast.Attribute) and expr.attr in LOCK_NAMES


def _calls(tree: ast.Module) -> list[tuple[ast.Call, bool, str | None]]:
    """Every call with: is it lexically under a lock, and its enclosing top-level function."""
    found: list[tuple[ast.Call, bool, str | None]] = []

    def visit(node: ast.AST, locked: bool, function: str | None) -> None:
        if isinstance(node, ast.With | ast.AsyncWith):
            locked = locked or any(_is_lock(item.context_expr) for item in node.items)
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef) and function is None:
            function = node.name
        if isinstance(node, ast.Call):
            found.append((node, locked, function))
        for child in ast.iter_child_nodes(node):
            visit(child, locked, function)

    visit(tree, False, None)
    return found


def unlocked_pdfium_calls(source: str) -> list[int]:
    """Line numbers of pypdfium2 calls that no lock protects."""
    tree = ast.parse(source)
    aliases = _pdfium_aliases(tree)
    if not aliases:
        return []
    calls = _calls(tree)
    callers: dict[str, list[bool]] = {}
    for call, locked, _ in calls:
        if isinstance(call.func, ast.Name):
            callers.setdefault(call.func.id, []).append(locked)
    return [
        call.lineno
        for call, locked, function in calls
        if _root_name(call.func) in aliases
        and not locked
        and not (function and callers.get(function) and all(callers[function]))
    ]


MODULES = sorted(p for p in SRC.rglob("*.py") if "pypdfium2" in p.read_text())


def test_some_modules_use_pypdfium2() -> None:
    assert MODULES  # the scan below must not pass by finding nothing


@pytest.mark.parametrize("path", MODULES, ids=lambda p: str(p.relative_to(SRC)))
def test_every_pypdfium2_call_holds_a_pdfium_lock(path: Path) -> None:
    assert unlocked_pdfium_calls(path.read_text()) == []


def test_the_checker_catches_an_unlocked_call_and_accepts_locked_ones() -> None:
    bad = "import pypdfium2 as pdfium\ndef f(p):\n    return len(pdfium.PdfDocument(p))\n"
    direct = (
        "import pypdfium2 as pdfium\nfrom x import PDFIUM_LOCK\n"
        "def f(p):\n    with PDFIUM_LOCK:\n        return pdfium.PdfDocument(p)\n"
    )
    helper = (
        "import pypdfium2 as pdfium\nfrom docling.utils import locks\n"
        "def g(p):\n    return pdfium.PdfDocument(p)\n"
        "def f(p):\n    with locks.pypdfium2_lock:\n        return g(p)\n"
    )
    helper_also_unlocked = helper + "def h(p):\n    return g(p)\n"
    assert unlocked_pdfium_calls(bad) == [3]
    assert unlocked_pdfium_calls(direct) == []
    assert unlocked_pdfium_calls(helper) == []
    assert unlocked_pdfium_calls(helper_also_unlocked) == [4]
