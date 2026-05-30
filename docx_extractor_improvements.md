# DOCX Extractor — Improvement Specification

**Evaluated against:** `doc_extractor_test.docx` (purpose-built edge-case test document)
**Overall score before fixes:** 51 / 100 — 8 of 15 tests passing
**Target score after fixes:** 90+ / 100

This file is a task list for Claude Code. Each issue includes the exact symptom, the root cause, the required fix, and a verification step. Work through them in priority order — fixing issue #1 alone will raise the score by ~20 points.

---

## Priority 1 — CRITICAL (fix these first)

---

### Issue 1 — Paragraph boundaries are wrong: multiple paragraphs collapse into one block

**Symptom**

Sections that contain several short paragraphs are being merged into a single long block of text. Example from the broken output:

```
**▶ Inline styles: bold, italic...** Plain **Bold ***Italic *Underline ~~Strike ~~CAPS ... **▶ Font size ladder: 8pt → ...** 8pt 10pt 12pt ...
```

Each `▶` label and its following content paragraph should be a separate block. Instead they are all concatenated on one line.

**Affected sections in the test doc:** Section 1 (Text Formatting), Section 3 (Hyperlinks & Footnotes), Section 5 (Special Characters), Section 6 (Edge-Case Paragraphs).

**Root cause**

The extractor is splitting paragraphs on blank lines in a rendered or intermediate representation (e.g. reading the `.docx` as a stream of characters) rather than on XML `<w:p>` element boundaries.

In a `.docx` file, every paragraph is wrapped in a `<w:p>...</w:p>` element inside `word/document.xml`. Two paragraphs that render with no visible gap between them are still two separate `<w:p>` nodes in the XML. If you split on blank lines, you merge all consecutive non-empty paragraphs into one block.

**Required fix**

Treat every closing `</w:p>` tag (or equivalently, every `<w:p>` element boundary) as a hard paragraph separator. When serialising to markdown:

1. Iterate `<w:p>` elements as the top-level unit, not lines of text.
2. After each `<w:p>` element, emit a blank line (`\n\n`) in the output — regardless of whether the paragraph is visually empty or has spacing set.
3. Never join two consecutive `<w:p>` elements onto the same output line unless you are explicitly handling a special case like `<w:sdt>` structured document tags.

**Pseudo-code:**

```python
for para_element in document_xml.findall('.//w:p'):
    text = extract_text_from_paragraph(para_element)
    output.append(text)          # even if text == ""
    output.append("")            # always emit blank line after each <w:p>
```

**Verification**

Run your extractor on `doc_extractor_test.docx`. Count the number of `▶` label markers in the output. The correct output has **11** separate `▶` markers each on their own line. If your output has fewer (currently they appear bunched together), this issue is not fully fixed.

---

### Issue 2 — Table merged cells (colspan) repeat content across phantom columns

**Symptom**

The table header cell, which spans all 4 columns, is emitted 4 times across 16 pipe-separated columns:

```
| **Q4 2024 — Sales Performance Summary** |  |  |  | **Q4 2024 — Sales Performance Summary** |  |  |  | ...
```

Correct output (what pandoc produces):

```
| **Q4 2024 — Sales Performance Summary** |
| --- |
| **Region** | **Target** | **Actual** | **Variance** |
```

**Root cause**

The extractor is not reading the `w:gridSpan` attribute on `<w:tc>` (table cell) elements. When a cell spans multiple columns, the OOXML spec uses `<w:tcPr><w:gridSpan w:val="4"/></w:tcPr>` to declare it. If your extractor ignores this and iterates all `<w:tc>` children of a row naively, it will emit each spanned cell once per column it covers — or worse, once per repetition in the underlying XML.

**Required fix**

When processing each `<w:tc>` in a `<w:tr>`:

1. Read `w:tc/w:tcPr/w:gridSpan/@w:val`. If absent, treat it as `1`.
2. Emit the cell text **once**.
3. Emit `(gridSpan - 1)` empty cells after it to pad the row to the correct column count: `|  |` repeated `gridSpan - 1` times.

