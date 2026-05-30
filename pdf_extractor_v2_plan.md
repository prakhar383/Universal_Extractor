# Universal PDF Extractor v2 — Implementation Plan

> **For Claude Code**: This is an *additive* upgrade. Do NOT delete or rewrite existing modules — move them into `extractor/legacy.py` and call them as the fallback path. Every new stage routes back to legacy code when confidence is low, so clean PDFs that currently work continue to work identically.

---

## 1. Goal

Make the extractor handle **multi-column, panel-based, and dashboard-style PDFs** (compliance reports, brochures, infographics) without losing quality on simple single-column documents. No LLM. No heavy ML. Tesseract only for OCR.

## 2. Backwards-Compatibility Contract

Every new module follows these rules:

- A page classified as `simple` skips ALL new logic and runs the existing pipeline.
- An XY-cut that returns a single region is treated as `simple`.
- A region with `confidence < 0.5` is processed by `legacy_extract_page()`.
- Cross-page header/footer detection is **additive** to the existing top/bottom 5% rule — a line is treated as a header/footer if EITHER rule fires.
- The markdown output format is unchanged: headers/footers at the top of the file, body content below.

If a regression is found on a clean PDF, set `PDF_V2=0` env var → the entire pipeline reverts to legacy.

## 3. Architecture

```
PDF Page
   │
   ▼
┌─────────────────────────────────┐
│ Stage 1 · Page Classifier       │  simple / multi_column / panel
└─────────────────────────────────┘
   │
   ▼  (simple → legacy_extract_page, STOP)
┌─────────────────────────────────┐
│ Stage 2 · Shape Extractor       │  rects, lines, circles
└─────────────────────────────────┘
   │
   ▼
┌─────────────────────────────────┐
│ Stage 3 · XY-Cut Splitter       │  tree of rectangular regions
└─────────────────────────────────┘
   │
   ▼
┌─────────────────────────────────┐
│ Stage 4 · Per-Region Reader     │  legacy line/paragraph/table
│                                 │  logic scoped to each region
└─────────────────────────────────┘
   │
   ▼
┌─────────────────────────────────┐
│ Stage 5 · Orphan Marker Pairing │  circled numbers + gauge values
└─────────────────────────────────┘
   │
   ▼
┌─────────────────────────────────┐
│ Stage 6 · Template Cache        │  reuse on repeating pages
└─────────────────────────────────┘
   │
   ▼
┌─────────────────────────────────┐
│ Stage 7 · Cross-Page H/F        │  detect repeated headers/footers
└─────────────────────────────────┘
   │
   ▼
Markdown writer (UNCHANGED — H/F block at top of file)
```

---

## 4. New File Layout

```
extractor/
├── __init__.py
├── legacy.py              ← move ALL existing extractor code here, unchanged
├── types.py               ← new — shared dataclasses
├── stage1_classifier.py   ← new
├── stage2_shapes.py       ← new
├── stage3_xycut.py        ← new
├── stage4_region_reader.py ← new — thin wrappers around legacy functions
├── stage5_orphans.py      ← new
├── stage6_template.py     ← new
├── stage7_header_footer.py ← new
└── pipeline.py            ← new — orchestrates everything
```

---

## 5. Shared Data Structures — `extractor/types.py`

