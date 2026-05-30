"""
Approach 2 — OCR extraction for scanned/image-based PDF pages.

Renders each page to a PNG via pymupdf, then reuses the existing
docextract OCR infrastructure (Tesseract + Pillow with preprocessing).
"""
from __future__ import annotations
import logging

from .text_extractor import ExtractionResult

log = logging.getLogger(__name__)


def extract_page_ocr(
    pdf_path: str,
    page_index: int,
    lang: str = "eng",
    dpi: int = 300,
    min_confidence: int = 60,
) -> ExtractionResult:
    """
    Render a PDF page at the given DPI and OCR it with Tesseract.
    Reuses docextract.utils.ocr for consistent preprocessing across
    the whole application (contrast, Otsu threshold, median filter).
    """
    from docextract.utils.ocr import ocr_available

    if not ocr_available():
        return ExtractionResult(
            text="",
            markdown="",
            confidence=0.0,
            warnings=[
                "Tesseract not found — install from "
                "https://github.com/UB-Mannheim/tesseract/wiki"
            ],
            approach="ocr",
            page_index=page_index,
        )

    png_bytes = _render_page_png(pdf_path, page_index, dpi)
    if not png_bytes:
        return ExtractionResult(
            text="",
            markdown="",
            confidence=0.0,
            warnings=["Failed to render page to PNG"],
            approach="ocr",
            page_index=page_index,
        )

    text, avg_confidence = _run_ocr(png_bytes, lang, min_confidence)

    conf_score = (avg_confidence / 100.0) if avg_confidence is not None else 0.5
    needs_llm = avg_confidence is not None and avg_confidence < min_confidence

    warnings: list[str] = []
    if needs_llm:
        warnings.append(
            f"OCR avg confidence {avg_confidence:.0f}% < threshold {min_confidence}%"
        )

    return ExtractionResult(
        text=text,
        markdown=text,
        confidence=conf_score,
        warnings=warnings,
        needs_llm_fallback=needs_llm,
        approach="ocr",
        page_index=page_index,
    )


# ---------------------------------------------------------------------------
# Page rendering (full page)
# ---------------------------------------------------------------------------

def _render_page_png(pdf_path: str, page_index: int, dpi: int) -> bytes | None:
    """Render a full PDF page to PNG bytes using pymupdf."""
    try:
        import fitz
        doc = fitz.open(pdf_path)
        page = doc[page_index]
        mat = fitz.Matrix(dpi / 72.0, dpi / 72.0)
        pix = page.get_pixmap(matrix=mat, colorspace=fitz.csRGB)
        data = pix.tobytes("png")
        doc.close()
        return data
    except Exception as exc:
        log.debug("Page render failed for %s page %d: %s", pdf_path, page_index, exc)
        return None


# ---------------------------------------------------------------------------
# Region rendering + OCR (for mixed-page extraction)
# ---------------------------------------------------------------------------

def _render_region_png(
    pdf_path: str,
    page_index: int,
    bbox: tuple[float, float, float, float],
    dpi: int,
) -> bytes | None:
    """
    Render only the bbox crop of a PDF page to PNG bytes.
    bbox is (x0, top, x1, bottom) in PDF point coordinates.
    pymupdf's clip= parameter rasterizes only that region — no full-page render.
    """
    try:
        import fitz
        doc = fitz.open(pdf_path)
        page = doc[page_index]
        clip = fitz.Rect(bbox[0], bbox[1], bbox[2], bbox[3])
        mat  = fitz.Matrix(dpi / 72.0, dpi / 72.0)
        pix  = page.get_pixmap(matrix=mat, clip=clip, colorspace=fitz.csRGB)
        data = pix.tobytes("png")
        doc.close()
        return data
    except Exception as exc:
        log.debug(
            "Region render failed for %s page %d bbox %s: %s",
            pdf_path, page_index, bbox, exc,
        )
        return None


def extract_region_ocr(
    pdf_path: str,
    page_index: int,
    bbox: tuple[float, float, float, float],
    lang: str = "eng",
    dpi: int = 300,
    min_confidence: int = 60,
) -> str:
    """
    OCR a single bbox region of a PDF page.

    Returns extracted text as a plain string, or "" on failure / unavailable OCR.
    Does NOT return ExtractionResult — the caller (extract_mixed_page) owns assembly.
    """
    from docextract.utils.ocr import ocr_available

    if not ocr_available():
        log.debug("OCR unavailable — skipping image region on page %d", page_index)
        return ""

    png_bytes = _render_region_png(pdf_path, page_index, bbox, dpi)
    if not png_bytes:
        return ""

    # Guard against degenerate crops (1-pt rules, tiny decorative icons)
    try:
        from PIL import Image
        import io
        img = Image.open(io.BytesIO(png_bytes))
        w, h = img.size
        if w < 20 or h < 10:
            log.debug(
                "Skipping region OCR — rendered crop too small (%dx%d px)", w, h
            )
            return ""
    except Exception:
        pass  # If PIL check fails, let _run_ocr handle it

    text, _conf = _run_ocr(png_bytes, lang, min_confidence)
    return text or ""


# ---------------------------------------------------------------------------
# OCR with per-word confidence tracking
# ---------------------------------------------------------------------------

def _run_ocr(
    png_bytes: bytes, lang: str, min_confidence: int
) -> tuple[str, float | None]:
    """
    Run OCR on PNG bytes and return (text, average_confidence_0_to_100).
    Uses pandas DATAFRAME output when available for word-level confidence
    and reading-order reconstruction. Falls back to image_to_string.
    """
    try:
        import pytesseract
        from PIL import Image
        import io

        # The existing docextract preprocessing pipeline expects an Image object,
        # but ocr_image_bytes() handles all of that internally from raw bytes.
        # For PDFs we need confidence scores, so we drive pytesseract directly
        # after loading the image (preprocessing is handled inside ocr_image_bytes
        # only for the docx path). Here we apply the same steps manually.
        from docextract.utils.ocr import _preprocess  # reuse preprocessing

        img = Image.open(io.BytesIO(png_bytes)).convert("RGB")
        img = _preprocess(img)

        try:
            import pandas  # noqa: F401
            data = pytesseract.image_to_data(
                img, lang=lang, output_type=pytesseract.Output.DATAFRAME
            )
            valid = data[data.conf != -1]
            avg_conf = float(valid["conf"].mean()) if not valid.empty else 0.0

            confident = valid[valid.conf > min_confidence]
            if confident.empty:
                return "", avg_conf

            # Reconstruct reading order: block → paragraph → line → word
            confident = confident.sort_values(
                ["block_num", "par_num", "line_num", "word_num"]
            )
            text = " ".join(confident["text"].dropna().astype(str)).strip()
            return text, avg_conf

        except (ImportError, Exception):
            text = pytesseract.image_to_string(img, lang=lang).strip()
            return text, None

    except Exception as exc:
        log.debug("OCR run failed: %s", exc)
        return "", 0.0
