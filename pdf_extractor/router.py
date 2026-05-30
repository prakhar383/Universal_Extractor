"""
Page classifier — decides which extraction approach to use for each PDF page
without actually extracting any content. Fast heuristics only.
"""
from __future__ import annotations
import logging
from dataclasses import dataclass, field
from typing import Literal

log = logging.getLogger(__name__)


@dataclass
class PageDecision:
    approach: Literal["text", "ocr", "llm"]
    reason: str
    confidence: float
    needs_llm_fallback: bool
    metadata: dict = field(default_factory=dict)


def classify_page(pdf_path: str, page_index: int, config: dict) -> PageDecision:
    """
    Inspect a PDF page and decide: text extraction, OCR, or LLM.
    Returns a PageDecision without extracting content.
    """
    try:
        import fitz  # pymupdf
    except ImportError:
        return PageDecision(
            approach="text",
            reason="pymupdf not installed — defaulting to text extraction",
            confidence=0.5,
            needs_llm_fallback=False,
        )

    routing = config.get("routing", {})
    garbled_threshold = routing.get("garbled_char_ratio", 0.05)
    min_text_chars = routing.get("min_text_chars", 50)

    try:
        doc = fitz.open(pdf_path)
        page = doc[page_index]

        text = page.get_text("text")
        text_len = len(text.strip())
        page_area = page.rect.width * page.rect.height

        image_list = page.get_images(full=True)
        n_images = len(image_list)

        font_list = page.get_fonts(full=True)
        # Identity-H without ToUnicode is a known cause of garbled extraction
        has_identity_h = any(
            len(f) > 3 and "Identity-H" in str(f[3])
            for f in font_list
        )

        metadata = {
            "text_len": text_len,
            "page_area": float(page_area),
            "n_images": n_images,
            "n_fonts": len(font_list),
            "has_identity_h": has_identity_h,
        }
        doc.close()

    except Exception as exc:
        log.debug("Page %d inspection failed: %s", page_index, exc)
        return PageDecision(
            approach="text",
            reason=f"inspection error — defaulting to text: {exc}",
            confidence=0.3,
            needs_llm_fallback=False,
        )

    # CASE B: No text layer → likely scanned image
    if text_len == 0:
        return PageDecision(
            approach="ocr",
            reason="no text layer — page appears scanned",
            confidence=0.9,
            needs_llm_fallback=False,
            metadata=metadata,
        )

    # CASE B (weak): Very sparse text on a large page → probably scanned
    if text_len < min_text_chars and page_area > 50_000:
        return PageDecision(
            approach="ocr",
            reason=f"sparse text ({text_len} chars) on large page ({page_area:.0f} pt²)",
            confidence=0.7,
            needs_llm_fallback=False,
            metadata=metadata,
        )

    # CASE C: Garbled encoding
    non_printable = sum(1 for c in text if c == "�" or ord(c) > 65533)
    garbled_ratio = non_printable / max(text_len, 1)

    if garbled_ratio > garbled_threshold:
        return PageDecision(
            approach="text",
            reason=f"garbled char ratio {garbled_ratio:.1%} > threshold {garbled_threshold:.1%}",
            confidence=max(0.2, 0.7 - garbled_ratio),
            needs_llm_fallback=True,
            metadata=metadata,
        )

    if has_identity_h:
        return PageDecision(
            approach="text",
            reason="Identity-H encoding without ToUnicode — possible character substitution",
            confidence=0.5,
            needs_llm_fallback=True,
            metadata=metadata,
        )

    # CASE A: Clean text page
    confidence = max(0.6, 1.0 - garbled_ratio * 10)
    return PageDecision(
        approach="text",
        reason="text layer present and clean",
        confidence=confidence,
        needs_llm_fallback=False,
        metadata=metadata,
    )