For the merged-header row specifically: if `gridSpan` equals the total number of columns in the table, consider emitting it as a single-column row (which is what pandoc does) — this is cleaner for LLM context.

**Pseudo-code:**

```python
for cell in row.findall('w:tc'):
    span = int(cell.find('w:tcPr/w:gridSpan').get('w:val', 1))
    text = extract_cell_text(cell)
    row_cells.append(text)
    for _ in range(span - 1):
        row_cells.append("")     # padding for spanned columns
```

**Also handle `vMerge` (row spans):** Cells merged vertically use `<w:vMerge/>` (continuation) and `<w:vMerge w:val="restart"/>` (start). Continuation cells should emit empty strings to keep column counts consistent.

**Verification**

The table in Section 4 of `doc_extractor_test.docx` should produce exactly 4 columns and 7 rows (1 merged header + 1 sub-header + 4 data rows + 1 totals row). Check that the header row appears only once.

---

## Priority 2 — HIGH (fix before shipping)

---

### Issue 3 — Footnotes completely missing from output

**Symptom**

The output has no `[^1]`, `[^2]` markers inline, and no footnote definitions at the bottom. The source sentence is:

> Revenue grew 23% year-over-year[^1] using GAAP-adjusted figures[^2].

Both the markers and the footnote text are silently dropped.

**Root cause**

Footnotes in OOXML live in a separate file: `word/footnotes.xml` inside the `.docx` zip. The main document body references them via `<w:footnoteReference w:id="1"/>` inline elements. Your extractor is reading `word/document.xml` but not `word/footnotes.xml`.

**Required fix**

Step 1 — Parse `word/footnotes.xml` at startup and build a lookup map:

```python
footnotes = {}
for fn in footnotes_xml.findall('.//w:footnote'):
    fn_id = fn.get('w:id')
    if fn_id not in ('0', '-1'):     # skip separator and continuation footnotes
        footnotes[fn_id] = extract_all_text(fn)
```

Step 2 — When iterating runs (`<w:r>`) in the document body, detect footnote references:

```python
ref = run.find('w:footnoteReference')
if ref is not None:
    fn_id = ref.get('w:id')
    inline_markers.append(f'[^{fn_id}]')
```

Step 3 — After all body content is emitted, append footnote definitions:

```python
for fn_id, fn_text in footnotes.items():
    output.append(f'[^{fn_id}]: {fn_text}')
```

**Note:** The same pattern applies to endnotes — they live in `word/endnotes.xml` and use `<w:endnoteReference>`.

**Verification**

The test doc has 2 footnotes. After the fix, the output should contain `[^1]` and `[^2]` inline, and two definition lines at the bottom matching the footnote text in the source document.

---

### Issue 4 — Header and footer content not extracted

**Symptom**

The page header `DOC EXTRACTOR TEST  |  CONFIDENTIAL — QA USE ONLY  |  Page X of Y` and the page footer `Generated for extractor QA testing  •  Not a real business document  •  github.com` are both absent from the output.

**Root cause**

Headers and footers are stored in separate XML files (`word/header1.xml`, `word/footer1.xml`, etc.) referenced from `word/_rels/document.xml.rels`. Your extractor only reads `word/document.xml`.

**Required fix**

Step 1 — Read the relationships file to find header and footer parts:

```python
rels = parse_xml('word/_rels/document.xml.rels')
header_files = []
footer_files = []
for rel in rels.findall('Relationship'):
    rtype = rel.get('Type', '')
    if 'header' in rtype:
        header_files.append(rel.get('Target'))
    elif 'footer' in rtype:
        footer_files.append(rel.get('Target'))
```

Step 2 — Extract text from each header/footer file and prepend/append to output:

