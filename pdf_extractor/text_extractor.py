"""
Approach 1 — direct text extraction using pdfplumber (tables + layout)
with pymupdf for heading detection via font-size heuristics.
"""
from __future__ import annotations
import logging
from dataclasses import dataclass, field

log = logging.getLogger(__name__)

# pdfplumber table detection settings: prefer drawn lines over whitespace inference.
# "lines" strategy finds columns/rows only where actual border lines exist in the PDF,
# which avoids picking up invisible structural bounding boxes as phantom column delimiters.
_TABLE_SETTINGS = {
    "vertical_strategy": "lines",
    "horizontal_strategy": "lines",
}

# Common PDF ligature artifacts mapped back to their ASCII equivalents.
# Greek (U+0370-U+03FF) and math (U+2200-U+22FF) are NOT in this map
# and are intentionally preserved as valid Unicode.
_LIGATURE_MAP: dict[str, str] = {
    "ﬀ": "ff",
    "ﬁ": "fi",
    "ﬂ": "fl",
    "ﬃ": "ffi",
    "ﬄ": "ffl",
    "ﬅ": "st",
}


def _normalize_unicode(text: str) -> str:
    """Replace PDF ligature artifacts with their ASCII equivalents."""
    for lig, rep in _LIGATURE_MAP.items():
        text = text.replace(lig, rep)
    return text


# ---------------------------------------------------------------------------
# Span-level constants
# ---------------------------------------------------------------------------

_BULLET_FONTS = frozenset(("wingdings", "symbol", "zapfdingbats", "webdings", "marlett"))
_BULLET_CHARS = frozenset("•●■▪▫◦▸▹►▻○◆◇★☆·")
_MONO_FONTS   = (
    "courier", "mono", "consolas", "inconsolata", "sourcecodepr",
    "lucidaconsole", "dejavumono", "notomono", "fixedsys", "terminal",
    "coderegular", "codebold",
)


# ---------------------------------------------------------------------------
# Span-level helpers
# ---------------------------------------------------------------------------

def _is_span_mono(span: dict) -> bool:
    """True if the span is in a monospace font."""
    if span.get("flags", 0) & 8:
        return True
    return any(f in span.get("font", "").lower() for f in _MONO_FONTS)


def _span_overlaps_region(bbox: tuple, region: tuple, tolerance: float = 2.0) -> bool:
    """True if bbox has ANY overlap with region (for clip filtering)."""
    ax0, at, ax1, ab = bbox
    rx0, rt, rx1, rb = region
    return not (ax1 < rx0 - tolerance or ax0 > rx1 + tolerance
                or ab < rt - tolerance or at > rb + tolerance)


def _bboxes_overlap(a: tuple, b: tuple, tolerance: float = 5.0) -> bool:
    """True if two bounding boxes overlap (used to deduplicate combined table results)."""
    ax0, at, ax1, ab = a
    bx0, bt, bx1, bb = b
    return not (ax1 < bx0 - tolerance or ax0 > bx1 + tolerance
                or ab < bt  - tolerance or at  > bb  + tolerance)


def _span_in_any_table(bbox: tuple, table_bboxes: list, tolerance: float = 5.0) -> bool:
    """
    True if the center point of bbox falls inside any table bounding box.
    Center-point containment is unambiguous — avoids the false-negative
    that the old >=50% area overlap test had for small word-level spans.
    """
    ax0, at, ax1, ab = bbox
    cx = (ax0 + ax1) / 2
    cy = (at  + ab) / 2
    for bx0, bt, bx1, bb in table_bboxes:
        if (bx0 - tolerance <= cx <= bx1 + tolerance and
                bt  - tolerance <= cy <= bb  + tolerance):
            return True
    return False


def _join_paragraph_lines(lines: list[str]) -> list[str]:
    """
    Merge continuation lines within a block — undoes PDF visual line-wrapping.

    A line is merged onto the previous when:
    - Previous line does NOT end with terminal punctuation (. ! ? : ;)
    - Previous line is NOT a structural element (heading, table row)
    - Current line is NOT a new structural element
    - Current line starts with a lowercase letter (strong continuation signal)
    """
    TERMINALS = frozenset(".!?:;")
    result: list[str] = []
    for line in lines:
        if not result or not line.strip():
            result.append(line)
            continue
        prev = result[-1]
        ps   = prev.rstrip()
        cs   = line.lstrip()
        # Structural boundaries — never merge across these
        if (ps.endswith("|") or ps.startswith("#")
                or cs.startswith("#")
                or cs.startswith("- ") or cs.startswith("* ")
                or (cs and cs[0].isdigit() and len(cs) > 1 and cs[1] in ". )")):
            result.append(line)
            continue
        if ps and ps[-1] in TERMINALS:
            result.append(line)
            continue
        if cs and cs[0].islower():
            result[-1] = ps + " " + cs   # continuation — join with a space
        else:
            result.append(line)
    return result


