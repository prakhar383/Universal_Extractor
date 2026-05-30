# Universal PDF Extractor — Implementation Plan

A Python tool that batch-converts PDFs from an `inputs/` folder into `.md` and `.txt` files in an `outputs/` folder. Uses a smart, layered approach: fast Python libraries handle the easy parts, OCR handles scanned pages, and an LLM is called **only for the pages or regions Python cannot handle confidently** — keeping cost minimal.

---

## 1. Goal

Build a CLI tool that:

- Reads every PDF in `inputs/`
- For each PDF, produces:
  - `outputs/<name>.md` — clean, human-readable markdown
  - `outputs/<name>.txt` — plain text version
- Loses as little data as possible (target: ≥ 95% fidelity)
- Auto-detects per page whether to use:
  1. **Approach 1** — direct text extraction (free, fast)
  2. **Approach 2** — OCR (free, slower, for scanned pages)
  3. **Approach 3** — LLM API (paid, only for the pages Python flagged as unreliable)
- Reports input/output token counts at the end of each PDF (so the user can estimate LLM cost)
- Skips PDFs already processed (idempotent)

---

## 2. Folder Structure

```
pdf_extractor/
├── inputs/                     # User drops PDFs here
├── outputs/                    # Results land here
├── extractor/
│   ├── __init__.py
│   ├── router.py               # Decides Approach 1/2/3 per page
│   ├── text_extractor.py       # Approach 1 (pdfplumber + pymupdf)
│   ├── ocr_extractor.py        # Approach 2 (Tesseract)
│   ├── llm_extractor.py        # Approach 3 (placeholder — user wires later)
│   ├── markdown_builder.py     # Stitches per-page results into final .md / .txt
│   ├── token_counter.py        # Counts tokens in input and output
│   └── utils.py                # Logging, file I/O helpers
├── main.py                     # Entry point — iterates inputs/, calls pipeline
├── requirements.txt
├── config.yaml                 # Thresholds, LLM toggle, output formatting
└── README.md
```

---

## 3. Dependencies

`requirements.txt`:

```
pdfplumber>=0.11.0      # text + table extraction
pymupdf>=1.24.0         # fast text extraction, page rendering, font inspection
pypdf>=4.0.0            # fallback reader, form fields
pdf2image>=1.17.0       # PDF page → PIL image for OCR
pytesseract>=0.3.10     # Tesseract Python binding (free OCR)
pillow>=10.0.0          # image handling
tiktoken>=0.7.0         # token counting (good general estimator)
pyyaml>=6.0             # config file
tqdm>=4.66.0            # progress bar
```

**System dependencies (install once via OS package manager):**

- `poppler` — needed by pdf2image (`apt install poppler-utils` / `brew install poppler`)
- `tesseract` — the OCR engine (`apt install tesseract-ocr` / `brew install tesseract`)

---

## 4. The Smart Routing Logic (Core of the project)

This is the brain of the system. For **every page** of every PDF, `router.py` decides which approach to use based on cheap heuristics before any expensive work happens.

### Step-by-step routing per page

```
For each page in PDF:

  1. Inspect the page with pymupdf:
     - Does it have a text layer? (page.get_text() returns content?)
     - How many fonts are used? Are they embedded?
     - How many images/drawings on the page?
     - What is the text-to-area ratio?

  2. Classify the page:

     CASE A — "Simple text page"
       - Text layer exists
       - Text length is reasonable for the page area
       - No garbled characters (see heuristics below)
       - No complex tables detected
       → Use Approach 1 (text_extractor)

     CASE B — "Scanned page"
       - No text layer OR text layer is empty
       - Page is essentially a single large image
       → Use Approach 2 (ocr_extractor)

     CASE C — "Complex page" (the LLM-worthy ones)
       - Text exists but looks broken (encoding issues, missing spaces)
       - Tables detected but with merged cells / uneven structure
       - Multi-column layout where pdfplumber output is jumbled
       - OCR confidence very low after Approach 2
       - Lots of math / formulas / charts
       → Try Approach 1 + 2 first, mark page as "needs review"
       → If LLM is enabled in config, send ONLY this page to llm_extractor

  3. Save the per-page result with a tag:
     - "text" / "ocr" / "llm" / "llm-fallback"
```

### Heuristics for "garbled text" / "unreliable extraction"

The router flags a page as needing LLM help when **any** of these are true:

