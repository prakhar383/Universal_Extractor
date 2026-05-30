"""Orchestrate batch extraction: discover inputs, process each file, write outputs, report."""
from __future__ import annotations
import logging
import re
import urllib.request
import urllib.error
from concurrent.futures import ProcessPoolExecutor, as_completed
from pathlib import Path

from .config import RunOptions

log = logging.getLogger(__name__)

_DIVIDER = "-" * 51


def _collect_inputs(opts: RunOptions) -> list[tuple[str, str]]:
    """Return list of (file_path, kind) where kind is 'docx', 'doc', or 'pdf'."""
    pattern = "**/*.docx" if opts.recursive else "*.docx"
    doc_pattern = "**/*.doc" if opts.recursive else "*.doc"
    pdf_pattern = "**/*.pdf" if opts.recursive else "*.pdf"
    inputs = []
    base = Path(opts.input_dir)
    for p in sorted(base.glob(pattern)):
        inputs.append((str(p), "docx"))
    for p in sorted(base.glob(doc_pattern)):
        # avoid picking up .docx with *.doc glob on some systems
        if p.suffix.lower() == ".doc":
            inputs.append((str(p), "doc"))
    for p in sorted(base.glob(pdf_pattern)):
        inputs.append((str(p), "pdf"))
    return inputs


def _collect_gdocs(opts: RunOptions) -> list[str]:
    if not opts.gdocs_ids_file:
        return []
    try:
        with open(opts.gdocs_ids_file) as f:
            return [line.strip() for line in f if line.strip()]
    except OSError as exc:
        log.error("Cannot read gdocs IDs file: %s", exc)
        return []


def _unique_file_path(folder: Path, stem: str, suffix: str) -> Path:
    """
    Return folder/stem.suffix when it does not exist.
    When the file already exists, return folder/stem_2.suffix,
    folder/stem_3.suffix, etc.  Never overwrites an existing file.
    """
    candidate = folder / f"{stem}{suffix}"
    if not candidate.exists():
        return candidate
    n = 2
    while True:
        candidate = folder / f"{stem}_{n}{suffix}"
        if not candidate.exists():
            return candidate
        n += 1


def _output_dirs(base: Path) -> tuple[Path, Path]:
    """Return (md_dir, txt_dir) and create them if they don't exist."""
    md_dir  = base / "md"
    txt_dir = base / "txt"
    md_dir.mkdir(parents=True, exist_ok=True)
    txt_dir.mkdir(parents=True, exist_ok=True)
    return md_dir, txt_dir


