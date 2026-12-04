"""Shared kernel: the few value objects every context agrees on. Stdlib only.

Keep this tiny. Anything added here couples all contexts; prefer a context-owned
model unless two or more contexts genuinely exchange it.
"""

# This file makes `shared` a package. It is docstring-only on purpose. If you want
# shorter imports (`from procurement_app.shared import BBox`), re-export here:
#   from .kernel import BBox, Provenance, Passage
#   __all__ = ["BBox", "Provenance", "Passage"]