- Extracted text contains > 5% non-printable / replacement characters (`�`, weird unicode)
- Extracted text has fewer than ~50 characters but the page area is > 50% covered (suggests text extraction failed)
- pdfplumber detected a table but `len(row) != len(header)` for many rows
- OCR confidence (Tesseract `image_to_data`) average is below 60
- Page has many vector drawings (likely charts) — Tesseract can't read these, but an LLM with vision can
- Font check: pymupdf reports fonts with `Identity-H` encoding and no `ToUnicode` map (common cause of character substitution bugs)

All thresholds live in `config.yaml` so the user can tune them.

---

## 5. Module Implementation Details

### 5.1 `main.py` — Entry point

```python
"""
Usage:
    python main.py                 # process every PDF in inputs/
    python main.py --file foo.pdf  # process one file
    python main.py --force         # re-process even if output exists
"""

# Pseudocode:
# 1. Load config.yaml
# 2. List all *.pdf files in inputs/
# 3. For each PDF:
#    - Skip if outputs/<name>.md exists AND not --force
#    - Call pipeline.process_pdf(path)
#    - Print summary: pages by approach, tokens in/out, time taken
# 4. Print global summary at the end
```

The summary table should look like:

```
File                Pages   Text   OCR   LLM   Tokens(in/out)   Time
report.pdf            42     38     3     1    ~12,400 / 9,800   8.2s
scan.pdf              15      0    15     0    ~  N/A  / 4,100  22.1s
```

---

### 5.2 `extractor/router.py` — The decision-maker

Exposes one function:

```python
def classify_page(pdf_path: str, page_index: int) -> PageDecision:
    """
    Returns a PageDecision dataclass:
        approach: Literal["text", "ocr", "llm"]
        reason: str                   # human-readable why
        confidence: float             # 0–1, how sure are we?
        needs_llm_fallback: bool      # True if we should retry with LLM
        metadata: dict                # font info, image count, etc.
    """
```

Implementation steps:

1. Open the PDF with pymupdf, grab the page
2. Run cheap checks first (text layer, font list, image count)
3. If text layer exists, pull a sample and run the garbled-text heuristics
4. Return the decision — DO NOT extract here, just decide

The decision is then handed to the appropriate extractor.

---

### 5.3 `extractor/text_extractor.py` — Approach 1

Uses **pdfplumber as the primary** (better at tables and layout) and **pymupdf as a fallback** (faster, better at oddly-encoded text).

```python
def extract_page_text(pdf_path: str, page_index: int) -> ExtractionResult:
    """
    Returns:
        text: str            # plain text
        markdown: str        # markdown with headings, tables, lists
        tables: list[Table]  # structured table data
        confidence: float    # heuristic score 0–1
        warnings: list[str]  # e.g. "table on this page has uneven rows"
    """
```

Logic:

1. Use pdfplumber to extract `page.extract_text()` with sensible settings (`x_tolerance=2`, `y_tolerance=3`)
2. Use pdfplumber to extract `page.extract_tables()` — convert each table to markdown table syntax
3. Detect headings by font size (pymupdf gives per-span font sizes — text spans with size > body+2pt become `##`, larger becomes `#`)
4. Detect bullet lists by looking for line-start characters: `•`, `-`, `*`, `◦`, or numbered patterns
5. Preserve paragraph breaks (double newline between blocks separated by > 1.5× line height)
6. Run confidence checks; if low, set `needs_llm_fallback=True`

---

### 5.4 `extractor/ocr_extractor.py` — Approach 2

For pages with no text layer (scanned).

```python
def extract_page_ocr(pdf_path: str, page_index: int, dpi: int = 300) -> ExtractionResult:
    """
    1. Render the page to a PIL image at given DPI (pdf2image)
    2. Run Tesseract via pytesseract.image_to_data (gives per-word confidence)
    3. Reconstruct text in reading order
    4. Compute average confidence; if < threshold (60), flag for LLM
    """
```

Important details:

- Use 300 DPI for OCR (higher = slower but more accurate; 300 is the sweet spot)
- For multi-language PDFs, accept a language hint from config (`eng`, `eng+hin`, etc.)
- Use `image_to_data` (not `image_to_string`) so we get word-level confidence scores — this is how we know when to escalate to the LLM
- Sort detected words by `block_num`, `par_num`, `line_num`, `word_num` to reconstruct reading order

---

### 5.5 `extractor/llm_extractor.py` — Approach 3 (PLACEHOLDER)

