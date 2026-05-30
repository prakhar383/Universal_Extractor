"""
Stage 1 — Page Layout Classifier.

Classifies each page as:
  'simple'       — single column, run existing pipeline unchanged
  'multi_column' — two clear vertical columns (e.g. academic papers, brochures)
  'panel'        — three or more distinct panels / card-grid layout

Algorithm: vertical projection histogram.
  - Divide the page width into 100 equal bins.
  - For each text span, increment every bin it covers.
  - Bins with near-zero density are "gaps".
  - Count significant gaps (not at the extreme edges, wide enough to be real columns).

No external dependencies beyond the standard library.
"""
from __future__ import annotations


def classify_page(
    fitz_blocks: list,
    page_w: float,
    page_h: float,
    num_bins: int = 100,
    gap_threshold_pct: float = 0.08,
    min_gap_bins: int = 4,
    edge_margin_bins: int = 5,
) -> str:
    """
    Classify the layout of a page from fitz get_text("dict") block data.

    Args:
        fitz_blocks:        list of fitz block dicts (from page.get_text("dict")["blocks"])
        page_w:             page width in points
        page_h:             page height in points
        num_bins:           histogram resolution (100 is fine for all page sizes)
        gap_threshold_pct:  a bin is "empty" when its count < this fraction of the max bin
        min_gap_bins:       a gap must span at least this many bins to count as a column separator
        edge_margin_bins:   ignore gaps within this many bins of the left/right edge

    Returns:
        'simple' | 'multi_column' | 'panel'
    """
    if page_w <= 0:
        return "simple"

    # Collect (x0, x1) for every text span, filtering to the body zone
    # (top 5% and bottom 5% are typically headers/footers — exclude so their
    # narrow side-labels don't ghost as a false column boundary)
    body_top    = page_h * 0.05
    body_bottom = page_h * 0.95

    spans_x: list[tuple[float, float]] = []
    for block in fitz_blocks:
        if block.get("type") != 0:
            continue
        bx0, by0, bx1, by1 = block["bbox"]
        if by1 < body_top or by0 > body_bottom:
            continue
        for line in block.get("lines", []):
            for span in line.get("spans", []):
                if not span.get("text", "").strip():
                    continue
                sx0, sy0, sx1, sy1 = span["bbox"]
                if sx0 < sx1:
                    spans_x.append((sx0, sx1))

    if len(spans_x) < 5:
        return "simple"

    # Build histogram
    hist = [0] * num_bins
    for x0, x1 in spans_x:
        a = max(0, int((x0 / page_w) * num_bins))
        b = min(num_bins - 1, int((x1 / page_w) * num_bins))
        for i in range(a, b + 1):
            hist[i] += 1

    peak = max(hist)
    if peak == 0:
        return "simple"

    threshold = peak * gap_threshold_pct

    # Find significant gaps
    gaps: list[tuple[int, int]] = []
    in_gap = False
    gap_start = 0
    for i, count in enumerate(hist):
        if count < threshold:
            if not in_gap:
                in_gap = True
                gap_start = i
        else:
            if in_gap:
                gap_end = i
                width = gap_end - gap_start
                # Ignore gaps that touch the page edges
                if (width >= min_gap_bins
                        and gap_start >= edge_margin_bins
                        and gap_end <= num_bins - edge_margin_bins):
                    gaps.append((gap_start, gap_end))
                in_gap = False
    # Handle gap that reaches the right edge
    if in_gap:
        gap_end = num_bins
        width = gap_end - gap_start
        if (width >= min_gap_bins
                and gap_start >= edge_margin_bins
                and gap_end <= num_bins - edge_margin_bins):
            gaps.append((gap_start, gap_end))

    if not gaps:
        return "simple"
    if len(gaps) == 1:
        return "multi_column"
    return "panel"
