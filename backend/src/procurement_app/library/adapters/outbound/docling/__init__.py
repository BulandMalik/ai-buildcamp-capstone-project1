"""DocumentParser on Docling, run in an isolated child process.

Import rules: `isolated.py`, `options.py`, `codec.py` and `geometry.py` never import
Docling, so the API process (which wires the parser through the container) stays free of
PyTorch. Only `converter.py` (needs `docling`) and `translate.py` (needs `docling-core`)
do; they run in the child started by `bootstrap/parse_child.py`.
"""
