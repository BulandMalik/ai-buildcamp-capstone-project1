"""Shared kernel: the few value objects every context agrees on. Stdlib only.

Keep this tiny. Anything added here couples all contexts; prefer a context-owned
model unless two or more contexts genuinely exchange it.
"""
