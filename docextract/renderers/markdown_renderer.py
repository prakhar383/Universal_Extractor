"""Render IDM → Markdown."""
from __future__ import annotations
import re
from ..model.elements import (
    Document, Block, Heading, Paragraph, ListItem, Table, WordArt, ImageBlock,
    PageBreak, HorizontalRule, Run, InlineText, plain,
)
from .base import Renderer

_MD_SPECIAL = re.compile(r"([\\`*_|])")


def _escape(text: str) -> str:
    return _MD_SPECIAL.sub(r"\\\1", text)


def _wrap(text: str, open_m: str, close_m: str) -> str:
    """Wrap non-whitespace content in markers; keep surrounding spaces outside."""
    if not text.strip():
        return text
    leading  = text[: len(text) - len(text.lstrip())]
    trailing = text[len(text.rstrip()):]
    return f"{leading}{open_m}{text.strip()}{close_m}{trailing}"


def _render_run(run: Run) -> str:
    text = _escape(run.text)
    text = text.replace("\n", "  \n")
    if run.hyperlink:
        text = f"[{text}]({run.hyperlink})"
    if run.superscript:
        text = _wrap(text, "<sup>", "</sup>")
    elif run.subscript:
        text = _wrap(text, "<sub>", "</sub>")
    if run.underline and not run.hyperlink:
        text = _wrap(text, "<u>", "</u>")
    if run.strike:
        text = _wrap(text, "~~", "~~")
    if run.bold and run.italic:
        text = _wrap(text, "***", "***")
    elif run.bold:
        text = _wrap(text, "**", "**")
    elif run.italic:
        text = _wrap(text, "*", "*")
    return text


def _render_inline(inline: InlineText) -> str:
    return "".join(_render_run(r) for r in inline)


def _cell_text(blocks: list[Block]) -> str:
    parts = []
    for b in blocks:
        if isinstance(b, (Paragraph, Heading)):
            parts.append(_render_inline(b.content))
        elif isinstance(b, ListItem):
            parts.append(("- " if not b.ordered else "1. ") + _render_inline(b.content))
        elif isinstance(b, Table):
            parts.append("[nested table]")
        elif isinstance(b, WordArt):
            parts.append(plain(b.content))
    return " ".join(p for p in parts if p)


class MarkdownRenderer(Renderer):
    def render(self, doc: Document) -> str:
        lines: list[str] = []

        if doc.metadata:
            lines.append("---")
            for key, val in doc.metadata.items():
                lines.append(f"{key}: {val}")
            lines += ["---", ""]

        if doc.header_blocks or doc.footer_blocks:
            lines.append("---")
            lines.append("")
            if doc.header_blocks:
                lines.append("**Header**")
                lines.append("")
                for block in doc.header_blocks:
                    lines.extend(self._render_block(block))
            if doc.footer_blocks:
                lines.append("**Footer**")
                lines.append("")
                for block in doc.footer_blocks:
                    lines.extend(self._render_block(block))
            lines.append("---")
            lines.append("")

        for block in doc.blocks:
            lines.extend(self._render_block(block))

        if doc.footnotes:
            lines.append("")
            for fn_id, inline in doc.footnotes.items():
                lines.append(f"[^{fn_id}]: {_render_inline(inline)}")

        return "\n".join(lines).rstrip() + "\n"

    def _render_block(self, block: Block) -> list[str]:
        if isinstance(block, Heading):
            return [f"{'#' * block.level} {_render_inline(block.content)}", ""]

        if isinstance(block, Paragraph):
            text = _render_inline(block.content)
            if not text.strip():
                return [""]  # intentional blank line separator
            return [text, ""]

        if isinstance(block, ListItem):
            indent = "    " * block.level
            marker = "1." if block.ordered else "-"
            return [f"{indent}{marker} {_render_inline(block.content)}"]

        if isinstance(block, Table):
            return self._render_table(block)

        if isinstance(block, WordArt):
            return [f"> **[Word Art]** {_render_inline(block.content)}", ""]

        if isinstance(block, ImageBlock):
            return self._render_image_block(block)

        if isinstance(block, HorizontalRule):
            return ["---", ""]

        if isinstance(block, PageBreak):
            return []

        return []

    def _render_image_block(self, block: ImageBlock) -> list[str]:
        label = block.title or block.alt_text or "Image"
        if block.ocr_text:
            return [f"> **[Image: {_escape(label)}]**", f"> {_escape(block.ocr_text)}", ""]
        if block.alt_text or block.title:
            return [f"> **[Image: {_escape(label)}]**", ""]
        return []

    def _render_table(self, table: Table) -> list[str]:
        if not table.rows:
            return []
        lines: list[str] = []
        col_count = max(
            sum(c.col_span for c in row) for row in table.rows
        )

        def row_to_cells(row):
            cells = []
            for c in row:
                if c.is_merged_continuation:
                    cells.append("")
                else:
                    cells.append(_cell_text(c.blocks).replace("\n", " "))
                for _ in range(c.col_span - 1):
                    cells.append("")
            while len(cells) < col_count:
                cells.append("")
            return cells[:col_count]

        header_cells = row_to_cells(table.rows[0])
        lines.append("| " + " | ".join(header_cells) + " |")
        lines.append("| " + " | ".join("---" for _ in range(col_count)) + " |")
        for row in table.rows[1:]:
            lines.append("| " + " | ".join(row_to_cells(row)) + " |")
        lines.append("")
        return lines
