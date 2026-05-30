"""
Main orchestrator for a single PDF file.

Flow per PDF:
  open → count pages → for each page:
      classify (router) → extract (text / ocr / llm) → collect
  → build markdown + plaintext → write outputs → return summary dict
"""
from __future__ import annotations
import logging
import tempfile
import time
from pathlib import Path

from .router import classify_page
from .text_extractor import ExtractionResult, extract_page_text
from .ocr_extractor import extract_page_ocr
from .llm_extractor import get_provider
from .markdown_builder import build_markdown, build_plaintext
from .token_counter import count_output_tokens, llm_input_token_estimate

log = logging.getLogger(__name__)

_DIVIDER = "-" * 51


def process_pdf(
    pdf_path: str,
    output_dir: str,
    config: dict,
    opts=None,
    force: bool = False,
) -> dict:
    """
    Process a single PDF end-to-end.

    Args:
        pdf_path:   absolute path to the input PDF
        output_dir: directory where .md and .txt are written
        config:     dict from load_config() — routing thresholds, LLM toggle, etc.
        opts:       RunOptions from docextract (OCR lang/confidence/enabled)
        force:      re-process even if outputs already exist

    Returns a summary dict with keys:
        source, status, error, pages, approaches, input_tokens, output_tokens,
        outputs, time_s
    """
    stem     = Path(pdf_path).stem
    out_base = Path(output_dir)
    md_dir   = out_base / "md"
    txt_dir  = out_base / "txt"
    md_dir.mkdir(parents=True, exist_ok=True)
    txt_dir.mkdir(parents=True, exist_ok=True)

    def _resolve(folder: Path, name: str, ext: str) -> Path:
        """
        force=True  → always write to folder/name.ext (overwrite).
        force=False → use folder/name.ext if free, else folder/name_2.ext, etc.
        """
        base = folder / f"{name}{ext}"
        if force or not base.exists():
            return base
        n = 2
        while True:
            c = folder / f"{name}_{n}{ext}"
            if not c.exists():
                return c
            n += 1

    md_path  = _resolve(md_dir,  stem, ".md")
    txt_path = _resolve(txt_dir, stem, ".txt")

    result: dict = {
        "source": pdf_path,
        "status": "ok",
        "error": None,
        "pages": 0,
        "approaches": {"text": 0, "ocr": 0, "mixed": 0, "llm": 0, "error": 0},
        "input_tokens": 0,
        "output_tokens": 0,
        "outputs": [],
        "time_s": 0.0,
    }

    # --- resolve OCR and LLM settings ---
    routing_cfg = config.get("routing", {})
    ocr_dpi = routing_cfg.get("ocr_dpi", 300)

    if opts is not None:
        ocr_lang = getattr(opts, "ocr_lang", routing_cfg.get("language", "eng"))
        ocr_min_conf = getattr(opts, "ocr_min_confidence", routing_cfg.get("ocr_min_confidence", 60))
        ocr_enabled = getattr(opts, "ocr_enabled", True)
        formats = getattr(opts, "formats", ["md", "txt"])
    else:
        ocr_lang = routing_cfg.get("language", "eng")
        ocr_min_conf = routing_cfg.get("ocr_min_confidence", 60)
        ocr_enabled = True
        formats = ["md", "txt"]

    llm_cfg = config.get("llm", {})
    llm_enabled = llm_cfg.get("enabled", False)
    llm_provider_name = llm_cfg.get("provider", "none") if llm_enabled else "none"
    llm_provider = get_provider(llm_provider_name)
    llm_max_pages = llm_cfg.get("max_pages_per_pdf", 50)

    output_cfg = config.get("output", {})
    include_separators = output_cfg.get("include_page_separators", True)
    include_comments = output_cfg.get("include_metadata_comments", True)

    # --- open PDF and check for encryption ---
    try:
        import fitz
        doc = fitz.open(pdf_path)
    except Exception as exc:
        result["status"] = "failed"
        result["error"] = f"Cannot open PDF: {exc}"
        return result

    if doc.is_encrypted:
        doc.close()
        result["status"] = "skipped"
        result["error"] = "PDF is encrypted — cannot extract without password"
        return result

    n_pages = len(doc)
    doc.close()
    result["pages"] = n_pages

    # --- terminal header ---
    page_label = f"{n_pages} page{'s' if n_pages != 1 else ''}"
    print(f"\n{_DIVIDER}")
    print(f" [PDF]  {Path(pdf_path).name}   ({page_label})")
    print(_DIVIDER)

    # --- per-page extraction ---
    t_start = time.monotonic()
    page_results: list[ExtractionResult] = []
    n_llm_pages = 0
    n_width = len(str(n_pages))  # digit width for aligned page numbers

    for page_idx in range(n_pages):
        try:
            decision = classify_page(pdf_path, page_idx, config)
        except Exception as exc:
            log.warning("Router error on page %d of %s: %s", page_idx, pdf_path, exc)

            class _FallbackDecision:
                approach = "text"
                needs_llm_fallback = False

            decision = _FallbackDecision()

        try:
            # n_images from router metadata; guard for _FallbackDecision (no .metadata)
            n_images = (
                decision.metadata.get("n_images", 0)
                if hasattr(decision, "metadata") else 0
            )

            if decision.approach == "ocr" and ocr_enabled:
                # Case A: fully scanned page — no text layer at all
                page_result = extract_page_ocr(
                    pdf_path, page_idx,
                    lang=ocr_lang,
                    dpi=ocr_dpi,
                    min_confidence=ocr_min_conf,
                )
            elif n_images > 0 and ocr_enabled:
                # Case B: mixed page — text layer present + embedded images
                from .text_extractor import extract_mixed_page
                page_result = extract_mixed_page(
                    pdf_path, page_idx, config,
                    ocr_lang=ocr_lang,
                    ocr_dpi=ocr_dpi,
                    ocr_min_conf=ocr_min_conf,
                )
            else:
                # Case C: clean text page — no images, fast path
                page_result = extract_page_text(pdf_path, page_idx, config)

            # LLM fallback for flagged pages (safety-capped)
            if (
                page_result.needs_llm_fallback
                and llm_enabled
                and n_llm_pages < llm_max_pages
            ):
                n_llm_pages += 1
                png_bytes = _render_page_png(pdf_path, page_idx, ocr_dpi)
                if png_bytes:
                    with tempfile.TemporaryDirectory() as tmp:
                        img_path = Path(tmp) / f"page_{page_idx}.png"
                        img_path.write_bytes(png_bytes)
                        llm_out = llm_provider.extract_from_page_image(
                            img_path,
                            existing_text=page_result.text,
                        )
                    if llm_out.markdown:
                        page_result.markdown = llm_out.markdown
                        page_result.text = llm_out.markdown
                        page_result.approach = "llm"
                        result["input_tokens"] += llm_out.input_tokens
                        result["output_tokens"] += llm_out.output_tokens

        except Exception as exc:
            log.warning("Extraction failed on page %d of %s: %s", page_idx, pdf_path, exc)
            page_result = ExtractionResult(
                text="",
                markdown="",
                confidence=0.0,
                warnings=[str(exc)],
                approach="error",
                page_index=page_idx,
            )

        approach_key = page_result.approach if page_result.approach in result["approaches"] else "error"
        result["approaches"][approach_key] = result["approaches"].get(approach_key, 0) + 1
        page_results.append(page_result)

        # --- per-page terminal log ---
        if page_result.approach == "ocr":
            approach_label = "Approach 2  (OCR)  "
        elif page_result.approach == "mixed":
            approach_label = "Mixed  (text+OCR)  "
        elif page_result.approach == "llm":
            approach_label = "Approach 3  (LLM)  "
        else:
            approach_label = "Approach 1  (text) "
        print(
            f"  Page {page_idx + 1:>{n_width}} / {n_pages}"
            f"  |{approach_label}"
            f"  |conf: {page_result.confidence:.2f}"
        )

    # --- stitch tables that span page boundaries ---
    page_results = _stitch_cross_page_tables(page_results)

    # --- cross-page repeated header/footer detection ---
    # Lines that appear on >= 50% of pages (or >= 3 pages) are treated as
    # headers/footers even when they sit outside the top/bottom 5% zone.
    # This catches repeating section labels, "Prepared by..." lines, etc.
    repeated_hf = _detect_repeated_hf(page_results)
    if repeated_hf:
        for pr in page_results:
            if not pr.markdown:
                continue
            clean_lines = []
            for ln in pr.markdown.splitlines():
                stripped = ln.strip()
                if stripped and stripped in repeated_hf:
                    continue
                clean_lines.append(ln)
            pr.markdown = "\n".join(clean_lines)
            # Also strip from plain text
            if pr.text:
                pr.text = "\n".join(
                    ln for ln in pr.text.splitlines()
                    if ln.strip() not in repeated_hf
                )

    # --- collect unique header/footer texts across all pages ---
    seen_hf: set[str] = set()
    hf_lines: list[str] = []
    # Merge spatial H/F (from extraction) with semantic H/F (from repetition)
    for hf_text in repeated_hf:
        if hf_text and hf_text not in seen_hf:
            seen_hf.add(hf_text)
            hf_lines.append(hf_text)
    for page_result in page_results:
        for hf_text in getattr(page_result, "header_footer", []):
            if hf_text and hf_text not in seen_hf:
                seen_hf.add(hf_text)
                hf_lines.append(hf_text)

    # --- build final documents ---
    filename = Path(pdf_path).name
    md_content = build_markdown(
        filename, page_results,
        include_page_separators=include_separators,
        include_metadata_comments=include_comments,
        header_footer_section=hf_lines if hf_lines else None,
    )
    txt_content = build_plaintext(page_results)

    # Token tallying
    result["output_tokens"] += count_output_tokens(page_results)
    if llm_enabled:
        result["input_tokens"] += llm_input_token_estimate(n_llm_pages)

    # --- write outputs ---
    write_md = "md" in formats
    write_txt = "txt" in formats

    if write_md:
        md_path.write_text(md_content, encoding="utf-8", newline="\n")
        result["outputs"].append(str(md_path))

    if write_txt:
        txt_path.write_text(txt_content, encoding="utf-8", newline="\n")
        result["outputs"].append(str(txt_path))

    result["time_s"] = round(time.monotonic() - t_start, 2)

    # --- terminal footer ---
    approach_parts = [f"{k}: {v}" for k, v in result["approaches"].items() if v > 0]
    print(f"  OK  {' | '.join(approach_parts)}  | time: {result['time_s']}s")
    for out in result["outputs"]:
        print(f"  OK{out}")
    print(_DIVIDER)

    return result


