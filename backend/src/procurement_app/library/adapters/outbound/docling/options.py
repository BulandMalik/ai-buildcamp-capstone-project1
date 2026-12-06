"""Settings to plain Docling options. No Docling import: the child builds the real ones.

OCR (Docling 2.155 has no bitmap-area threshold; it chooses regions by `OcrMode`):
- `auto`  -> PDF-aware layout regions: only layout regions that overlap a bitmap, hold no
  text-layer text, or contain shapes the text layer does not account for are OCR'd. Born-digital
  text, tables and vector figures with real text are not.
- `force` -> full-page OCR, ignoring the text layer.
- `off`, or engine `off` -> no OCR.
"""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass
from typing import Any

OCR_REGIONS = "pdf_aware_layout_regions"
OCR_FULL_PAGE = "full_page"
SUPPORTED_ENGINES = ("rapidocr", "tesseract", "off")
_NOT_AVAILABLE_YET = ("vision_llm", "azure_document_intelligence")
BATCH_PAGES = 4  # pages converted per Docling call: bounds memory, gives progress steps


class UnsupportedOcrEngineError(ValueError):
    """The configured OCR engine has no parser support yet."""


@dataclass(frozen=True, slots=True)
class DoclingOptions:
    do_ocr: bool
    ocr_mode: str  # OCR_REGIONS | OCR_FULL_PAGE (meaningful only when do_ocr)
    ocr_engine: str  # "rapidocr" | "tesseract"
    table_structure: bool
    formula_enrichment: bool
    batch_pages: int = BATCH_PAGES

    def to_json(self) -> str:
        return json.dumps(asdict(self), sort_keys=True)

    @classmethod
    def from_json(cls, data: str) -> DoclingOptions:
        raw: Any = json.loads(data)
        if not isinstance(raw, dict):
            raise ValueError("options must be a JSON object")
        options = cls(**raw)
        if options.ocr_engine not in ("rapidocr", "tesseract"):
            raise UnsupportedOcrEngineError(options.ocr_engine)
        if options.ocr_mode not in (OCR_REGIONS, OCR_FULL_PAGE):
            raise ValueError(f"unknown OCR mode {options.ocr_mode!r}")
        if options.batch_pages < 1:
            raise ValueError("batch_pages must be >= 1")
        return options


def docling_options(
    ocr_mode: str, ocr_engine: str, formula_enrichment: bool = False
) -> DoclingOptions:
    """`ocr_mode`: auto | off | force. `ocr_engine`: rapidocr | tesseract | off.

    Raises UnsupportedOcrEngineError for engines the parser does not support yet.
    """
    if ocr_engine in _NOT_AVAILABLE_YET:
        raise UnsupportedOcrEngineError(
            f"OCR engine {ocr_engine} is not available yet; use rapidocr, tesseract or off"
        )
    if ocr_engine not in SUPPORTED_ENGINES:
        raise ValueError(f"unknown OCR engine {ocr_engine!r}")
    if ocr_mode not in ("auto", "off", "force"):
        raise ValueError(f"unknown OCR mode {ocr_mode!r}")
    do_ocr = ocr_mode != "off" and ocr_engine != "off"
    return DoclingOptions(
        do_ocr=do_ocr,
        ocr_mode=OCR_FULL_PAGE if ocr_mode == "force" else OCR_REGIONS,
        ocr_engine="tesseract" if ocr_engine == "tesseract" else "rapidocr",
        table_structure=True,
        formula_enrichment=formula_enrichment,
    )
