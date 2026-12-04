"""The one lock that serializes every pypdfium2 call in the process.

PDFium keeps process-global state and is not thread-safe (pypdfium2 docs, "Incompatibility
with Threading"), while FastAPI runs sync endpoints in a thread pool. Concurrent use
corrupts that state for the rest of the process. Every PDFium user in this package (the
inspector now, the page renderer later) holds `PDFIUM_LOCK` from opening a document until
it is closed. This lock is the only module-level state allowed here.
"""

from __future__ import annotations

import threading

PDFIUM_LOCK = threading.Lock()