```python
from dataclasses import dataclass, field
from typing import List, Optional, Tuple


@dataclass
class TextSpan:
    """One piece of text with position + styling.
    Populate from PyMuPDF / pdfplumber — library-agnostic."""
    text: str
    x0: float
    y0: float
    x1: float
    y1: float
    font_size: float
    font_name: str = ""
    is_bold: bool = False
    page_num: int = 0

    @property
    def width(self) -> float:    return self.x1 - self.x0
    @property
    def height(self) -> float:   return self.y1 - self.y0
    @property
    def cx(self) -> float:       return (self.x0 + self.x1) / 2
    @property
    def cy(self) -> float:       return (self.y0 + self.y1) / 2
    @property
    def char_count(self) -> int: return len(self.text.strip())


@dataclass
class Shape:
    """Drawn shape from PDF (rect, line, circle, curve)."""
    x0: float
    y0: float
    x1: float
    y1: float
    shape_type: str   # 'rect' | 'line' | 'circle' | 'curve'
    fill_color: Optional[Tuple] = None
    stroke_color: Optional[Tuple] = None

    @property
    def area(self) -> float:
        return max(0.0, (self.x1 - self.x0) * (self.y1 - self.y0))

    def contains(self, span: TextSpan, pad: float = 2.0) -> bool:
        return (self.x0 - pad <= span.x0 and
                self.y0 - pad <= span.y0 and
                self.x1 + pad >= span.x1 and
                self.y1 + pad >= span.y1)


@dataclass
class Region:
    """Logical block of a page — column, panel, or leaf text region."""
    x0: float
    y0: float
    x1: float
    y1: float
    spans: List[TextSpan] = field(default_factory=list)
    children: List["Region"] = field(default_factory=list)
    region_type: str = "leaf"   # 'leaf' | 'split_v' | 'split_h' | 'panel'
    container_shape: Optional[Shape] = None
    confidence: float = 1.0
```

---

## 6. Stage 1 — Page Classifier · `stage1_classifier.py`

```python
from typing import List
from .types import TextSpan


def classify_page(spans: List[TextSpan], page_w: float, page_h: float) -> str:
    """Return 'simple', 'multi_column', or 'panel'.

    Uses a vertical projection profile: count text density per X-bin.
    Big empty gaps in the middle → columns or panels.
    """
    if len(spans) < 5:
        return "simple"

    NUM_BINS = 100
    hist = [0] * NUM_BINS
    for s in spans:
        a = max(0, int((s.x0 / page_w) * NUM_BINS))
        b = min(NUM_BINS - 1, int((s.x1 / page_w) * NUM_BINS))
        for i in range(a, b + 1):
            hist[i] += 1

    if max(hist) == 0:
        return "simple"

    threshold = max(hist) * 0.08
    gaps = []
    in_gap, gap_start = False, 0
    for i, c in enumerate(hist):
        if c < threshold:
            if not in_gap:
                in_gap, gap_start = True, i
        else:
            if in_gap and (i - gap_start) >= 4 and gap_start > 5 and i < NUM_BINS - 5:
                gaps.append((gap_start, i))
            in_gap = False

    if not gaps:           return "simple"
    if len(gaps) == 1:     return "multi_column"
    return "panel"
```

---

## 7. Stage 2 — Shape Extractor · `stage2_shapes.py`

```python
from typing import List
from .types import Shape


def extract_shapes_pymupdf(page) -> List[Shape]:
    """PyMuPDF version. If you use pdfplumber, read page.rects / page.lines /
    page.curves instead — the output Shape list is the same."""
    shapes = []
    for d in page.get_drawings():
        rect = d.get("rect")
        if not rect:
            continue
        x0, y0, x1, y1 = rect
        w, h = x1 - x0, y1 - y0

        if w < 3 and h < 3:
            continue
        if w < 3 or h < 3:
            stype = "line"
        else:
            has_curves = any(it[0] == "c" for it in d.get("items", []))
            stype = "circle" if (abs(w - h) < 5 and has_curves) else "rect"

        shapes.append(Shape(
            x0=x0, y0=y0, x1=x1, y1=y1,
            shape_type=stype,
            fill_color=d.get("fill"),
            stroke_color=d.get("color"),
        ))
    return shapes


def find_container_shapes(shapes: List[Shape], page_area: float,
                          min_area_pct: float = 0.02,
                          max_area_pct: float = 0.5) -> List[Shape]:
    """Rectangles big enough to hold content but smaller than the whole page."""
    out = []
    for s in shapes:
        if s.shape_type != "rect":
            continue
        pct = s.area / page_area if page_area else 0
        if min_area_pct <= pct <= max_area_pct:
            out.append(s)
    return out
```

---

## 8. Stage 3 — XY-Cut Splitter · `stage3_xycut.py`

