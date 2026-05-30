"""
Stitches per-page ExtractionResult objects into final .md and .txt files.

Improvements over v1:
- Page separators are blank lines instead of --- (less visual noise when reading)
- HTML comments kept (invisible in rendered markdown, useful for debugging)
- Heading levels normalised: if the file already has an H1 title (the filename),
  any H1 in the body is shifted down so sections don't clash with the title
- Consecutive blank lines collapsed to at most 2
- Header/footer section only emitted when there is something meaningful to show
"""
from __future__ import annotations
import re

from .text_extractor import ExtractionResult


def build_markdown(
    filename: str,
    pages: list[ExtractionResult],
    include_page_separators: bool = True,
    include_metadata_comments: bool = True,
    header_footer_section: list[str] | None = None,
) -> str:
    """
    Build a complete markdown document from per-page results.

    Structure:
      # <filename>
      <!-- Document headers / footers -->   (only when present)
      <H/F texts as blockquote>
      <blank line>
      <!-- page 1 — approach: text — confidence: 0.96 -->
      <content>
      <blank line between pages>
      ...
    """
    parts: list[str] = [f"# {filename}"]

    if header_footer_section:
        parts.append("")
        parts.append("<!-- Document headers / footers (deduplicated, shown once) -->")
        # Render H/F as a blockquote so they're visually distinct but not intrusive
        for hf in header_footer_section:
            parts.append(f"> {hf}")
        parts.append("")
        parts.append("---")

    for i, page in enumerate(pages, start=1):
        parts.append("")  # blank line before each page block

        if include_metadata_comments:
            parts.append(
                f"<!-- page {i} | approach: {page.approach}"
                f" | confidence: {page.confidence:.2f} -->"
            )

        content = page.markdown.strip() if page.markdown else ""

        if content:
            # Normalise heading levels so body H1s don't clash with the file title
            content = _shift_headings_if_needed(content)
            parts.append(content)
        else:
            parts.append(f"<!-- page {i} — empty -->")

        # Separator between pages: a single blank line is enough for human
        # reading; the HTML comments already create a visual anchor.
        # A hard --- separator is only added when explicitly requested AND
        # there are more pages to follow.
        if include_page_separators and i < len(pages):
            parts.append("")
            parts.append("---")

    raw = "\n".join(parts)
    return _normalize_blank_lines(raw)


def build_plaintext(pages: list[ExtractionResult]) -> str:
    """Return plain text: page content joined by separators, markdown stripped."""
    sections = [p.text.strip() for p in pages if p.text and p.text.strip()]
    combined = "\n\n---\n\n".join(sections)
    return _strip_markdown(combined)


# ---------------------------------------------------------------------------
# Internal helpers
# ---------------------------------------------------------------------------

def _shift_headings_if_needed(content: str) -> str:
    """
    If the body content contains any H1 headings (# text), shift ALL heading
    levels down by one (H1 -> H2, H2 -> H3, ..., H5 -> H6, H6 unchanged).

    This prevents body H1s from visually competing with the file-title H1
    at the top of the document.
    """
    if not re.search(r"^#\s", content, re.MULTILINE):
        return content  # no H1 in body — nothing to do

    def _shift(m: re.Match) -> str:
        hashes = m.group(1)
        rest   = m.group(2)
        # Cap at H6
        new_level = min(len(hashes) + 1, 6)
        return "#" * new_level + rest

    return re.sub(r"^(#{1,6})([ \t])", _shift, content, flags=re.MULTILINE)


def _normalize_blank_lines(text: str) -> str:
    """Collapse runs of 3+ blank lines down to 2."""
    return re.sub(r"\n{3,}", "\n\n", text)


def _strip_markdown(text: str) -> str:
    """Remove markdown syntax for plain-text output."""
    # Remove HTML comments (page metadata)
    text = re.sub(r"<!--.*?-->", "", text, flags=re.DOTALL)
    # Remove blockquote markers
    text = re.sub(r"^>\s?", "", text, flags=re.MULTILINE)
    # Remove heading markers
    text = re.sub(r"^#{1,6}\s+", "", text, flags=re.MULTILINE)
    # Remove bold / italic markers
    text = re.sub(r"\*{1,3}(.*?)\*{1,3}", r"\1", text)
    text = re.sub(r"_{1,3}(.*?)_{1,3}", r"\1", text)
    # Remove table separator rows (|---|)
    text = re.sub(r"^\|[-| :]+\|$", "", text, flags=re.MULTILINE)
    # Replace pipe chars from table cells with spaces
    text = re.sub(r"\|", " ", text)
    # Collapse multiple spaces
    text = re.sub(r" {2,}", " ", text)
    # Collapse 3+ blank lines
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()
