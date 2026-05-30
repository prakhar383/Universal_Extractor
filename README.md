# docextract

Extract Word (`.docx` / `.doc`) and Google Docs files to `.md` and `.txt` with **zero data loss**.

## Features

- Headings (H1–H9), paragraphs, bullet & numbered lists (nested), tables (merged cells, nested tables)
- WordArt and text box content (both legacy VML and modern DrawingML)
- Hyperlinks and inline emphasis (bold, italic, strikethrough)
- Robust handling of PDF-converted `.docx` files: line re-joining, fake-list detection, heuristic heading promotion
- Batch processing with parallel workers and a JSON summary report
- Optional Google Docs API path (no download required)
- Optional `.doc` conversion via LibreOffice

## How Data is Extracted (Extraction Logic)

The tool processes documents through two completely different engines depending on the file format: **Spatial coordinates for PDFs** and **Structured XML elements for Word files**. Here is exactly how the magic works for both:

---

### A. PDF Extraction (The Spatial Coordinates Engine)

Since PDFs have no structural markup (they are just lists of drawing instructions), we treat the document as a physical canvas:

#### 1. Text, Paragraphs & Bullet Points
Think of a PDF like a printed page where every word has a stamp on it saying exactly where it lives (left/right position, up/down position, font size, bold or not).

We pick up all those stamped words, sort them top-to-bottom, then left-to-right within each row. Words that sit close together on the same horizontal line become a sentence. Sentences that stack close together become a paragraph. If the font is noticeably bigger than normal body text → it's a heading. If a line starts with a bullet glyph (`•`, `–`, `▪`) or is indented → it's a list item.

> [!NOTE]
> **New in v2 (Column Flow):** We now first check if the page has columns. We scan across the full page width and look for empty vertical strips — like the gutter between two newspaper columns. If we find one, we treat each column as its own independent zone and read the left column fully before touching the right. No more left-right interleaving!

#### 2. Tables
A PDF table is literally lines drawn on the page (horizontal + vertical rules). We find where those lines cross — those intersections form the grid. Whatever text sits inside each cell rectangle becomes that cell's content.

Previously, cell text that wrapped across lines showed up broken in the output. Now we join wrapped lines back into a single clean line per cell.

> [!WARNING]
> **Still limited:** Tables with no drawn borders (pure whitespace alignment) are much harder to detect reliably and are processed as standard text blocks.

#### 3. Image OCR (Approach 2)
When the layout engine scans a page and finds **zero native text layer** (a fully scanned document or image-only PDF), it automatically routes the page to Tesseract OCR at 300 DPI. This recreates the page coordinates, reads the text out of the image, and aligns it matching the visual flow.

#### 4. Mixed Content (Text + Images)
For pages that contain both regular digital text *and* embedded images or diagrams, we perform a hybrid extraction:
- Extract all digital text first, keeping track of their spatial coordinates.
- Locate the coordinates (bounding boxes) of any embedded images.
- Run OCR *specifically and only* on those image regions, extracting the hidden text inside diagrams.
- Embed the extracted image text directly into the main reading order based on its vertical position.

#### 5. Multimodal LLM Fallback (Approach 3)
For extremely complex layouts, heavily corrupted text layers, or multi-column grids that fail basic heuristics, the engine renders the entire page into a clean PNG image. We then call upon a vision LLM to read the visual page directly and write out beautifully formatted Markdown.

#### 6. Cross-Page Post-Processing
- **Table Stitching:** If a page ends with a table separator row (`|---|`) and the next page immediately starts with table rows, the system automatically stitches them across the page break, preserving table continuity.
- **Semantic Header/Footer Stripping:** Beyond physical top/bottom margin filters, the engine scans the whole document to identify lines that repeat on $\ge 50\%$ of pages. It strips these repeated lines automatically so that running headers, footers, or page numbers do not interrupt the continuous Markdown output.

---

### B. Word/Google Docs Extraction (The Structured XML Engine)

Unlike PDFs, a Word Document (`.docx`) is a ZIP archive of structured XML files. We read this data as a structured sequence of logical boxes:

#### 1. Text, Paragraphs & Bullet Points
Think of a Word document like a recipe or blueprint where everything is clearly packaged inside labeled tags. 

We parse the XML structure sequentially. Each paragraph is a `<w:p>` tag. Within that, every span of styled text is a Run (`<w:r>`). We directly extract the content and preserve native text formatting (bold `<w:b>`, italic `<w:i>`, strikethrough, superscript, and hyperlinks) as standard Markdown syntax without guessing their positions.
- **Headings:** We read native styles directly. If a paragraph is styled with `Heading 1` or `Title`, we map it instantly to `#` or `##` Markdown tags.
- **Lists:** Bulleted and numbered lists are natively tracked via list level metadata (`<w:numPr>`). We parse nested list hierarchies and cleanly represent them with proper indentation levels.