```python
from typing import List, Tuple, Optional
from .types import TextSpan, Region

MIN_GAP_PX = 15  # tune: smaller → more aggressive splitting


def xy_cut(spans: List[TextSpan], min_gap: float = MIN_GAP_PX) -> Region:
    """Recursively split spans by the widest empty horizontal or vertical strip."""
    if not spans:
        return Region(0, 0, 0, 0, [], [], "leaf")

    x0 = min(s.x0 for s in spans); y0 = min(s.y0 for s in spans)
    x1 = max(s.x1 for s in spans); y1 = max(s.y1 for s in spans)

    if len(spans) == 1:
        return Region(x0, y0, x1, y1, spans, [], "leaf")

    v_gap, v_pos = _largest_v_gap(spans)
    h_gap, h_pos = _largest_h_gap(spans)

    if v_gap < min_gap and h_gap < min_gap:
        return Region(x0, y0, x1, y1, spans, [], "leaf")

    if v_gap >= h_gap:
        left  = [s for s in spans if s.x1 <= v_pos]
        right = [s for s in spans if s.x0 >= v_pos]
        if not left or not right:
            return Region(x0, y0, x1, y1, spans, [], "leaf")
        return Region(x0, y0, x1, y1, spans,
                      [xy_cut(left, min_gap), xy_cut(right, min_gap)], "split_v")
    else:
        top    = [s for s in spans if s.y1 <= h_pos]
        bottom = [s for s in spans if s.y0 >= h_pos]
        if not top or not bottom:
            return Region(x0, y0, x1, y1, spans, [], "leaf")
        return Region(x0, y0, x1, y1, spans,
                      [xy_cut(top, min_gap), xy_cut(bottom, min_gap)], "split_h")


def _largest_v_gap(spans) -> Tuple[float, Optional[float]]:
    if len(spans) < 2: return 0, None
    s = sorted(spans, key=lambda x: x.x0)
    max_gap, pos, cur = 0, None, s[0].x1
    for sp in s[1:]:
        g = sp.x0 - cur
        if g > max_gap:
            max_gap, pos = g, cur + g / 2
        cur = max(cur, sp.x1)
    return max_gap, pos


def _largest_h_gap(spans) -> Tuple[float, Optional[float]]:
    if len(spans) < 2: return 0, None
    s = sorted(spans, key=lambda x: x.y0)
    max_gap, pos, cur = 0, None, s[0].y1
    for sp in s[1:]:
        g = sp.y0 - cur
        if g > max_gap:
            max_gap, pos = g, cur + g / 2
        cur = max(cur, sp.y1)
    return max_gap, pos


def flatten_to_leaves(region: Region) -> List[Region]:
    """Return all leaf regions in reading order (top→bottom, left→right)."""
    if not region.children:
        return [region]
    if region.region_type == "split_v":
        kids = sorted(region.children, key=lambda r: r.x0)
    else:
        kids = sorted(region.children, key=lambda r: r.y0)
    out = []
    for c in kids:
        out.extend(flatten_to_leaves(c))
    return out


def compute_region_confidence(region: Region) -> float:
    """High if spans line up in a clear column; lower if they're scattered."""
    if not region.spans:                return 0.0
    if len(region.spans) < 3:           return 0.7
    x_starts = [s.x0 for s in region.spans]
    width = region.x1 - region.x0
    if width <= 0:                      return 0.5
    spread = (max(x_starts) - min(x_starts)) / width
    return 0.95 if spread < 0.6 else 0.6
```

---

## 9. Stage 4 — Per-Region Reader · `stage4_region_reader.py`

```python
from typing import List, Dict, Any
from .types import Region
from . import legacy  # your existing module


def read_region(region: Region) -> Dict[str, Any]:
    """Run existing line/paragraph/table logic scoped to one region."""
    spans = region.spans

    # Tables: ONLY scan ruling lines within this region's bbox
    tables = legacy.detect_tables_in_bbox(
        spans, region.x0, region.y0, region.x1, region.y1
    )

    # Strip table spans from text
    table_span_ids = {id(s) for t in tables for s in getattr(t, "spans", [])}
    text_spans = [s for s in spans if id(s) not in table_span_ids]

    lines = legacy.group_into_lines(text_spans)
    paragraphs = legacy.group_lines_to_paragraphs(lines)
    headings = legacy.detect_headings_in_block(paragraphs)

    return {
        "region": region,
        "tables": tables,
        "paragraphs": paragraphs,
        "headings": headings,
    }
```