def _extract_spans(
    fitz_blocks: list,
    table_bboxes: list,
    heading_map: dict,
    clip_bbox: tuple | None = None,
    page_height: float = 0.0,
    hf_collector: list[str] | None = None,
) -> list[tuple[float, str]]:
    """
    Build formatted markdown blocks from pre-loaded pymupdf block data.

    Returns list of (block_top_y, markdown_text) tuples, one per content block.
    The caller is responsible for sorting by y and interleaving with tables.

    Detects bold, italic, superscripts, monospace code blocks, bullet glyphs.
    Skips blocks inside table_bboxes and H/F zones.
    """
    span_blocks: list[tuple[float, str]] = []

    hf_top    = page_height * 0.05 if page_height > 0 else -1
    hf_bottom = page_height * 0.95 if page_height > 0 else -1

    for block in fitz_blocks:
        if block.get("type") != 0:
            continue

        bb = block["bbox"]

        # Clip to region if requested
        if clip_bbox is not None and not _span_overlaps_region(bb, clip_bbox):
            continue

        # Header / footer spatial filter
        if page_height > 0:
            center_y = (bb[1] + bb[3]) / 2
            if center_y < hf_top or center_y > hf_bottom:
                if hf_collector is not None:
                    block_text = " ".join(
                        span.get("text", "")
                        for line in block.get("lines", [])
                        for span in line.get("spans", [])
                    ).strip()
                    if block_text:
                        hf_collector.append(block_text)
                continue

        # Skip blocks whose center falls inside a table
        if _span_in_any_table(bb, table_bboxes):
            continue

        # Per-block accumulators (re-created each iteration — no closure issues)
        block_content: list[str] = []
        code_buffer:   list[str] = []
        pending_bullet = False

        for line in block.get("lines", []):
            spans = [s for s in line.get("spans", []) if s.get("text", "").strip()]
            if not spans:
                continue

            oys = [s["origin"][1] for s in spans if s.get("origin")]
            base_y = sorted(oys)[len(oys) // 2] if oys else 0.0
            line_all_mono = all(_is_span_mono(s) for s in spans)

            line_parts: list[str] = []
            first_span = True
            prev_x1:   float | None = None   # right edge of previous span
            prev_size: float        = 12.0   # font size of previous span

            for span in spans:
                raw   = span.get("text", "")
                if not raw:
                    continue
                font  = span.get("font", "").lower()
                flags = span.get("flags", 0)
                oy    = span.get("origin", (0, base_y))[1]
                size  = float(span.get("size", 12.0))
                bbox  = span.get("bbox", (0.0, 0.0, 0.0, 0.0))

                # Inter-span space synthesis.
                # PDFs from design software (Canva, InDesign, Illustrator) often
                # split a single visual word across multiple spans with no space
                # character between them.  When the horizontal gap between the
                # right edge of the previous span and the left edge of this one
                # exceeds ~30% of a typical character width, insert a space.
                # char_width ≈ font_size × 0.45  (standard em approximation)
                if prev_x1 is not None and line_parts:
                    x_gap  = bbox[0] - prev_x1
                    char_w = ((prev_size + size) / 2.0) * 0.45
                    if x_gap > char_w * 0.30:
                        tail = line_parts[-1][-1] if line_parts[-1] else ""
                        head = raw[0]
                        # Don't double-insert: skip if space already present,
                        # or if the next char is punctuation that attaches.
                        if (tail not in (" ", "\t", "-", "*", "_", "`", "^", "(", "[")
                                and head not in (" ", "\t", ",", ".", "!", "?",
                                                 ")", "]", ":", ";", "'", '"')):
                            line_parts.append(" ")

                prev_x1   = bbox[2]
                prev_size = size
                stripped  = raw.strip()

                if first_span and 1 <= len(stripped) <= 2:
                    if (any(bf in font for bf in _BULLET_FONTS) or stripped in _BULLET_CHARS):
                        line_parts.append("- ")
                        first_span = False
                        continue
                first_span = False

                is_bold   = bool(flags & 16) or "bold"    in font
                is_italic = bool(flags & 2)  or "italic"  in font or "oblique" in font
                is_super  = bool(flags & 1)  or (base_y != 0 and oy < base_y - 2)

                if is_super:
                    line_parts.append(f"^{stripped}^")
                elif line_all_mono:
                    line_parts.append(raw)
                elif is_bold and is_italic:
                    line_parts.append(f"***{stripped}***")
                elif is_bold:
                    line_parts.append(f"**{stripped}**")
                elif is_italic:
                    line_parts.append(f"*{stripped}*")
                else:
                    line_parts.append(raw)

            if not line_parts:
                continue

            line_text = "".join(line_parts).strip()
            if not line_text:
                continue

            if pending_bullet:
                line_text      = "- " + line_text
                pending_bullet = False
            elif line_text == "-":
                pending_bullet = True
                continue

            plain = line_text.strip("*").strip("_").strip()
            if plain in heading_map:
                # Flush code buffer before a heading
                if code_buffer:
                    block_content.append("```\n" + "\n".join(code_buffer) + "\n```")
                    code_buffer.clear()
                level = heading_map[plain]
                block_content.append(f"{'#' * level} {plain}")
                continue

            if line_all_mono:
                code_buffer.append(line_text)
            else:
                if code_buffer:
                    block_content.append("```\n" + "\n".join(code_buffer) + "\n```")
                    code_buffer.clear()
                block_content.append(line_text)

        if pending_bullet:
            block_content.append("-")

        # Flush trailing code buffer
        if code_buffer:
            block_content.append("```\n" + "\n".join(code_buffer) + "\n```")
            code_buffer.clear()

        block_content = _join_paragraph_lines(block_content)
        if block_content:
            span_blocks.append((bb[1], "\n".join(block_content)))

    return span_blocks


@dataclass
class ExtractionResult:
    text: str
    markdown: str
    tables: list = field(default_factory=list)
    confidence: float = 1.0
    warnings: list[str] = field(default_factory=list)
    needs_llm_fallback: bool = False
    approach: str = "text"
    page_index: int = 0
    header_footer: list[str] = field(default_factory=list)


def extract_page_text(pdf_path: str, page_index: int, config: dict) -> ExtractionResult:
    """
    Extract text from a single PDF page.

    Automatically detects multi-column and panel layouts via the page
    classifier and routes to the appropriate extraction path.
    Simple single-column pages run the existing fast path unchanged.
    """
    routing = config.get("routing", {})
    garbled_threshold = routing.get("garbled_char_ratio", 0.05)

    try:
        import pdfplumber  # type: ignore
    except ImportError:
        log.debug("pdfplumber not installed — falling back to pymupdf")
        return _extract_pymupdf(pdf_path, page_index)

    try:
        return _extract_pdfplumber(pdf_path, page_index, garbled_threshold)
    except Exception as exc:
        log.debug("pdfplumber failed on page %d: %s — trying pymupdf", page_index, exc)
        result = _extract_pymupdf(pdf_path, page_index)
        result.warnings.append(f"pdfplumber error: {exc}")
        return result


def _extract_multicolumn(
    pdf_path: str,
    page_index: int,
    fitz_blocks: list,
    page_w: float,
    page_h: float,
    heading_map: dict,
    garbled_threshold: float,
) -> ExtractionResult:
    """
    Extract a multi-column or panel page by splitting it into regions first,
    then running _extract_spans() on each region independently.

    Full-width tables (wider than 65% of page_w) are extracted as whole units
    BEFORE xy_cut runs, so column-gap detection in a narrow header/sidebar
    section cannot split a full-width table in half.

    Reading order: all content items (column regions + full-width tables) are
    sorted by (y, x) at the end, preserving top-to-bottom, left-to-right order.
    """
    from .xy_cut import xy_cut, flatten_to_leaves

    import pdfplumber

    tables:   list = []
    warnings: list[str] = []

    # ── Step 1: load fitz tables BEFORE xy_cut ───────────────────────────────
    fitz_tables_all: list = []
    try:
        import fitz as _fitz
        _fdoc  = _fitz.open(pdf_path)
        _fpage = _fdoc[page_index]
        try:
            _tf = _fpage.find_tables()
            fitz_tables_all = _tf.tables if _tf else []
        except AttributeError:
            pass
        _fdoc.close()
    except Exception:
        pass

    # Separate full-width tables from narrow ones.
    # Full-width = spans > 65% of page width. These cross column boundaries
    # and must NOT be split by xy_cut. The 65% threshold is safe because no
    # real two-column layout has a column wider than 65% of the page.
    full_width_tables: list = []
    narrow_tables:     list = []
    for ft in fitz_tables_all:
        tb = tuple(ft.bbox)
        if page_w > 0 and (tb[2] - tb[0]) / page_w > 0.65:
            full_width_tables.append(ft)
        else:
            narrow_tables.append(ft)

    fw_bboxes = [tuple(ft.bbox) for ft in full_width_tables]

    # ── Step 2: build filtered blocks for xy_cut ─────────────────────────────
    # Remove blocks whose center falls inside a full-width table so xy_cut
    # does not try to split table content as column text.
    def _center_in_fw(block) -> bool:
        if block.get("type") != 0:
            return False
        bx0, by0, bx1, by1 = block["bbox"]
        cx, cy = (bx0 + bx1) / 2, (by0 + by1) / 2
        for tb in fw_bboxes:
            if tb[0] <= cx <= tb[2] and tb[1] <= cy <= tb[3]:
                return True
        return False

    blocks_for_cut = [b for b in fitz_blocks if not _center_in_fw(b)]

    # ── Step 3: xy_cut on filtered blocks ────────────────────────────────────
    tree    = xy_cut(blocks_for_cut, page_w, page_h)
    regions = flatten_to_leaves(tree)

    if len(regions) <= 1 and not full_width_tables:
        # No column split found and no full-width tables → treat as simple
        return _extract_pdfplumber(pdf_path, page_index, garbled_threshold)

    # all_items holds (y_top, x_left, markdown_text) for global Y+X sorting
    all_items: list[tuple[float, float, str]] = []
    page_hf:   list[str] = []

    # ── Step 4: extract full-width tables as complete units ──────────────────
    for ft in full_width_tables:
        raw = ft.extract()
        if not raw:
            continue
        raw = _prune_empty_columns(raw)
        if not _is_valid_table(raw):
            continue
        tables.append(raw)
        md_tbl = _table_to_markdown(raw)
        if md_tbl:
            tb = tuple(ft.bbox)
            all_items.append((tb[1], tb[0], md_tbl))

    # ── Step 5: extract per-region text + narrow tables ──────────────────────
    for region in regions:
        rx0, ry0, rx1, ry1 = region.clip_bbox

        region_table_bboxes: list = []
        region_table_items:  list[tuple[float, str]] = []

        for ft in narrow_tables:
            tb = tuple(ft.bbox)
            tcx = (tb[0] + tb[2]) / 2
            tcy = (tb[1] + tb[3]) / 2
            if rx0 <= tcx <= rx1 and ry0 <= tcy <= ry1:
                raw = ft.extract()
                if not raw:
                    continue
                raw = _prune_empty_columns(raw)
                if not _is_valid_table(raw):
                    continue
                tables.append(raw)
                md_tbl = _table_to_markdown(raw)
                if md_tbl:
                    region_table_bboxes.append(tb)
                    region_table_items.append((tb[1], md_tbl))

        # Pass fw_bboxes too so text spans inside full-width tables are excluded
        span_items = _extract_spans(
            fitz_blocks,
            region_table_bboxes + fw_bboxes,
            heading_map,
            clip_bbox=region.clip_bbox,
            page_height=page_h,
            hf_collector=page_hf,
        )

        region_all = region_table_items + span_items
        region_all.sort(key=lambda x: x[0])
        region_md = "\n\n".join(t for _, t in region_all if t.strip())
        if region_md.strip():
            # Sort key: (region y0, region x0) keeps left column before right
            # when both start at the same height
            all_items.append((region.y0, region.x0, region_md))

    # ── Step 6: assemble in reading order ────────────────────────────────────
    all_items.sort(key=lambda x: (x[0], x[1]))
    markdown = "\n\n".join(t for _, _, t in all_items if t.strip())

    # Plain text via pdfplumber (for .text field + garbled check)
    text_raw = ""
    try:
        with pdfplumber.open(pdf_path) as _pdf:
            _plumber_page = _pdf.pages[page_index]
            text_raw = _plumber_page.extract_text(x_tolerance=2, y_tolerance=3) or ""
            text_raw = _normalize_unicode(text_raw)
    except Exception as exc:
        warnings.append(f"pdfplumber text error: {exc}")

    non_printable = sum(1 for c in text_raw if ord(c) > 65533)
    garbled_ratio = non_printable / max(len(text_raw), 1)
    confidence    = max(0.0, 1.0 - garbled_ratio * 20)
    needs_llm     = garbled_ratio > garbled_threshold

    return ExtractionResult(
        text=text_raw,
        markdown=markdown or text_raw,
        tables=tables,
        confidence=confidence,
        warnings=warnings,
        needs_llm_fallback=needs_llm,
        approach="text",
        page_index=page_index,
        header_footer=page_hf,
    )


# ---------------------------------------------------------------------------
# pdfplumber path
# ---------------------------------------------------------------------------

def _extract_pdfplumber(
    pdf_path: str, page_index: int, garbled_threshold: float
) -> ExtractionResult:
    import pdfplumber

    tables: list = []
    warnings: list[str] = []

    # Step 1: load fitz page data up-front.
    # fitz is used for BOTH table detection AND span-level text extraction so
    # that both use the same coordinate system — no cross-library bbox mismatch.
    fitz_blocks:     list = []
    page_height:     float = 0.0
    fitz_raw_tables: list = []

    try:
        import fitz as _fitz
        _fdoc  = _fitz.open(pdf_path)
        _fpage = _fdoc[page_index]
        fitz_blocks = _fpage.get_text("dict").get("blocks", [])
        page_height = float(_fpage.rect.height)
        try:
            _tab_finder = _fpage.find_tables()
            fitz_raw_tables = _tab_finder.tables if _tab_finder else []
        except AttributeError:
            # find_tables() requires PyMuPDF >= 1.23 — fall through to pdfplumber
            log.debug("fitz.find_tables() unavailable on page %d — using pdfplumber", page_index)
            fitz_raw_tables = []
        _fdoc.close()
    except Exception as exc:
        log.debug("fitz open failed on page %d: %s", page_index, exc)
        warnings.append(f"fitz error: {exc}")

    # Step 1b: classify page layout (simple vs multi-column/panel).
    # If the page has clear column gaps, route to the multi-column path which
    # processes each column independently so left/right text never interleaves.
    if fitz_blocks and page_height > 0:
        try:
            from .page_classifier import classify_page as _classify_page
            import fitz as _fitz2
            _fdoc2  = _fitz2.open(pdf_path)
            _page2  = _fdoc2[page_index]
            _pw     = float(_page2.rect.width)
            _fdoc2.close()
            layout = _classify_page(fitz_blocks, _pw, page_height)
            if layout in ("multi_column", "panel"):
                log.debug("Page %d classified as %s — using multi-column path", page_index, layout)
                heading_map_early = _detect_headings(pdf_path, page_index)
                return _extract_multicolumn(
                    pdf_path, page_index,
                    fitz_blocks, _pw, page_height,
                    heading_map_early, garbled_threshold,
                )
        except Exception as exc:
            log.debug("Layout classifier failed on page %d: %s — using simple path", page_index, exc)

    # Step 2: build table items.
    # Prefer fitz tables (same coords as fitz_blocks). Fall back to pdfplumber
    # only when fitz find_tables() is unavailable.
    table_bboxes: list = []
    table_items:  list[tuple[float, str]] = []

    if fitz_raw_tables:
        for ft in fitz_raw_tables:
            raw = ft.extract()
            if not raw:
                continue
            raw = _prune_empty_columns(raw)
            if not _is_valid_table(raw):
                continue
            tables.append(raw)
            md_table = _table_to_markdown(raw)
            if md_table:
                bbox = tuple(ft.bbox)   # fitz Rect -> (x0, y0, x1, y1)
                table_bboxes.append(bbox)
                table_items.append((bbox[1], md_table))
    else:
        # Fallback: pdfplumber table detection when fitz tables unavailable
        try:
            with pdfplumber.open(pdf_path) as _pdf:
                _plumber_page = _pdf.pages[page_index]
                located = _plumber_page.find_tables(
                    table_settings=_TABLE_SETTINGS
                ).tables
                if not located:
                    _TEXT_SETTINGS = {
                        "vertical_strategy":    "text",
                        "horizontal_strategy":  "text",
                        "min_words_vertical":   3,
                        "min_words_horizontal": 1,
                    }
                    located_text = _plumber_page.find_tables(
                        table_settings=_TEXT_SETTINGS
                    ).tables
                    located = [t for t in located_text if _is_valid_table(t.extract() or [])]
                for t in located:
                    raw = t.extract() or []
                    raw = _prune_empty_columns(raw)
                    if not _is_valid_table(raw):
                        continue
                    tables.append(raw)
                    md_table = _table_to_markdown(raw)
                    if md_table:
                        bbox = t.bbox
                        table_bboxes.append(bbox)
                        table_items.append((bbox[1], md_table))
        except Exception as exc:
            log.debug("pdfplumber fallback tables failed on page %d: %s", page_index, exc)
            warnings.append(f"pdfplumber table fallback error: {exc}")

    # Step 3: plain text via pdfplumber (for .text field + garbled check)
    text_raw = ""
    try:
        with pdfplumber.open(pdf_path) as _pdf:
            _plumber_page = _pdf.pages[page_index]
            text_raw = _plumber_page.extract_text(x_tolerance=2, y_tolerance=3) or ""
            text_raw = _normalize_unicode(text_raw)
    except Exception as exc:
        log.debug("pdfplumber text extract failed on page %d: %s", page_index, exc)
        warnings.append(f"pdfplumber text error: {exc}")

    # Step 4: span-level markdown blocks (bold, italic, code, H/F)
    heading_map = _detect_headings(pdf_path, page_index)
    page_hf: list[str] = []
    span_items: list[tuple[float, str]] = []

    if fitz_blocks:
        try:
            span_items = _extract_spans(
                fitz_blocks, table_bboxes, heading_map,
                page_height=page_height, hf_collector=page_hf,
            )
        except Exception as exc:
            log.debug("_extract_spans failed on page %d: %s — using plain text", page_index, exc)
            for line in _merge_broken_lines(text_raw).splitlines():
                stripped = line.strip()
                if not stripped:
                    continue
                if stripped in heading_map:
                    span_items.append((0.0, f"{'#' * heading_map[stripped]} {stripped}"))
                else:
                    span_items.append((0.0, stripped))
    else:
        for line in _merge_broken_lines(text_raw).splitlines():
            stripped = line.strip()
            if not stripped:
                continue
            if stripped in heading_map:
                span_items.append((0.0, f"{'#' * heading_map[stripped]} {stripped}"))
            else:
                span_items.append((0.0, stripped))

    # Step 5: interleave tables and text blocks by vertical position
    all_items = table_items + span_items
    all_items.sort(key=lambda x: x[0])
    markdown = "\n\n".join(text for _, text in all_items if text.strip())

    non_printable = sum(1 for c in text_raw if ord(c) > 65533)
    garbled_ratio = non_printable / max(len(text_raw), 1)
    confidence = max(0.0, 1.0 - garbled_ratio * 20)
    needs_llm = garbled_ratio > garbled_threshold

    if needs_llm:
        warnings.append(f"garbled char ratio {garbled_ratio:.1%} exceeds threshold")

    return ExtractionResult(
        text=text_raw,
        markdown=markdown or text_raw,
        tables=tables,
        confidence=confidence,
        warnings=warnings,
        needs_llm_fallback=needs_llm,
        approach="text",
        page_index=page_index,
        header_footer=page_hf,
    )


# ---------------------------------------------------------------------------
# Table helpers
# ---------------------------------------------------------------------------

def _prune_empty_columns(table: list) -> list:
    """
    Remove columns that are mostly empty (< 30% of cells have content).

    The 30% threshold catches phantom decoration columns (e.g. an invisible left
    border that pdfplumber reads as an empty column) while keeping real sparse
    columns like 'Owner' in a roadmap table that only has a few filled cells.
    """
    if not table:
        return table
    col_count = max(len(row) for row in table)
    if col_count == 0:
        return table

    keep_cols = []
    for ci in range(col_count):
        cells = [row[ci] if ci < len(row) else None for row in table]
        non_empty = sum(1 for c in cells if c is not None and str(c).strip())
        if non_empty / max(len(cells), 1) >= 0.30:
            keep_cols.append(ci)

    if not keep_cols:
        return []
    pruned = [[(row[ci] if ci < len(row) else "") for ci in keep_cols] for row in table]
    # Drop rows where every cell is empty (spacer rows from pdfplumber)
    pruned = [row for row in pruned if any(str(cell or "").strip() for cell in row)]
    # Remove duplicate adjacent columns caused by merged cells (PDF artefact)
    return _collapse_merged_cell_columns(pruned)


def _collapse_merged_cell_columns(table: list) -> list:
    """
    Remove a column when it is a left-duplicate of the column next to it.

    When a PDF table cell spans multiple columns, pdfplumber copies the cell
    text into every spanned column.  This leaves identical adjacent columns
    that add no information — strip the left copy.
    """
    if not table or not table[0] or len(table[0]) < 2:
        return table
    col_count = len(table[0])
    drop: set[int] = set()
    for ci in range(col_count - 1):
        col_a = [str(row[ci] if ci < len(row) else "").strip() for row in table]
        col_b = [str(row[ci + 1] if ci + 1 < len(row) else "").strip() for row in table]
        # Count positions where BOTH cells are non-empty AND identical
        matches = sum(1 for a, b in zip(col_a, col_b) if a and a == b)
        if matches / max(len(table), 1) >= 0.5:
            drop.add(ci)
    if not drop:
        return table
    return [
        [cell for ci, cell in enumerate(row) if ci not in drop]
        for row in table
    ]


def _is_valid_table(table: list) -> bool:
    """
    Return True only if this table looks like real tabular data.

    Rejects:
    - Empty tables
    - Single-column tables with fewer than 3 rows
    - Tables where more than 60% of DATA cells are empty

    The 60% threshold is applied to DATA rows only (rows after any leading
    header rows).  A spanning header row like [ "ESE", "", "CT", "" ] is
    mostly empty by design and must not count against the threshold.

    A row is classified as a header row candidate when > 40% of its non-empty
    cells contain non-numeric content (strings, not scores).  Up to 2
    consecutive leading rows are treated this way.
    """
    if not table:
        return False
    col_count = max((len(row) for row in table), default=0)
    if col_count == 0:
        return False
    if col_count < 2 and len(table) < 3:
        return False

    # Identify leading header rows (up to 2)
    header_count = 0
    for row in table[:2]:
        non_empty = [str(c).strip() for c in row if str(c or "").strip()]
        if not non_empty:
            header_count += 1
            continue
        non_numeric = sum(
            1 for c in non_empty
            if not c.replace(".", "").replace("-", "").replace("/", "").isdigit()
        )
        if non_numeric / len(non_empty) > 0.40:
            header_count += 1
        else:
            break  # data row found — stop counting headers

    data_rows = table[header_count:] if header_count < len(table) else table
    if not data_rows:
        return False

    total = sum(len(row) for row in data_rows)
    empty = sum(1 for row in data_rows for cell in row if not str(cell or "").strip())
    if total > 0 and empty / total > 0.60:
        return False
    return True


def _merge_spanning_header(table: list) -> list:
    """
    Detect and collapse a two-tier spanning header into one merged header row.

    Many professional PDFs use a two-row header where row 0 holds group labels
    that span several sub-columns, and row 1 holds the sub-column names:

      Row 0:  [ "",      "",       "",        "ESE",  "",     "CT",   ""    ]
      Row 1:  [ "S.No.", "Code",   "Subject", "MAX",  "OBT",  "MAX",  "OBT" ]

    This is merged into a single header row:
      [ "S.No.", "Code", "Subject", "ESE MAX", "ESE OBT", "CT MAX", "CT OBT" ]

    Detection rule (fires only when the pattern is unambiguous):
    - Table has at least 3 rows (header + header + at least 1 data row)
    - Row 0's filled-cell count is > 0 but <= 60% of row 1's filled-cell count
      (row 0 is "sparse" relative to row 1 — group labels only)
    - Every non-empty cell in row 0 sits at a column position where row 1 is
      also non-empty (i.e. the label aligns with a sub-column)

    If the rule does not fire, the table is returned unchanged.
    """
    if len(table) < 3:
        return table

    r0 = [str(c or "").strip() for c in table[0]]
    r1 = [str(c or "").strip() for c in table[1]]

    # Pad to same length
    n = max(len(r0), len(r1))
    r0 = r0 + [""] * (n - len(r0))
    r1 = r1 + [""] * (n - len(r1))

    filled_r0 = sum(1 for c in r0 if c)
    filled_r1 = sum(1 for c in r1 if c)

    # Guard: row 0 must be non-trivially sparse relative to row 1
    if filled_r0 == 0 or filled_r1 == 0:
        return table
    if filled_r0 > filled_r1 * 0.60:
        return table  # row 0 is as full as row 1 — not a spanning header

    # Build merged header: forward-fill row 0 group labels into sub-columns
    merged: list[str] = []
    current_label = ""
    for c0, c1 in zip(r0, r1):
        if c0:
            current_label = c0
        if c1:
            merged.append(f"{current_label} {c1}".strip() if current_label else c1)
        elif current_label and not c1:
            merged.append(current_label)
        else:
            merged.append("")

    return [merged] + list(table[2:])


def _table_to_markdown(table: list) -> str:
    if not table or not table[0]:
        return ""

    # Reconstruct two-tier spanning headers before formatting
    table = _merge_spanning_header(table)
    if not table or not table[0]:
        return ""

    def _clean_cell(cell) -> str:
        if cell is None:
            return ""
        # Join multi-line cell content into a single line
        return " ".join(str(cell).split())

    col_count = max(len(row) for row in table)
    rows = [
        [_clean_cell(cell) for cell in row]
        + [""] * (col_count - len(row))
        for row in table
    ]

    header = rows[0]
    lines = [
        "| " + " | ".join(header) + " |",
        "| " + " | ".join(["---"] * col_count) + " |",
    ]
    for row in rows[1:]:
        lines.append("| " + " | ".join(row) + " |")
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# Line-merge helper
# ---------------------------------------------------------------------------

def _merge_broken_lines(text: str) -> str:
    """
    Re-join lines that are PDF visual line-wraps rather than true paragraph breaks.

    A line is merged onto the previous one when:
    - The previous line does not end with sentence-terminal punctuation (. ! ? : ;)
    - The previous line is not a structural element (heading, table row, list item)
    - The current line starts with a lowercase letter (strong continuation signal)
    - Neither line is blank
    """
    if not text:
        return text

    TERMINALS = frozenset(".!?:;")
    lines = text.splitlines()
    result: list[str] = []

    for line in lines:
        if not result:
            result.append(line)
            continue

        prev = result[-1]

        # Blank line always starts a new paragraph
        if not prev.strip() or not line.strip():
            result.append(line)
            continue

        ps = prev.rstrip()

        # Structural boundary: heading, table row, or list item
        if (ps.lstrip().startswith("#")
                or ps.endswith("|")
                or ps.lstrip().startswith(("-", "*", "+"))):
            result.append(line)
            continue

        # Previous line ends with terminal punctuation -> new sentence
        if ps and ps[-1] in TERMINALS:
            result.append(line)
            continue

        # Current line starts lowercase -> continuation, merge
        cs = line.lstrip()
        if cs and cs[0].islower():
            result[-1] = ps + " " + cs
        else:
            result.append(line)

    return "\n".join(result)


# ---------------------------------------------------------------------------
# Heading detection via pymupdf font sizes
# ---------------------------------------------------------------------------

def _detect_headings(pdf_path: str, page_index: int) -> dict[str, int]:
    """Return {line_text: heading_level} based on font-size relative to body."""
    try:
        import fitz
    except ImportError:
        return {}

    try:
        doc = fitz.open(pdf_path)
        page = doc[page_index]
        blocks = page.get_text("dict").get("blocks", [])
        doc.close()
    except Exception:
        return {}

    sizes: list[float] = []
    for block in blocks:
        if block.get("type") != 0:
            continue
        for line in block.get("lines", []):
            for span in line.get("spans", []):
                sz = span.get("size", 12)
                if sz > 0:
                    sizes.append(sz)

    if not sizes:
        return {}

    sizes_sorted = sorted(sizes)
    body_size = sizes_sorted[len(sizes_sorted) // 2]  # median

    headings: dict[str, int] = {}
    for block in blocks:
        if block.get("type") != 0:
            continue
        for line in block.get("lines", []):
            spans = line.get("spans", [])
            line_text = "".join(s.get("text", "") for s in spans).strip()
            if not line_text:
                continue
            # Long text is never a heading — real headings are short phrases
            if len(line_text) > 120:
                continue
            avg_size = (
                sum(s.get("size", 12) for s in spans) / len(spans) if spans else 12
            )
            if avg_size >= body_size + 6:
                headings[line_text] = 1
            elif avg_size >= body_size + 3:
                headings[line_text] = 2
            elif avg_size >= body_size + 2:
                headings[line_text] = 3

    return headings


# ---------------------------------------------------------------------------
# Mixed-page extraction (region-level: text + table + image OCR)
# ---------------------------------------------------------------------------

def extract_mixed_page(
    pdf_path: str,
    page_index: int,
    config: dict,
    ocr_lang: str = "eng",
    ocr_dpi: int = 300,
    ocr_min_conf: int = 60,
) -> ExtractionResult:
    """
    Region-aware extraction for pages that have a text layer AND embedded images.

    Per region (in reading order):
      "table"  -> pdfplumber crop + extract_tables -> markdown table
      "text"   -> pdfplumber crop + extract_text   -> line merge -> heading promotion
      "image"  -> extract_region_ocr               -> plain text appended

    Falls back to extract_page_text() if region analysis raises.
    """
    from .region_analyzer import analyze_page_regions
    from .ocr_extractor import extract_region_ocr

    routing = config.get("routing", {})
    garbled_threshold = routing.get("garbled_char_ratio", 0.05)

    warnings: list[str] = []
    tables: list = []
    markdown_parts: list[str] = []
    all_text_parts: list[str] = []

    # Step 1: analyze page regions
    try:
        regions = analyze_page_regions(pdf_path, page_index, config)
    except Exception as exc:
        log.warning(
            "Region analysis failed on page %d of %s: %s — falling back to full-page text",
            page_index, pdf_path, exc,
        )
        result = extract_page_text(pdf_path, page_index, config)
        result.warnings.append(f"region analysis error: {exc}")
        return result

    if not regions:
        return ExtractionResult(
            text="",
            markdown="",
            confidence=0.5,
            warnings=["no regions detected — page may be blank or vector-only"],
            approach="mixed",
            page_index=page_index,
        )

    # Step 2: heading map + fitz blocks (loaded once for all regions)
    heading_map  = _detect_headings(pdf_path, page_index)
    fitz_blocks: list = []
    page_height  = 0.0
    page_hf:  list[str] = []
    try:
        import fitz
        _fitz_doc   = fitz.open(pdf_path)
        _fitz_page  = _fitz_doc[page_index]
        fitz_blocks = _fitz_page.get_text("dict").get("blocks", [])
        page_height = float(_fitz_page.rect.height)
        _fitz_doc.close()
    except Exception as exc:
        log.debug("fitz block load failed on page %d: %s", page_index, exc)

    # Step 3: open pdfplumber once for all text / table crops
    import pdfplumber  # type: ignore

    plumber_pdf = None
    plumber_page = None
    try:
        plumber_pdf = pdfplumber.open(pdf_path)
        plumber_page = plumber_pdf.pages[page_index]
    except Exception as exc:
        log.warning("pdfplumber open failed on page %d of %s: %s", page_index, pdf_path, exc)
        warnings.append(f"pdfplumber open error: {exc}")

    # Collect table bboxes up-front so _extract_spans can exclude them
    table_bboxes = [r.bbox for r in regions if r.region_type == "table"]

    try:
        # Step 4: process each region
        for region in regions:
            rtype = region.region_type
            bbox  = region.bbox

            # TABLE
            if rtype == "table":
                if plumber_page is None:
                    continue
                try:
                    cropped    = plumber_page.crop(bbox)
                    raw_tables = cropped.extract_tables(_TABLE_SETTINGS) or []
                    for tbl in raw_tables:
                        if not tbl:
                            continue
                        tbl = _prune_empty_columns(tbl)
                        if not _is_valid_table(tbl):
                            continue
                        tables.append(tbl)
                        md_tbl = _table_to_markdown(tbl)
                        if md_tbl:
                            markdown_parts.append(md_tbl)
                            # Plain-text version: flatten cells
                            all_text_parts.append(
                                " ".join(
                                    str(cell)
                                    for row in tbl
                                    for cell in row
                                    if cell is not None
                                )
                            )
                except Exception as exc:
                    log.debug("Table crop failed at %s on page %d: %s", bbox, page_index, exc)
                    warnings.append(f"table crop error: {exc}")

            # TEXT
            elif rtype == "text":
                if plumber_page is None:
                    continue
                try:
                    # Plain text -> all_text_parts (used for plaintext output)
                    cropped  = plumber_page.crop(bbox)
                    raw_text = cropped.extract_text(x_tolerance=2, y_tolerance=3) or ""
                    raw_text = _normalize_unicode(raw_text)
                    if raw_text.strip():
                        all_text_parts.append(raw_text)

                    # Rich markdown -> _extract_spans with clip to this region
                    if fitz_blocks:
                        span_items = _extract_spans(
                            fitz_blocks, table_bboxes, heading_map,
                            clip_bbox=bbox,
                            page_height=page_height,
                            hf_collector=page_hf,
                        )
                        spans_md = "\n\n".join(t for _, t in span_items if t.strip())
                        if spans_md.strip():
                            markdown_parts.append(spans_md)
                    else:
                        # fitz unavailable — fallback to plain merged text
                        merged = _merge_broken_lines(raw_text)
                        for line in merged.splitlines():
                            stripped = line.strip()
                            if not stripped:
                                continue
                            if stripped in heading_map:
                                level = heading_map[stripped]
                                markdown_parts.append(f"{'#' * level} {stripped}")
                            else:
                                markdown_parts.append(stripped)
                except Exception as exc:
                    log.debug("Text crop failed at %s on page %d: %s", bbox, page_index, exc)
                    warnings.append(f"text crop error: {exc}")

            # IMAGE (OCR)
            elif rtype == "image":
                try:
                    ocr_text = extract_region_ocr(
                        pdf_path, page_index, bbox,
                        lang=ocr_lang,
                        dpi=ocr_dpi,
                        min_confidence=ocr_min_conf,
                    )
                    if ocr_text.strip():
                        markdown_parts.append(ocr_text.strip())
                        all_text_parts.append(ocr_text)
                except Exception as exc:
                    log.debug("Image OCR failed at %s on page %d: %s", bbox, page_index, exc)
                    warnings.append(f"image OCR error: {exc}")

    finally:
        if plumber_pdf is not None:
            try:
                plumber_pdf.close()
            except Exception:
                pass

    # Step 5: assemble result
    combined_text = "\n\n".join(p for p in all_text_parts if p)
    markdown = "\n\n".join(p for p in markdown_parts if p)

    non_printable = sum(1 for c in combined_text if ord(c) > 65533)
    garbled_ratio = non_printable / max(len(combined_text), 1)
    confidence = max(0.0, 1.0 - garbled_ratio * 20)
    needs_llm = garbled_ratio > garbled_threshold

    if needs_llm:
        warnings.append(f"garbled char ratio {garbled_ratio:.1%} exceeds threshold")

    n_text  = sum(1 for r in regions if r.region_type == "text")
    n_table = sum(1 for r in regions if r.region_type == "table")
    n_image = sum(1 for r in regions if r.region_type == "image")
    log.debug(
        "Page %d mixed regions: text=%d table=%d image=%d",
        page_index, n_text, n_table, n_image,
    )

    return ExtractionResult(
        text=combined_text,
        markdown=markdown or combined_text,
        tables=tables,
        confidence=confidence,
        warnings=warnings,
        needs_llm_fallback=needs_llm,
        approach="mixed",
        page_index=page_index,
        header_footer=page_hf,
    )


# ---------------------------------------------------------------------------
# pymupdf fallback
# ---------------------------------------------------------------------------

def _extract_pymupdf(pdf_path: str, page_index: int) -> ExtractionResult:
    try:
        import fitz
        doc = fitz.open(pdf_path)
        page = doc[page_index]
        text = page.get_text("text")
        doc.close()
        return ExtractionResult(
            text=text,
            markdown=text,
            confidence=0.7,
            approach="text",
            page_index=page_index,
        )
    except Exception as exc:
        return ExtractionResult(
            text="",
            markdown="",
            confidence=0.0,
            warnings=[f"pymupdf error: {exc}"],
            approach="text",
            page_index=page_index,
        )