def _stitch_cross_page_tables(pages: list) -> list:
    """
    Merge table content that spans a page boundary.

    Strategy: if page N ends with a table separator row (|---|) AND page N+1
    starts with a table data row (|...|), move those data rows into page N.
    After moving rows, if the last moved row is itself incomplete (cell text
    wraps to the next line), gather the continuation lines and complete it.
    """
    for i in range(len(pages) - 1):
        md_curr = pages[i].markdown or ""
        md_next = pages[i + 1].markdown or ""

        curr_lines = [ln for ln in md_curr.rstrip().splitlines() if ln.strip()]
        next_lines = [ln for ln in md_next.lstrip().splitlines() if ln.strip()]

        if not curr_lines or not next_lines:
            continue

        last_line  = curr_lines[-1]
        first_line = next_lines[0]

        # Only stitch when page N ends with a table separator and page N+1
        # starts with a table row.
        last_is_separator = (
            last_line.startswith("|")
            and all(c in "| -:" for c in last_line)
        )
        if not (last_is_separator and first_line.startswith("|")):
            continue

        # Collect leading table / cell-continuation content from page N+1.
        # A "table block" is the run of lines that belong to the cross-page
        # table.  Lines that start with | are row boundaries; lines that do not
        # start with | are cell continuations of the preceding row.
        transferred: list[str] = []  # lines to move into page N
        rest_start  = len(next_lines)

        j = 0
        while j < len(next_lines):
            ln = next_lines[j]
            stripped = ln.strip()

            # A separator row mid-stream is a fitz artefact (re-emitted table
            # header on page N+1) — skip it silently and keep collecting.
            if stripped.startswith("|") and all(c in "| -:" for c in stripped):
                j += 1
                continue

            if stripped.startswith("|"):
                # New table row — always collect
                transferred.append(ln)
                j += 1
                # If this row is incomplete, collect its continuation lines too
                if not stripped.endswith("|"):
                    while j < len(next_lines):
                        cont = next_lines[j].strip()
                        if cont.startswith("|"):
                            break  # next row starts here
                        transferred.append(next_lines[j])
                        j += 1
                        if cont.endswith("|"):
                            break  # cell is complete
            else:
                # Unexpected non-table line — stop
                rest_start = j
                break
        else:
            rest_start = len(next_lines)

        if not transferred:
            continue

        if rest_start == len(next_lines):
            rest_start = j

        pages[i].markdown     = md_curr.rstrip() + "\n" + "\n".join(transferred)
        pages[i + 1].markdown = "\n".join(next_lines[rest_start:])

    return pages