### Heading-detection patch — apply in `legacy.py`

Add this rule to your existing `is_heading()` function (keeps old behavior, adds new signal):

```python
def is_heading(line, body_font_size):
    if line.char_count > 120:
        return False
    if line.avg_font_size > body_font_size * 1.15:
        return True
    # NEW: bold + short + at-body-size = likely heading
    if line.is_bold and line.char_count < 80 and line.avg_font_size >= body_font_size:
        return True
    return False
```

### Table detector signature change — in `legacy.py`

Old: `detect_tables(page_spans)` → New: `detect_tables_in_bbox(spans, x0, y0, x1, y1)`.

Internally, filter ruling lines to those inside `(x0, y0, x1, y1)` before the existing intersection logic runs. Everything else stays the same.

---

## 10. Stage 5 — Orphan Marker Pairing · `stage5_orphans.py`

```python
from typing import List, Tuple
from .types import TextSpan, Shape, Region


def pair_orphan_markers(region: Region, shapes: List[Shape]) -> List[Tuple]:
    """Pair tiny digit-only text (markers like '1', '2', '3' inside circles)
    with the paragraph immediately to their right.

    Returns list of (marker_span, target_span, was_in_shape) tuples."""
    pairs = []
    markers = [s for s in region.spans
               if s.char_count <= 3 and s.text.strip().isdigit()]
    others = [s for s in region.spans if s.char_count > 3]

    for m in markers:
        in_shape = any(sh.contains(m) and sh.area < 2000 for sh in shapes)
        candidates = [
            s for s in others
            if s.x0 > m.x1 and abs(s.cy - m.cy) < m.height * 1.5
        ]
        if not candidates:
            continue
        target = min(candidates, key=lambda s: s.x0 - m.x1)
        if (target.x0 - m.x1) < 50:
            pairs.append((m, target, in_shape))
    return pairs


def gauge_value_pairs(spans: List[TextSpan], shapes: List[Shape]) -> List[Tuple]:
    """Numeric values (e.g. '5.5', '2.5') sitting inside circular shapes
    = scores/gauges. Useful for dashboard-style PDFs like compliance reports."""
    pairs = []
    for s in spans:
        t = s.text.strip()
        if len(t) > 5 or not any(c.isdigit() for c in t):
            continue
        if not _is_numeric(t):
            continue
        for sh in shapes:
            if sh.shape_type == "circle" and sh.contains(s):
                pairs.append((s, sh))
                break
    return pairs


def _is_numeric(t: str) -> bool:
    try:
        float(t.replace("/", "."))
        return True
    except ValueError:
        return False
```

---

## 11. Stage 6 — Template Cache · `stage6_template.py`

```python
import hashlib
from .types import Region


def region_signature(region: Region, page_w: float, page_h: float) -> str:
    """Position-based fingerprint of a region tree, quantized to absorb noise."""
    parts = []

    def walk(r, depth=0):
        rx0 = round(r.x0 / page_w * 20) if page_w else 0
        ry0 = round(r.y0 / page_h * 20) if page_h else 0
        rx1 = round(r.x1 / page_w * 20) if page_w else 0
        ry1 = round(r.y1 / page_h * 20) if page_h else 0
        parts.append(f"{depth}:{r.region_type}:{rx0},{ry0},{rx1},{ry1}")
        for c in r.children:
            walk(c, depth + 1)

    walk(region)
    return hashlib.md5("|".join(parts).encode()).hexdigest()[:16]


class TemplateCache:
    """Future use: cache parsing decisions when pages have identical layouts.
    For now it just records signatures so you can detect repeated layouts."""

    def __init__(self):
        self.templates = {}

    def seen(self, signature: str) -> bool:
        return signature in self.templates

    def record(self, signature: str, region: Region):
        self.templates.setdefault(signature, region)
```