```python
for hf in header_files:
    text = extract_all_text(parse_xml(f'word/{hf}'))
    if text.strip():
        output.prepend(f'<!-- header: {text.strip()} -->\n\n')

for ff in footer_files:
    text = extract_all_text(parse_xml(f'word/{ff}'))
    if text.strip():
        output.append(f'\n\n<!-- footer: {text.strip()} -->')
```

**Note on page number fields:** Headers/footers often contain `<w:fldChar>` page number fields. These will render as blank because the field value is computed at render time. Replace `<w:instrText>` content `PAGE` with `{PAGE}` and `NUMPAGES` with `{NUMPAGES}` as literal placeholders — this is more useful for LLM context than an empty string.

**LLM context value:** Headers commonly contain document title, classification level, version, and date — high-signal metadata that is currently invisible to any LLM using your extractor.

**Verification**

After the fix, the output should begin with a line containing `CONFIDENTIAL — QA USE ONLY` and end with a line containing `Not a real business document`.

---

### Issue 5 — Inline formatting markers (bold/italic) are misaligned

**Symptom**

The inline styles test line produces broken markdown:

```
Plain **Bold ***Italic *Underline ~~Strike ~~CAPS Superscript Subscript Red Highlighted
```

Problems:
- `**Bold ***Italic` — bold opens with `**` but is never closed before italic opens with `***` (which is actually bold+italic, not italic alone)
- `*Underline` — a lone `*` that has no closing marker
- `~~Strike ~~CAPS` — strikethrough closes after `Strike` but `CAPS` is incorrectly wrapped in a new `~~`

**Root cause**

Formatting markers are not being opened and closed per-run. OOXML applies formatting at the `<w:r>` (run) level via `<w:rPr>`. Each run is self-contained — bold only applies to the text within that run's tags. The extractor appears to be carrying open markdown markers across run boundaries without closing them.

**Required fix**

For each `<w:r>` element, wrap its text content independently:

```python
def render_run(run):
    rpr = run.find('w:rPr')
    text = run.findtext('w:t', default='')
    if not text:
        return ''

    bold      = rpr is not None and rpr.find('w:b') is not None
    italic    = rpr is not None and rpr.find('w:i') is not None
    strike    = rpr is not None and rpr.find('w:strike') is not None

    if strike: text = f'~~{text}~~'
    if bold and italic: text = f'***{text}***'
    elif bold:   text = f'**{text}**'
    elif italic: text = f'*{text}*'

    return text
```

Key rule: open and close all markers within the same run. Never leave a marker open at the end of a run expecting it to be closed by the next run.

**Edge case — adjacent runs with same formatting:** If two consecutive runs are both bold, the output will be `**word1****word2**`. Post-process to merge adjacent identical markers: replace `\*\*(\S.*?\S)\*\*\*\*(\S.*?\S)\*\*` → `**word1 word2**`. Or better, merge adjacent runs with identical `w:rPr` before rendering.

**Verification**

The inline styles paragraph should render as distinct, self-closing spans. At minimum, `**Bold**`, `*Italic*`, and `~~Strike~~` should each open and close correctly with no leaked markers into adjacent words.

---

## Priority 3 — MEDIUM (fix in next iteration)

---

### Issue 6 — Pipe characters inside inline text break markdown table parsing

**Symptom**

The metadata line in Section 7 is an italic paragraph containing `|` as a visual separator:

```
*Author: Test Suite Bot | Title: DocExtractor Test v1.0 | Subject: Extractor QA | ...*
```

Any downstream markdown parser will misinterpret this as a table row, corrupting the output.

**Required fix**

When rendering a `<w:p>` element that is NOT a table cell, escape any `|` characters in the text content:

```python
text = text.replace('|', '\\|')
```

Alternatively, replace visual pipe separators with a safe Unicode equivalent: `·` (U+00B7) or ` — `.

Only apply this escaping outside of table cells — inside `<w:tc>` elements, pipes are the column delimiter and must remain unescaped.

---

### Issue 7 — Empty paragraphs are dropped

