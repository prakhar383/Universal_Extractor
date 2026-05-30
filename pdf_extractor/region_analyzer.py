"""
Region-level page analyzer.

Splits a PDF page into typed regions — "text", "table", "image" — using
pdfplumber for bordered-table detection and pymupdf for block-level geometry.
Returns regions sorted in reading order (top-to-bottom, left-to-right).
"""
from __future__ import annotations
import logging
from dataclasses import dataclass, field

log = logging.getLogger(__name__)

_TABLE_SETTINGS = {
    "vertical_strategy": "lines",
    "horizontal_strategy": "lines",
}

# Minimum bounding-box area (in PDF points²) for an image block to be
# worth OCR-ing. Filters out 1-pt decorative rules and vector art stubs.
_MIN_IMAGE_AREA = 100.0


@dataclass
class PageRegion:
    bbox: tuple[float, float, float, float]  # (x0, top, x1, bottom) — page coords
    region_type: str                          # "text" | "table" | "image"
    reading_order: int = 0


def analyze_page_regions(
    pdf_path: str,
    page_index: int,
    config: dict,
) -> list[PageRegion]:
    """
    Decompose a PDF page into typed regions sorted by reading order.

    Steps:
    1. pdfplumber find_tables (lines strategy) → table bboxes → "table" regions
    2. pymupdf get_text("dict") blocks:
         type==0 (text):  skip if overlapping a table bbox or empty; emit "text"
         type==1 (image): skip if too small; emit "image"
    3. Sort all regions by (bbox_top, bbox_left).
    """
    regions: list[PageRegion] = []

    # ── Step 1: bordered table regions (pdfplumber) ────────────────────────
    table_bboxes = _get_table_bboxes(pdf_path, page_index)
    for tb in table_bboxes:
        regions.append(PageRegion(bbox=tb, region_type="table"))

    # ── Step 2: content blocks (pymupdf) ──────────────────────────────────
    fitz_blocks = _get_fitz_blocks(pdf_path, page_index)
    for block in fitz_blocks:
        bbox = tuple(block["bbox"])   # (x0, y0, x1, y1) == (x0, top, x1, bottom)
        btype = block.get("type", -1)

        if btype == 0:  # text block
            # Drop blocks that are substantially inside a table (already captured)
            if any(_overlaps(bbox, tb) for tb in table_bboxes):
                continue
            # Drop blocks with no printable content
            raw = "".join(
                span.get("text", "")
                for line in block.get("lines", [])
                for span in line.get("spans", [])
            ).strip()
            if not raw:
                continue
            regions.append(PageRegion(bbox=bbox, region_type="text"))

        elif btype == 1:  # image block
            x0, y0, x1, y1 = bbox
            if (x1 - x0) * (y1 - y0) < _MIN_IMAGE_AREA:
                continue
            # If the image bbox overlaps a text block that already has a readable
            # text layer, treat it as "text" instead of "image" to avoid OCR
            # running on content that pdfplumber can already read — prevents the
            # doubled-character artifact ("IImmaaggeess") from WordArt-style elements.
            overlapping_text = "".join(
                span.get("text", "")
                for other in fitz_blocks
                if other.get("type") == 0 and _overlaps(other["bbox"], bbox, tolerance=5)
                for line in other.get("lines", [])
                for span in line.get("spans", [])
            ).strip()
            region_type = "text" if len(overlapping_text) > 10 else "image"
            regions.append(PageRegion(bbox=bbox, region_type=region_type))

    # ── Step 3: reading order ──────────────────────────────────────────────
    regions.sort(key=lambda r: (r.bbox[1], r.bbox[0]))
    for i, r in enumerate(regions):
        r.reading_order = i

    return regions


# ---------------------------------------------------------------------------
# Internal helpers
# ---------------------------------------------------------------------------

def _get_table_bboxes(pdf_path: str, page_index: int) -> list[tuple]:
    """Return (x0, top, x1, bottom) bboxes for all bordered tables on the page."""
    try:
        import pdfplumber  # type: ignore
        with pdfplumber.open(pdf_path) as pdf:
            page = pdf.pages[page_index]
            finder = page.find_tables(table_settings=_TABLE_SETTINGS)
            return [t.bbox for t in finder.tables]
    except Exception as exc:
        log.debug("Table bbox detection failed on page %d: %s", page_index, exc)
        return []


def _get_fitz_blocks(pdf_path: str, page_index: int) -> list[dict]:
    """Return the raw block dicts from pymupdf get_text('dict')."""
    try:
        import fitz  # pymupdf
        doc = fitz.open(pdf_path)
        page = doc[page_index]
        blocks = page.get_text("dict").get("blocks", [])
        doc.close()
        return blocks
    except Exception as exc:
        log.debug("pymupdf block extraction failed on page %d: %s", page_index, exc)
        return []


def _overlaps(bbox_a: tuple, bbox_b: tuple, tolerance: float = 5.0) -> bool:
    """
    Return True if bbox_a is substantially inside bbox_b.

    "Substantially" = intersection area covers ≥ 50% of bbox_a.
    The tolerance expands bbox_b slightly to absorb sub-pixel border
    differences between pdfplumber and pymupdf coordinate precision.
    """
    ax0, at, ax1, ab = bbox_a
    bx0, bt, bx1, bb = bbox_b

    # Expand bbox_b by tolerance
    bx0 -= tolerance
    bt  -= tolerance
    bx1 += tolerance
    bb  += tolerance

    ix0 = max(ax0, bx0)
    it  = max(at,  bt)
    ix1 = min(ax1, bx1)
    ib  = min(ab,  bb)

    if ix1 <= ix0 or ib <= it:
        return False

    intersection = (ix1 - ix0) * (ib - it)
    a_area = max((ax1 - ax0) * (ab - at), 1.0)
    return (intersection / a_area) >= 0.50