**The user will choose the LLM provider later.** This module exposes a clean interface that the user can wire to Claude, Gemini, OpenAI, Mistral, or a local model — without changing the rest of the code.

```python
# extractor/llm_extractor.py

from abc import ABC, abstractmethod
from pathlib import Path

class LLMProvider(ABC):
    """
    Implement this interface for your chosen LLM.
    Examples in comments below.
    """

    @abstractmethod
    def extract_from_page_image(
        self,
        image_path: Path,
        existing_text: str | None = None,
        instructions: str | None = None,
    ) -> LLMResult:
        """
        Send a page image (and optionally the partial text Python already
        extracted) to the LLM. Ask it to return clean markdown.

        Returns:
            markdown: str
            input_tokens: int
            output_tokens: int
        """
        ...


# === USER FILLS THIS IN ===
# Example stub — DO NOT IMPLEMENT, the user will pick a provider:
#
# class ClaudeProvider(LLMProvider):
#     def extract_from_page_image(self, image_path, existing_text=None, instructions=None):
#         # use anthropic.Anthropic() ...
#         return LLMResult(markdown=..., input_tokens=..., output_tokens=...)
#
# class GeminiProvider(LLMProvider):
#     def extract_from_page_image(self, image_path, existing_text=None, instructions=None):
#         # use google.generativeai ...
#         return LLMResult(markdown=..., input_tokens=..., output_tokens=...)
#
# class NoopProvider(LLMProvider):
#     """Used when LLM is disabled in config — returns whatever Python had."""
#     def extract_from_page_image(self, image_path, existing_text=None, instructions=None):
#         return LLMResult(markdown=existing_text or "", input_tokens=0, output_tokens=0)


def get_provider(name: str) -> LLMProvider:
    """
    Factory — reads config and returns the correct provider.
    Until the user wires one in, returns NoopProvider so the pipeline
    still runs end-to-end on Approaches 1 and 2 only.
    """
    if name == "none" or name is None:
        return NoopProvider()
    # elif name == "claude": return ClaudeProvider()
    # elif name == "gemini": return GeminiProvider()
    raise NotImplementedError(f"Wire up LLM provider '{name}' in llm_extractor.py")
```

**The prompt the LLM will receive (suggested default — put in `config.yaml` so user can edit):**

```
You are extracting content from a single page of a PDF. The user has
already run text extraction and OCR; the result is shown below in
<existing_extraction> if available. The page image is attached.

Your job:
1. Produce clean, complete markdown of EVERYTHING on this page.
2. Preserve all data — tables as markdown tables, lists as lists,
   headings with proper levels. Do not summarize.
3. If existing_extraction is mostly correct, fix only its errors.
   If it is broken, ignore it and read the image.
4. For charts/figures, briefly describe what is shown in a > blockquote.
5. Do not invent content not on the page.

Return only the markdown — no preamble, no explanation.
```

---

### 5.6 `extractor/markdown_builder.py` — Stitcher

Takes per-page `ExtractionResult` objects and produces the final `.md` and `.txt` files.

```python
def build_markdown(filename: str, pages: list[ExtractionResult]) -> str:
    """
    - Top-level H1 = the PDF filename
    - For each page, separator: `\n\n---\n\n`
    - Optional small comment marking the approach used (HTML comment, invisible):
        <!-- page 3 — approach: ocr — confidence: 0.78 -->
    - Inline tables as proper markdown tables
    - Code blocks for any monospace-detected text
    """

def build_plaintext(pages: list[ExtractionResult]) -> str:
    """
    Same content as markdown but stripped of markdown syntax.
    Use a simple regex-strip (#, *, _, |, etc.) — no fancy library needed.
    """
```

---

### 5.7 `extractor/token_counter.py` — Token reporting

```python
import tiktoken

# Use the cl100k_base encoding — it's a reasonable cross-model estimator.
# Final cost depends on the actual LLM the user picks; this gives a
# ballpark good enough for budgeting.
ENCODER = tiktoken.get_encoding("cl100k_base")

def count_tokens(text: str) -> int:
    return len(ENCODER.encode(text))

def count_pdf_input_tokens(pdf_path: str) -> int:
    """
    Concatenates all text Python extracted (Approaches 1 + 2) and counts.
    For pages sent to the LLM as images, each image counts as ~1,600 tokens
    (Claude vision pricing approximation).
    """
```

The pipeline tracks two numbers per PDF:

- **input_tokens** — total tokens fed to the LLM (text + image equivalents)
- **output_tokens** — total tokens the LLM returned

