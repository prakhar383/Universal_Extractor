# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Commands

```bash
# Install (editable)
pip install -e .

# Install with Google Docs API support
pip install -e ".[gdocs]"

# Run all tests
pytest docextract/tests/

# Run a single test file
pytest docextract/tests/test_processing.py

# Run a single test by name
pytest docextract/tests/test_end_to_end.py::test_no_data_loss

# Run CLI (interactive menu when no args)
python -m docextract.cli

# Run CLI batch mode
docextract --input-dir ./inputs --output-dir ./outputs
```

## Architecture

The pipeline has four layers separated by an **Intermediate Document Model (IDM)**:

```
Input → Extractor → IDM (Document/Block) → Processing Pipeline → Renderer → Output
```

**IDM** — `docextract/model/elements.py`  
All layers communicate through `Document` (a list of `Block`s). `Block` is a union of: `Heading`, `Paragraph`, `ListItem`, `Table`, `WordArt`, `ImageBlock`, `PageBreak`, `HorizontalRule`. Each contains `InlineText` (a `list[Run]`), where `Run` carries text plus formatting flags. This model is the contract between all layers.

**Extractor layer** — `docextract/extractors/`  
- `DocxExtractor` parses OOXML via `python-docx` + `lxml`, producing IDM blocks. OOXML namespace constants live in `config.py:NSMAP`.
- `GDocsExtractor` uses the Google Docs API (optional `[gdocs]` extra).
- `doc_converter.py` converts legacy `.doc` files to `.docx` via LibreOffice (`soffice`), then hands off to `DocxExtractor`.

**Processing pipeline** — `docextract/processing/`  
`run_pipeline()` in `__init__.py` applies steps in order:
1. `cleanup` — removes empty blocks, optionally strips/keeps section breaks
2. `resolve_lists` — detects fake lists (paragraphs styled with manual bullets/numbers) and converts them to `ListItem`
3. `merge_lines` — re-joins broken lines in PDF-converted docs (`off` | `conservative` | `aggressive`)
4. `detect_headings` — promotes unstyled bold/ALL-CAPS paragraphs to `Heading` nodes (`auto` | `on` | `off`). In `auto` mode, skips promotion if the document already has ≥2% native headings.

**Renderer layer** — `docextract/renderers/`  
`MarkdownRenderer` and `TextRenderer` both implement `Renderer.render(doc) -> str`. Add new output formats here.

**Batch runner** — `docextract/batch.py`  
Discovers input files, runs extraction + pipeline + rendering in parallel workers, writes output files, and produces a JSON summary report. Entry point for both CLI and interactive menu modes.

**Config** — `docextract/config.py`  
`RunOptions` dataclass holds all tunable parameters (merge mode, heading detection, OCR settings, worker count, etc.). `NSMAP` dict used by extractors is also defined here.

**OCR** — `docextract/utils/ocr.py`  
Optional Tesseract integration for image text. Controlled by `RunOptions.ocr_enabled`. Tesseract must be installed separately.

## Key design constraints

- The IDM is lossy by design for images/charts/visual effects — only text is extracted.
- Markdown pipe tables cannot represent merged cells; continuation cells are left blank.
- `heading_detection` heuristics (`_looks_like_heading`) operate only on text content and bold flags — font size information is not preserved in the IDM.
- Tests in `test_end_to_end.py` use programmatically generated fixture `.docx` files (built by `create_fixtures.py`), not checked-in binaries. Fixtures are rebuilt automatically at the start of the test session.