#### 2. Tables
A Word table is already stored as a nested grid structure: Table (`<w:tbl>`) $\rightarrow$ Row (`<w:tr>`) $\rightarrow$ Cell (`<w:tc>`). 
- We walk through cells in exact column/row order.
- **Merged Cells:** We parse grid span (`<w:gridSpan>`) for horizontal merges and vertical merge status (`<w:vMerge>`) to cleanly build multi-span Markdown cells.

#### 3. Floating Canvases (Textboxes & WordArt)
Unlike standard paragraphs, text boxes and WordArt float on top of the text canvas like stickers.
- We scrape floating DrawingML (`<w:drawing>`) and legacy VML canvases (`<v:shape>`).
- We extract the hidden text from these shapes and insert them back inline exactly where their anchor paragraph is positioned in the XML tree.

#### 4. Footnotes & Endnotes
Word stores footnotes in separate XML sub-files (`word/footnotes.xml` and `word/endnotes.xml`). We parse these files, load the note content, and dynamically insert Markdown footnote anchors (e.g. `[^1]`) at the reference point and output the actual text blocks smoothly.

#### 5. Intelligent Heuristic Post-Processing
To handle poorly styled, messy, or PDF-converted Word files, we pass the extracted blocks through a cleanup pipeline:
- **Fake List Resolution:** If a document author typed list items manually (e.g., typing `• item` or `1. item` inside a standard body paragraph rather than using list styles), we detect the patterns, strip the manual markers, and promote them into structured `ListItem` blocks.
- **Broken Line Re-joining:** PDF-to-Word converters split sentences into separate line-by-line paragraphs. We look ahead, analyze grammar, uppercase/lowercase boundaries, and terminal punctuation, and seamlessly merge broken lines back into fluid paragraphs.
- **Heuristic Headings:** If a document lacks any styling but uses all-caps or bold lines for headers, we analyze their word count, emphasis, and layout to promote them to H1–H4 headings.

---

## Installation

```bash
pip install -e .
```

For Google Docs API support:

```bash
pip install -e ".[gdocs]"
```

**LibreOffice** is required only for `.doc` files:
- Windows: https://www.libreoffice.org/download/download/
- macOS: `brew install --cask libreoffice`
- Linux: `sudo apt install libreoffice` (or equivalent)

## Usage

```bash
docextract --input-dir ./input --output-dir ./output
```

### All options

```
  --input-dir DIR            Folder to scan for .docx / .doc files (required)
  --output-dir DIR           Destination folder (default: output)
  --formats md,txt           Output formats, comma-separated (default: both)
  --recursive                Descend into sub-folders
  --merge-lines MODE         off|conservative|aggressive  (default: conservative)
  --heading-detection MODE   auto|on|off                  (default: auto)
  --include-headers-footers  Include header/footer text
  --include-footnotes        Include footnotes/endnotes
  --keep-section-breaks      Render section breaks as horizontal rules
  --gdocs-credentials PATH   OAuth/service-account JSON for Google Docs API
  --gdocs-ids FILE           Text file of Google Doc IDs/URLs, one per line
  --workers N                Parallel workers (default: CPU count)
  --log-level LEVEL          DEBUG|INFO|WARNING|ERROR
```

### Google Docs (live documents)

Pass a service account JSON or OAuth client secrets file:

```bash
docextract --input-dir ./input --output-dir ./output \
           --gdocs-credentials credentials.json \
           --gdocs-ids my_doc_ids.txt
```

Each line in `my_doc_ids.txt` is a Google Doc ID or full URL.

Alternatively, export from Google Docs as *File → Download → Microsoft Word (.docx)* and use the standard `.docx` path — no credentials needed.

## Architecture

```
input/ ──► Input Layer (docx_extractor / gdocs_extractor / doc_converter)
                │
                ▼
       Intermediate Document Model (IDM)
                │
                ▼
       Processing Layer (cleanup → list_resolution → line_merge → heading_detection)
                │
                ▼
output/ ◄── Output Layer (markdown_renderer / text_renderer)
```

## Known limitations

- Markdown pipe tables cannot represent true cell merges — continuation cells are left blank.
- Nested tables inside cells are rendered as `[nested table]` in Markdown.
- Heuristic heading detection and line-merge are best-effort for unstyled/converted files.
- Images, charts, and embedded objects are skipped by design.
- WordArt visual effects are not reproduced — only the underlying text is extracted.
- Live Google Docs require user-supplied API credentials.

## Running tests

```bash
pip install pytest
pytest docextract/tests/
```