---

## 12. Stage 7 — Cross-Page Header/Footer · `stage7_header_footer.py`

```python
from typing import List, Set, Dict
from collections import Counter
from .types import TextSpan


def detect_repeated_lines(pages_spans: List[List[TextSpan]],
                          min_occurrence: int = 3,
                          min_pages_pct: float = 0.5) -> Set[str]:
    """Lines appearing on >= min_occurrence pages (or >= 50% of pages,
    whichever is larger) are treated as headers/footers."""
    if not pages_spans:
        return set()

    n = len(pages_spans)
    thresh = max(min_occurrence, int(n * min_pages_pct))

    counter: Counter = Counter()
    for spans in pages_spans:
        unique = {s.text.strip() for s in spans if s.text.strip()}
        for line in unique:
            counter[line] += 1

    return {line for line, c in counter.items() if c >= thresh}


def classify_repeated_by_position(repeated: Set[str],
                                  pages_spans: List[List[TextSpan]],
                                  page_h: float) -> Dict[str, str]:
    """Tag each repeated line as 'header', 'footer', or 'body'."""
    out = {}
    for line in repeated:
        ys = []
        for spans in pages_spans:
            for s in spans:
                if s.text.strip() == line:
                    ys.append(s.cy)
        if not ys:
            continue
        avg = sum(ys) / len(ys)
        if   avg < page_h * 0.10:  out[line] = "header"
        elif avg > page_h * 0.90:  out[line] = "footer"
        else:                      out[line] = "body"
    return out
```

---

## 13. Pipeline Orchestration · `pipeline.py`