Both are printed at the end. If LLM is disabled, only output text tokens are shown.

---

## 6. `config.yaml` — Tunable knobs

```yaml
# Folders
input_dir: inputs
output_dir: outputs

# LLM
llm:
  enabled: false               # set true once the user wires a provider
  provider: none               # "claude" | "gemini" | "openai" | "mistral" | "none"
  api_key_env: ""              # name of env var holding the key
  prompt: |
    (see default prompt in section 5.5)
  max_pages_per_pdf: 50        # safety cap on LLM calls

# Routing thresholds
routing:
  garbled_char_ratio: 0.05     # 5%+ weird chars → flag for LLM
  min_text_chars: 50           # less than this on a non-empty page → suspicious
  ocr_dpi: 300
  ocr_min_confidence: 60       # below this → flag for LLM
  language: eng                # Tesseract language code(s)

# Output
output:
  write_markdown: true
  write_text: true
  include_page_separators: true
  include_metadata_comments: true  # invisible HTML comments per page
```

---

## 7. The Pipeline — End-to-End Flow

```
main.py
  └─ for each pdf in inputs/
       └─ pipeline.process_pdf(path)
            ├─ open PDF (pymupdf)
            ├─ for each page:
            │    ├─ decision = router.classify_page(...)
            │    ├─ if decision.approach == "text":
            │    │     result = text_extractor.extract_page_text(...)
            │    ├─ elif decision.approach == "ocr":
            │    │     result = ocr_extractor.extract_page_ocr(...)
            │    └─ if result.needs_llm_fallback AND config.llm.enabled:
            │          llm_result = llm_provider.extract_from_page_image(...)
            │          result = merge(result, llm_result)
            ├─ markdown = markdown_builder.build_markdown(pages)
            ├─ plaintext = markdown_builder.build_plaintext(pages)
            ├─ write outputs/<name>.md and outputs/<name>.txt
            └─ print summary (pages by approach, tokens in/out, time)
```

---

## 8. Output Format Specification

Each `.md` file looks like:

```markdown
# report.pdf

<!-- page 1 — approach: text — confidence: 0.96 -->

## Quarterly Report — Q3 2025

Some paragraph of text here...

| Metric | Q2 | Q3 |
|--------|----|----|
| Revenue | 100 | 120 |

---

<!-- page 2 — approach: ocr — confidence: 0.82 -->

Section heading...

(more content)

---

<!-- page 3 — approach: llm — confidence: 0.94 -->

(LLM-cleaned content for a complex page)
```

The `.txt` file is the same content with all markdown syntax stripped.

---

## 9. Build Order (suggested for Claude Code)

Build and test incrementally — do not write all modules before running anything.

1. **`utils.py`** + **`main.py` skeleton** — get folder iteration and "hello world" output working
2. **`text_extractor.py`** — get Approach 1 working end-to-end on a clean PDF
3. **`markdown_builder.py`** + **`token_counter.py`** — produce real `.md` / `.txt` files with token counts
4. **`ocr_extractor.py`** — get Approach 2 working on a scanned PDF
5. **`router.py`** — wire the decision logic so the right extractor runs per page
6. **`llm_extractor.py`** — define the `LLMProvider` interface and `NoopProvider`; verify pipeline still works with LLM disabled
7. **Polish** — config loading, progress bar, summary table, error handling for corrupt PDFs

At each step, run on a 2–3 page test PDF and verify the output before moving on.

---

## 10. Edge Cases to Handle

- **Encrypted PDFs** — catch the exception, log a warning, skip the file
- **Corrupt PDFs** — same; never crash the whole batch for one bad file
- **Empty pages** — emit a single `<!-- page N — empty -->` and move on
- **Very large PDFs (500+ pages)** — process page by page (don't load everything into memory); use `tqdm` for visible progress
- **PDFs with embedded attachments** — out of scope for v1; just log that they exist
- **Mixed languages** — config supports multi-language Tesseract (`eng+hin`, etc.)
- **Existing output files** — skip by default, overwrite with `--force`

---

## 11. Definition of Done

- Drop any PDF into `inputs/`, run `python main.py`, get a matching `.md` and `.txt` in `outputs/`
- Works on text PDFs, scanned PDFs, and mixed PDFs without LLM enabled
- When the user later wires an LLM provider, the same code automatically routes hard pages to it
- Token counts are printed per PDF and as a batch total
- No crashes on a folder containing a mix of normal, encrypted, and corrupt PDFs
