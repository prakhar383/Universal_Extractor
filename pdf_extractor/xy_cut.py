"""
Stage 3 — XY-Cut Column Splitter.

Recursively splits text spans into rectangular regions by finding the widest
empty horizontal or vertical strip (the "XY-cut" algorithm, classic in
document-layout analysis).

Usage:
    tree    = xy_cut(fitz_blocks, page_w, page_h)
    regions = flatten_to_leaves(tree)   # reading order: top→bottom, left→right
    for region in regions:
        # region.clip_bbox is the (x0, y0, x1, y1) to pass to _extract_spans()

No external dependencies.
"""
from __future__ import annotations
from dataclasses import dataclass, field
from typing import Optional


# Minimum empty-space width (in points) that counts as a column separator.
# 15 pt ≈ 5 mm — works well for standard margins and gutters.
MIN_GAP_PT = 15


@dataclass
class XYRegion:
    """A rectangular region on the page, possibly subdivided into children."""
    x0: float
    y0: float
    x1: float
    y1: float
    region_type: str = "leaf"           # 'leaf' | 'split_v' | 'split_h'
    children: list = field(default_factory=list)

    @property
    def clip_bbox(self) -> tuple:
        return (self.x0, self.y0, self.x1, self.y1)

    @property
    def width(self) -> float:
        return self.x1 - self.x0

    @property
    def height(self) -> float:
        return self.y1 - self.y0


def xy_cut(
    fitz_blocks: list,
    page_w: float,
    page_h: float,
    min_gap: float = MIN_GAP_PT,
) -> XYRegion:
    """
    Build a region tree from fitz block data.

    Returns a single root XYRegion whose leaves (obtainable via
    flatten_to_leaves) represent independent reading zones in the
    correct reading order.

    Args:
        fitz_blocks: list of fitz block dicts (page.get_text("dict")["blocks"])
        page_w, page_h: page dimensions in points
        min_gap: minimum gap width (pts) to split on
    """
    # Convert fitz blocks to simple (x0, y0, x1, y1) tuples for text content
    bboxes = _extract_text_bboxes(fitz_blocks, page_h)
    if not bboxes:
        return XYRegion(0, 0, page_w, page_h)
    return _cut(bboxes, min_gap)


def flatten_to_leaves(region: XYRegion) -> list[XYRegion]:
    """
    Return all leaf regions in reading order (top→bottom, left→right).

    For vertical splits (side-by-side columns), children are sorted left→right.
    For horizontal splits (stacked sections), children are sorted top→bottom.
    """
    if not region.children:
        return [region]

    if region.region_type == "split_v":
        ordered = sorted(region.children, key=lambda r: r.x0)
    else:
        ordered = sorted(region.children, key=lambda r: r.y0)

    result: list[XYRegion] = []
    for child in ordered:
        result.extend(flatten_to_leaves(child))
    return result


# ---------------------------------------------------------------------------
# Internals
# ---------------------------------------------------------------------------

def _extract_text_bboxes(fitz_blocks: list, page_h: float) -> list[tuple]:
    """Extract (x0, y0, x1, y1) for every text span in the body zone."""
    body_top    = page_h * 0.05
    body_bottom = page_h * 0.95
    bboxes: list[tuple] = []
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
                if sx0 < sx1 and sy0 < sy1:
                    bboxes.append((sx0, sy0, sx1, sy1))
    return bboxes


def _cut(bboxes: list[tuple], min_gap: float) -> XYRegion:
    """Recursively split bboxes into a region tree."""
    if not bboxes:
        return XYRegion(0, 0, 0, 0)

    x0 = min(b[0] for b in bboxes)
    y0 = min(b[1] for b in bboxes)
    x1 = max(b[2] for b in bboxes)
    y1 = max(b[3] for b in bboxes)

    if len(bboxes) <= 1:
        return XYRegion(x0, y0, x1, y1)

    # Find widest vertical gap (→ split into left/right columns)
    v_gap, v_pos = _largest_vertical_gap(bboxes)
    # Find widest horizontal gap (→ split into top/bottom sections)
    h_gap, h_pos = _largest_horizontal_gap(bboxes)

    if v_gap < min_gap and h_gap < min_gap:
        return XYRegion(x0, y0, x1, y1)

    if v_gap >= h_gap:
        # Vertical split: left column vs right column
        left  = [b for b in bboxes if b[2] <= v_pos]
        right = [b for b in bboxes if b[0] >= v_pos]
        # Any box that straddles the gap goes to whichever side its center is on
        straddle = [b for b in bboxes if b[0] < v_pos < b[2]]
        for b in straddle:
            cx = (b[0] + b[2]) / 2
            if cx <= v_pos:
                if b not in left:
                    left.append(b)
            else:
                if b not in right:
                    right.append(b)
        if not left or not right:
            return XYRegion(x0, y0, x1, y1)
        return XYRegion(x0, y0, x1, y1, "split_v", [
            _cut(left, min_gap),
            _cut(right, min_gap),
        ])
    else:
        # Horizontal split: top section vs bottom section
        top    = [b for b in bboxes if b[3] <= h_pos]
        bottom = [b for b in bboxes if b[1] >= h_pos]
        straddle = [b for b in bboxes if b[1] < h_pos < b[3]]
        for b in straddle:
            cy = (b[1] + b[3]) / 2
            if cy <= h_pos:
                if b not in top:
                    top.append(b)
            else:
                if b not in bottom:
                    bottom.append(b)
        if not top or not bottom:
            return XYRegion(x0, y0, x1, y1)
        return XYRegion(x0, y0, x1, y1, "split_h", [
            _cut(top, min_gap),
            _cut(bottom, min_gap),
        ])


def _largest_vertical_gap(bboxes: list[tuple]) -> tuple[float, Optional[float]]:
    """Return (gap_width, gap_midpoint_x) of the widest vertical empty strip."""
    if len(bboxes) < 2:
        return 0.0, None
    # Sort spans by left edge; sweep rightward tracking the rightmost seen x1
    sorted_b = sorted(bboxes, key=lambda b: b[0])
    max_gap, best_pos = 0.0, None
    right_edge = sorted_b[0][2]
    for b in sorted_b[1:]:
        gap = b[0] - right_edge
        if gap > max_gap:
            max_gap = gap
            best_pos = right_edge + gap / 2
        right_edge = max(right_edge, b[2])
    return max_gap, best_pos


def _largest_horizontal_gap(bboxes: list[tuple]) -> tuple[float, Optional[float]]:
    """Return (gap_height, gap_midpoint_y) of the widest horizontal empty strip."""
    if len(bboxes) < 2:
        return 0.0, None
    sorted_b = sorted(bboxes, key=lambda b: b[1])
    max_gap, best_pos = 0.0, None
    bottom_edge = sorted_b[0][3]
    for b in sorted_b[1:]:
        gap = b[1] - bottom_edge
        if gap > max_gap:
            max_gap = gap
            best_pos = bottom_edge + gap / 2
        bottom_edge = max(bottom_edge, b[3])
    return max_gap, best_pos