```python
import os
from typing import List
from . import legacy
from .types import TextSpan
from .stage1_classifier import classify_page
from .stage2_shapes import extract_shapes_pymupdf
from .stage3_xycut import xy_cut, flatten_to_leaves, compute_region_confidence
from .stage4_region_reader import read_region
from .stage5_orphans import pair_orphan_markers, gauge_value_pairs
from .stage6_template import TemplateCache, region_signature
from .stage7_header_footer import (
    detect_repeated_lines, classify_repeated_by_position
)


def extract_pdf(pdf_path: str) -> str:
    # Kill switch
    if os.getenv("PDF_V2", "1") != "1":
        return legacy.extract_pdf_full(pdf_path)

    pages_spans = legacy.load_spans_from_pdf(pdf_path)
    page_dims = legacy.load_page_dimensions(pdf_path)
    pdf_doc = legacy.open_pdf(pdf_path)  # PyMuPDF doc, for shape extraction

    # === Stage 7: detect H/F across ALL pages, BEFORE per-page processing ===
    repeated = detect_repeated_lines(pages_spans, min_occurrence=3)
    page_h_ref = page_dims[0][1] if page_dims else 800
    hf = classify_repeated_by_position(repeated, pages_spans, page_h_ref)
    headers = {l for l, t in hf.items() if t == "header"}
    footers = {l for l, t in hf.items() if t == "footer"}

    cache = TemplateCache()
    page_outputs = []

    for page_num, spans in enumerate(pages_spans):
        pw, ph = page_dims[page_num]

        # Strip cross-page H/F
        body = [s for s in spans
                if s.text.strip() not in headers
                and s.text.strip() not in footers]

        # Existing top/bottom 5% rule still applies (additive)
        body = [s for s in body
                if s.y0 > ph * 0.05 and s.y1 < ph * 0.95]

        # === Stage 1 ===
        page_type = classify_page(body, pw, ph)

        if page_type == "simple":
            # FALLBACK — your current pipeline, untouched
            page_outputs.append({
                "page_num": page_num,
                "page_type": "simple",
                "legacy_markdown": legacy.extract_page_markdown(page_num, body),
            })
            continue

        # === Stage 2 ===
        shapes = extract_shapes_pymupdf(pdf_doc[page_num])

        # === Stage 3 ===
        tree = xy_cut(body)
        leaves = flatten_to_leaves(tree)

        # === Stage 6 (record only for now) ===
        cache.record(region_signature(tree, pw, ph), tree)

        # === Stage 4 ===
        region_results = []
        for r in leaves:
            r.confidence = compute_region_confidence(r)
            if r.confidence < 0.5:
                region_results.append({
                    "legacy_markdown": legacy.extract_page_markdown(page_num, r.spans)
                })
            else:
                region_results.append(read_region(r))

        # === Stage 5 ===
        orphans = []
        for r in leaves:
            orphans.extend(pair_orphan_markers(r, shapes))
        gauges = gauge_value_pairs(body, shapes)

        page_outputs.append({
            "page_num": page_num,
            "page_type": page_type,
            "regions": region_results,
            "orphans": orphans,
            "gauges": gauges,
        })

    return _render_markdown(headers, footers, page_outputs)


def _render_markdown(headers, footers, page_outputs) -> str:
    md = []
    # H/F block at TOP — preserves your existing output contract
    if headers:
        md.append("## Page Headers\n\n")
        for h in sorted(headers):
            md.append(f"- {h}\n")
        md.append("\n")
    if footers:
        md.append("## Page Footers\n\n")
        for f in sorted(footers):
            md.append(f"- {f}\n")
        md.append("\n")
    if headers or footers:
        md.append("---\n\n")

    # Body
    for po in page_outputs:
        md.append(f"\n<!-- page {po['page_num'] + 1} ({po['page_type']}) -->\n\n")

        if po["page_type"] == "simple":
            md.append(po["legacy_markdown"])
            md.append("\n\n---\n\n")
            continue

        # Gauges first (summary scores for dashboard pages)
        for span, _shape in po.get("gauges", []):
            md.append(f"**Score: {span.text.strip()}**\n\n")

        # Region content
        for rr in po["regions"]:
            if "legacy_markdown" in rr:
                md.append(rr["legacy_markdown"])
                continue
            for h in rr.get("headings", []):
                md.append(f"## {h.text}\n\n")
            for p in rr.get("paragraphs", []):
                md.append(p.text + "\n\n")
            for t in rr.get("tables", []):
                md.append(legacy.render_table_markdown(t) + "\n\n")

        # Orphan-paired numbered lists
        if po.get("orphans"):
            md.append("\n")
            for marker, target, _ in po["orphans"]:
                md.append(f"{marker.text.strip()}. {target.text.strip()}\n")
            md.append("\n")

        md.append("---\n\n")

    return "".join(md)
```

---

## 14. Required Legacy Function Signatures

For Stages 4 and the pipeline to work, `legacy.py` must expose these. If your existing names differ, add thin aliases — do not rewrite the bodies.

```python
# Required in legacy.py:
def load_spans_from_pdf(pdf_path: str) -> List[List[TextSpan]]: ...
def load_page_dimensions(pdf_path: str) -> List[Tuple[float, float]]: ...
def open_pdf(pdf_path: str): ...   # returns PyMuPDF doc

def group_into_lines(spans): ...
def group_lines_to_paragraphs(lines): ...
def detect_headings_in_block(paragraphs): ...
def detect_tables_in_bbox(spans, x0, y0, x1, y1): ...   # NEW signature
def render_table_markdown(table) -> str: ...

def extract_page_markdown(page_num, spans) -> str: ...  # full legacy path
def extract_pdf_full(pdf_path) -> str: ...              # the old top-level call
```

---

## 15. Integration Steps for Claude Code

1. Create directory `extractor/`. Move ALL existing extractor code into `extractor/legacy.py`. Do not modify its internals yet.
2. Add a `TextSpan` adapter in `legacy.py` that converts whatever object your library returns into the dataclass from `types.py`.
3. Modify `detect_tables(...)` → `detect_tables_in_bbox(spans, x0, y0, x1, y1)` by filtering ruling lines / cells to those inside the bbox. The intersection logic is unchanged.
4. Patch `is_heading(...)` to add the bold-short-line rule shown in §9.
5. Create the seven new stage files exactly as in §6–§12.
6. Create `pipeline.py` per §13.
7. Update the project's main entry point (`main.py`, `cli.py`, etc.) — replace its call to the old extractor with `from extractor.pipeline import extract_pdf`.
8. Add env var `PDF_V2` (default `"1"`). Setting it to `"0"` reverts to legacy entirely.