def _process_one(file_path: str, kind: str, opts: RunOptions) -> dict:
    """Process a single file. Returns a result dict for the summary report."""
    from .extractors.docx_extractor import DocxExtractor
    from .extractors.doc_converter import convert_doc_to_docx, libreoffice_available
    from .processing import run_pipeline
    from .renderers.markdown_renderer import MarkdownRenderer
    from .renderers.text_renderer import TextRenderer

    result = {
        "source": file_path,
        "kind": kind,
        "status": "ok",
        "error": None,
        "element_counts": {},
        "outputs": [],
    }

    try:
        # PDF files are handled by the dedicated pdf_extractor module
        if kind == "pdf":
            from pdf_extractor.pipeline import process_pdf
            from pdf_extractor.utils import load_config as load_pdf_config

            pdf_config = load_pdf_config()
            # Pass the base output_dir; process_pdf creates md/ and txt/ internally
            pdf_result = process_pdf(str(file_path), opts.output_dir, pdf_config, opts)
            result["status"] = pdf_result.get("status", "ok")
            result["error"] = pdf_result.get("error")
            result["outputs"] = pdf_result.get("outputs", [])
            result["element_counts"] = pdf_result.get("approaches", {})
            return result

        # Terminal header for Word documents
        kind_label = "DOC " if kind == "doc" else "DOCX"
        print(f"\n{_DIVIDER}")
        print(f" [{kind_label}]  {Path(file_path).name}")
        print(_DIVIDER)

        actual_path = file_path
        if kind == "doc":
            if not libreoffice_available():
                result["status"] = "skipped"
                result["error"] = "LibreOffice not available for .doc conversion"
                return result
            converted = convert_doc_to_docx(file_path)
            if converted is None:
                result["status"] = "failed"
                result["error"] = "LibreOffice conversion failed"
                return result
            actual_path = converted

        extractor = DocxExtractor(opts)
        doc = extractor.extract(actual_path)
        doc.blocks = run_pipeline(doc.blocks, opts)

        # Count element types
        from .model.elements import Heading, Paragraph, ListItem, Table, WordArt
        counts: dict[str, int] = {}
        for b in doc.blocks:
            name = type(b).__name__
            counts[name] = counts.get(name, 0) + 1
        result["element_counts"] = counts

        # Print element-type breakdown
        count_parts = [f"{name} ×{n}" for name, n in counts.items()]
        print(f"  {'  |'.join(count_parts)}" if count_parts else "  (no blocks extracted)")
        if getattr(opts, "ocr_enabled", False) and counts.get("ImageBlock", 0) > 0:
            print(f"  ImageBlock ×{counts['ImageBlock']}  (OCR applied)")

        stem = Path(file_path).stem
        md_dir, txt_dir = _output_dirs(Path(opts.output_dir))
        safe_stem = "".join(c for c in stem if c.isalnum() or c in "._- ()").strip() or "extracted_document"

        if "md" in opts.formats:
            md_path = _unique_file_path(md_dir, safe_stem, ".md")
            md_path.write_text(MarkdownRenderer().render(doc), encoding="utf-8", newline="\n")
            result["outputs"].append(str(md_path))

        if "txt" in opts.formats:
            txt_path = _unique_file_path(txt_dir, safe_stem, ".txt")
            txt_path.write_text(TextRenderer().render(doc), encoding="utf-8", newline="\n")
            result["outputs"].append(str(txt_path))

        # Print output paths and close divider
        for out_path in result["outputs"]:
            print(f"  OK{out_path}")
        print(_DIVIDER)

    except Exception as exc:
        log.exception("Failed processing %s", file_path)
        result["status"] = "failed"
        result["error"] = str(exc)
        # Close the divider even on error so the terminal stays tidy
        if kind != "pdf":
            print(f"  ERR{exc}")
            print(_DIVIDER)

    return result


def _process_gdoc(doc_id: str, opts: RunOptions) -> dict:
    from .extractors.gdocs_extractor import GDocsExtractor
    from .processing import run_pipeline
    from .renderers.markdown_renderer import MarkdownRenderer
    from .renderers.text_renderer import TextRenderer

    result = {
        "source": doc_id,
        "kind": "gdoc",
        "status": "ok",
        "error": None,
        "element_counts": {},
        "outputs": [],
    }
    try:
        extractor = GDocsExtractor(opts.gdocs_credentials)
        doc = extractor.extract(doc_id)
        doc.blocks = run_pipeline(doc.blocks, opts)

        raw_stem = doc.metadata.get("title", "gdoc") or "gdoc"
        safe_stem = "".join(c for c in raw_stem if c.isalnum() or c in "._- ()").strip() or "gdoc"
        md_dir, txt_dir = _output_dirs(Path(opts.output_dir))

        if "md" in opts.formats:
            md_path = _unique_file_path(md_dir, safe_stem, ".md")
            md_path.write_text(MarkdownRenderer().render(doc), encoding="utf-8", newline="\n")
            result["outputs"].append(str(md_path))

        if "txt" in opts.formats:
            txt_path = _unique_file_path(txt_dir, safe_stem, ".txt")
            txt_path.write_text(TextRenderer().render(doc), encoding="utf-8", newline="\n")
            result["outputs"].append(str(txt_path))

    except Exception as exc:
        log.exception("Failed processing Google Doc %s", doc_id)
        result["status"] = "failed"
        result["error"] = str(exc)

    return result