def _detect_repeated_hf(
    pages: list,
    min_count: int = 3,
    min_pages_pct: float = 0.5,
) -> set:
    """
    Return a set of text lines that appear verbatim on >= threshold pages.

    These are cross-page headers/footers that the spatial 5% rule misses
    (e.g. "Prepared by Zoe Walters" sitting in the middle of the page,
    or a section label repeated on every page of a multi-page report).

    threshold = max(min_count, ceil(n_pages * min_pages_pct))

    Only lines longer than 3 characters are considered (skip page numbers
    like "1", "2", etc. that are legitimately different content).
    """
    from collections import Counter

    n = len(pages)
    if n < 2:
        return set()

    threshold = max(min_count, int(n * min_pages_pct))

    counter: Counter = Counter()
    for pr in pages:
        if not pr.text:
            continue
        seen_this_page: set[str] = set()
        for ln in pr.text.splitlines():
            stripped = ln.strip()
            # Skip short strings (page numbers, single words) and table rows
            if len(stripped) <= 3 or stripped.startswith("|"):
                continue
            if stripped not in seen_this_page:
                counter[stripped] += 1
                seen_this_page.add(stripped)

    return {line for line, count in counter.items() if count >= threshold}


def _render_page_png(pdf_path: str, page_index: int, dpi: int) -> bytes | None:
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
        log.debug("Render failed: %s", exc)
        return None