---

## 16. Testing Checklist

| # | Test input | Expected outcome |
|---|-----------|------------------|
| 1 | Clean single-column report | Output near-identical to legacy. Diff should be empty or whitespace-only. |
| 2 | Two-column academic paper | Left column text appears completely before right column text. No interleaving. |
| 3 | Alotten compliance PDF (the uploaded test file) | Each section's score and risks grouped under its title. Footer "Prepared by Zoe Walters…" appears once at top of MD, not in body. |
| 4 | Invoice with bordered table | Table renders correctly with cells aligned. |
| 5 | PDF with NO repeating H/F | No spurious "Page Headers" / "Page Footers" block at top. |
| 6 | PDF with classical top-margin header | Header captured by either the 5% rule OR cross-page rule. Appears once at top of MD. |
| 7 | Scanned PDF (OCR path) | Tesseract path unchanged, output unchanged. |
| 8 | PDF v2 disabled (`PDF_V2=0`) | Output byte-identical to current legacy output. |

For each test, store a "golden" markdown file and diff on every CI run.

---

## 17. What Will Definitely Improve

- Multi-column papers and brochures — text no longer interleaves across columns.
- Dashboard / compliance PDFs with panels and cards — sections stay grouped together with their content.
- Numbered lists where the number is rendered inside a separate circle or box — markers now pair correctly.
- Footers like "Prepared by …" sitting mid-page (not in the bottom 5%) — caught by cross-page repetition.
- Headings that are bold but not larger than body text — caught by the new bold-short rule.
- Tables that share a page with non-table content — fewer false positives because table detection runs per region.

## 18. Known Limitations (Unchanged from Current State)

- **Borderless tables** — no reliable non-LLM solution. Will be read as paragraphs.
- **Chart and graph data values** — axis labels readable via OCR; data points are not extractable.
- **Handwriting** — Tesseract weakness; unaddressed.
- **Curved or irregular reading order** (text artistically flowing around an image) — XY-cut assumes rectangular regions. Will degrade gracefully but may misorder.
- **Math, chemistry formulas, sheet music** — unchanged.
- **Pure-image PDFs (e.g., scanned magazines)** — OCR runs, structure recovery still limited.

## 19. Tuning Knobs

Adjust without code changes (move to a config file later):

| Knob | File | Default | Effect |
|------|------|---------|--------|
| `MIN_GAP_PX` | `stage3_xycut.py` | 15 | Min empty space (pts) to consider a split. Increase for tighter layouts. |
| `min_occurrence` | `stage7_header_footer.py` | 3 | Pages a line must repeat on to count as H/F. |
| `min_pages_pct` | `stage7_header_footer.py` | 0.5 | Alternative H/F threshold for short PDFs. |
| Confidence threshold | `pipeline.py` | 0.5 | Below this, region falls back to legacy. |
| `min_area_pct` / `max_area_pct` | `stage2_shapes.py` | 0.02 / 0.5 | Size range for "container" shapes. |

---

## 20. Sanity Check Before Shipping

Run this assertion in your test harness:

```python
# For every PDF in test corpus, both pipelines must succeed
for pdf in test_corpus:
    legacy_out = subprocess.run(["python", "main.py", pdf], env={"PDF_V2": "0"})
    v2_out     = subprocess.run(["python", "main.py", pdf], env={"PDF_V2": "1"})
    assert legacy_out.returncode == 0
    assert v2_out.returncode == 0
    # For clean PDFs: outputs must be similar (>= 95% line overlap)
    if pdf in clean_pdfs:
        assert similarity(legacy_out.stdout, v2_out.stdout) >= 0.95
```

If §16 test 1 or §20 fail, fix the new logic — never modify legacy to make a test pass.

---

End of plan.