def process_public_gdoc(url: str, opts: RunOptions) -> dict:
    """Download a public Google Doc as docx and process it."""
    from .extractors.docx_extractor import DocxExtractor
    from .processing import run_pipeline
    from .renderers.markdown_renderer import MarkdownRenderer
    from .renderers.text_renderer import TextRenderer

    result = {
        "source": url,
        "kind": "public_gdoc",
        "status": "ok",
        "error": None,
        "element_counts": {},
        "outputs": [],
    }

    # Parse doc ID
    m = re.search(r"docs\.google\.com/document/d/([a-zA-Z0-9_-]+)", url)
    if not m:
        result["status"] = "failed"
        result["error"] = "Invalid Google Docs URL format"
        return result

    doc_id = m.group(1)

    # Create a temporary file path
    temp_dir = Path(opts.output_dir) / ".tmp"
    temp_dir.mkdir(parents=True, exist_ok=True)
    temp_file = temp_dir / f"{doc_id}.docx"

    # Download
    export_url = f"https://docs.google.com/document/d/{doc_id}/export?format=docx"
    try:
        log.info("Downloading public Google Doc: %s", export_url)
        req = urllib.request.Request(
            export_url,
            headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"}
        )
        with urllib.request.urlopen(req, timeout=30) as resp:
            temp_file.write_bytes(resp.read())

        # Extract using the docx pipeline
        extractor = DocxExtractor()
        doc = extractor.extract(str(temp_file))
        doc.blocks = run_pipeline(doc.blocks, opts)

        # Count element types
        from .model.elements import Heading, Paragraph, ListItem, Table, WordArt
        counts: dict[str, int] = {}
        for b in doc.blocks:
            name = type(b).__name__
            counts[name] = counts.get(name, 0) + 1
        result["element_counts"] = counts

        title = doc.metadata.get("title", "").strip() or "Google Doc"
        safe_stem = "".join(c for c in title if c.isalnum() or c in "._- ()").strip() or "extracted_document"
        md_dir, txt_dir = _output_dirs(Path(opts.output_dir))

        if "md" in opts.formats:
            md_path = _unique_file_path(md_dir, safe_stem, ".md")
            md_path.write_text(MarkdownRenderer().render(doc), encoding="utf-8", newline="\n")
            result["outputs"].append(str(md_path))

        if "txt" in opts.formats:
            txt_path = _unique_file_path(txt_dir, safe_stem, ".txt")
            txt_path.write_text(TextRenderer().render(doc), encoding="utf-8", newline="\n")
            result["outputs"].append(str(txt_path))

    except Exception as exc:
        log.exception("Failed processing public Google Doc URL %s", url)
        result["status"] = "failed"
        result["error"] = str(exc)
    finally:
        # Clean up temp file
        if temp_file.exists():
            try:
                temp_file.unlink()
            except OSError:
                pass
        if temp_dir.exists():
            try:
                temp_dir.rmdir()
            except OSError:
                pass

    return result


def run_batch(opts: RunOptions) -> None:
    from tqdm import tqdm

    inputs = _collect_inputs(opts)
    gdoc_ids = _collect_gdocs(opts)

    if not inputs and not gdoc_ids:
        log.warning("No input files found in %s", opts.input_dir)

    results: list[dict] = []

    jobs = [(fp, kind) for fp, kind in inputs]

    if opts.workers > 1 and len(jobs) > 1:
        with ProcessPoolExecutor(max_workers=opts.workers) as pool:
            futures = {pool.submit(_process_one, fp, kind, opts): fp for fp, kind in jobs}
            for fut in tqdm(as_completed(futures), total=len(futures), desc="Extracting"):
                results.append(fut.result())
    else:
        for fp, kind in tqdm(jobs, desc="Extracting"):
            results.append(_process_one(fp, kind, opts))

    for doc_id in tqdm(gdoc_ids, desc="Google Docs"):
        results.append(_process_gdoc(doc_id, opts))

    _print_summary(results)


def _print_summary(results: list[dict]) -> None:
    total    = len(results)
    ok       = sum(1 for r in results if r["status"] == "ok")
    failed   = sum(1 for r in results if r["status"] == "failed")
    skipped  = sum(1 for r in results if r["status"] == "skipped")
    print(f"\n=== Extraction Summary ===")
    print(f"  Total : {total}")
    print(f"  OK    : {ok}")
    print(f"  Failed: {failed}")
    print(f"  Skipped: {skipped}")
    if failed:
        print("\nFailed files:")
        for r in results:
            if r["status"] == "failed":
                print(f"  {r['source']}: {r['error']}")