**Symptom**

The `▶ Empty paragraph (blank line)` test section contains a deliberately empty `<w:p>` element immediately after the label. This empty paragraph disappears in the output — the label runs directly into the next label with no gap.

**Root cause**

The extractor is likely filtering out paragraphs where `extract_text() == ""` before writing to output.

**Required fix**

Do not skip empty paragraphs. An empty `<w:p>` is a valid paragraph boundary and should produce a blank line in output. Only skip paragraphs that are structural artifacts — specifically `w:id` values `-1` and `0` in footnotes/endnotes (which are separator lines, not real content).

```python
# Wrong — drops intentional blank lines
if text.strip():
    output.append(text)

# Correct — always emit, let blank lines through
output.append(text)
output.append("")    # paragraph separator
```

---

## Priority 4 — LOW / NICE TO HAVE

---

### Issue 8 — Table of contents not extracted

**Current behaviour:** The TOC field at the top of the document produces no output.

**Why it's hard:** TOCs in OOXML are stored as `<w:sdt>` structured document tags containing `<w:fldChar>` field codes. The actual page-number-resolved text is in a cached result field that may or may not be present depending on when the file was last saved.

**Recommended approach:** Detect `<w:fldChar w:fldCharType="begin"/>` followed by `<w:instrText>` containing `TOC`. Extract the section headings from the document body itself (which you already have) and reconstruct a flat TOC as a markdown list. This is more reliable than parsing the field cache.

```markdown
**Table of Contents**

- 1. Text Formatting
- 2. Lists
- 3. Hyperlinks & Footnotes
- 4. Table
- 5. Special Characters & Unicode
- 6. Edge-Case Paragraphs
- 7. Document Metadata
```

**Impact for LLM context:** Low — the LLM can infer document structure from the headings. Deprioritise unless TOC is a stated requirement.

---

### Issue 9 — Document metadata (core.xml) not surfaced

**Current behaviour:** The docx metadata (title, author, subject, keywords, created date) stored in `docProps/core.xml` is not included in the output.

**Recommended fix:** Read `docProps/core.xml` and prepend a YAML-style metadata block to the output:

```markdown
---
title: DocExtractor Test v1.0
author: Test Suite Bot
subject: Extractor QA
keywords: test, docx, extractor, edge-cases
created: 2025-01-15
---
```

**Impact for LLM context:** Medium-high — document title, author, and date are frequently the most important metadata for classification and routing tasks.

---

## Regression test checklist

After implementing fixes, run the extractor on `doc_extractor_test.docx` and verify all of the following:

| Check | Expected result |
|---|---|
| Count of `▶` markers in output | Exactly 11, each on its own line |
| Table column count | 4 columns, header appears once |
| `[^1]` present inline | Yes |
| `[^2]` present inline | Yes |
| Footnote definitions at bottom | 2 definitions present |
| `CONFIDENTIAL` in output | Yes (from header) |
| `Not a real business document` in output | Yes (from footer) |
| `**Bold**` closes before `*Italic*` opens | Yes |
| `~~Strike~~` correctly closed | Yes |
| Pipe chars in metadata line escaped | `\|` or replaced |
| Empty paragraph produces blank line | Yes |
| Hindi `नमस्ते` preserved | Yes |
| Emoji `🚀` preserved | Yes |
| Long URL not broken | Yes |
| Nested bullets at 3 levels | Yes |

---

## What is already working — do not regress

The following are passing and should not be broken by the fixes above:

- Unicode content across all scripts (Hindi, Arabic, Chinese, Japanese, Korean, Russian, Hebrew)
- Emoji and special symbols
- External hyperlinks converted to `[text](url)` format
- Bullet list nesting (3 levels with correct indentation) — this outperforms pandoc
- Borderless layout tables — text captured correctly
- Long unbroken URLs — no wrapping
- Mixed RTL/LTR text — no reversal
- Long paragraphs — kept as single block, no line-break splitting
