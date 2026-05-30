"""Render IDM → plain text."""
from __future__ import annotations
import textwrap
from ..model.elements import (
    Document, Block, Heading, Paragraph, ListItem, Table, WordArt, ImageBlock,
    PageBreak, HorizontalRule, plain,
)
from .base import Renderer

WRAP_WIDTH = 88


_RULE = "=" * 72


class TextRenderer(Renderer):
    def render(self, doc: Document) -> str:
        lines: list[str] = []

        if doc.metadata:
            lines.append(_RULE)
            for key, val in doc.metadata.items():
                lines.append(f"{key}: {val}")
            lines += [_RULE, ""]

        if doc.header_blocks or doc.footer_blocks:
            lines.append(_RULE)
            if doc.header_blocks:
                lines.append("HEADER")
                lines.append(_RULE)
                for block in doc.header_blocks:
                    lines.extend(self._render_block(block))
            if doc.footer_blocks:
                lines.append("FOOTER")
                lines.append(_RULE)
                for block in doc.footer_blocks:
                    lines.extend(self._render_block(block))
            lines.append(_RULE)
            lines.append("")

        for block in doc.blocks:
            lines.extend(self._render_block(block))

        if doc.footnotes:
            lines.append("")
            lines.append(_RULE)
            lines.append("FOOTNOTES")
            lines.append(_RULE)
            for fn_id, inline in doc.footnotes.items():
                fn_text = "".join(r.text for r in inline)
                lines.append(f"[^{fn_id}]: {fn_text}")

        return "\n".join(lines).rstrip() + "\n"

    def _render_block(self, block: Block) -> list[str]:
        if isinstance(block, Heading):
            text = plain(block.content)
            if block.level == 1:
                return [text, "=" * len(text), ""]
            elif block.level == 2:
                return [text, "-" * len(text), ""]
            else:
                indent = "  " * (block.level - 3)
                return [f"{indent}{text}", ""]

        if isinstance(block, Paragraph):
            text = plain(block.content)
            if not text.strip():
                return [""]  # intentional blank line separator
            # Preserve newlines by wrapping each line individually
            lines = text.split("\n")
            wrapped_lines = [textwrap.fill(line, width=WRAP_WIDTH) for line in lines]
            wrapped = "\n".join(wrapped_lines)
            return [wrapped, ""]

        if isinstance(block, ListItem):
            indent = "  " * block.level
            if block.ordered:
                marker = (block.number_text or "1.") + " "
            else:
                marker = "• "
            text = plain(block.content)
            
            # Preserve newlines in list items
            lines = text.split("\n")
            wrapped_lines = []
            for li, line in enumerate(lines):
                initial = indent + marker if li == 0 else indent + " " * len(marker)
                subsequent = indent + " " * len(marker)
                wrapped_lines.append(textwrap.fill(
                    line,
                    width=WRAP_WIDTH,
                    initial_indent=initial,
                    subsequent_indent=subsequent,
                ))
            wrapped = "\n".join(wrapped_lines)
            return [wrapped]

        if isinstance(block, Table):
            return self._render_table(block)

        if isinstance(block, WordArt):
            return [f"[WORD ART] {plain(block.content)}", ""]

        if isinstance(block, ImageBlock):
            label = block.title or block.alt_text or ""
            if block.ocr_text:
                header = f"<<< IMAGE: {label} >>>" if label else "<<< IMAGE >>>"
                return [header, f"OCR: {block.ocr_text}", "<<< END IMAGE >>>", ""]
            if label:
                return [f"[Image: {label}]", ""]
            return []

        if isinstance(block, HorizontalRule):
            return ["─" * 72, ""]

        if isinstance(block, PageBreak):
            return []

        return []

    def _render_table(self, table: Table) -> list[str]:
        if not table.rows:
            return []

        def cell_text(cell):
            parts = []
            for b in cell.blocks:
                if isinstance(b, (Paragraph, Heading)):
                    parts.append(plain(b.content))
                elif isinstance(b, ListItem):
                    parts.append(("- " if not b.ordered else "1. ") + plain(b.content))
                elif isinstance(b, Table):
                    parts.append("[nested]")
                elif isinstance(b, WordArt):
                    parts.append(plain(b.content))
            return " ".join(p for p in parts if p)

        # Build flat grid
        col_count = max(sum(c.col_span for c in row) for row in table.rows)
        grid: list[list[str]] = []
        for row in table.rows:
            cells: list[str] = []
            for c in row:
                txt = "" if c.is_merged_continuation else cell_text(c)
                cells.append(txt)
                for _ in range(c.col_span - 1):
                    cells.append("")
            while len(cells) < col_count:
                cells.append("")
            grid.append(cells[:col_count])

        # Compute column widths
        col_widths = [max(len(grid[r][c]) for r in range(len(grid))) for c in range(col_count)]
        col_widths = [max(w, 3) for w in col_widths]

        total = sum(col_widths) + 3 * col_count + 1

        # Fall back to tab-separated if very wide
        if total > 200:
            lines = []
            for row in grid:
                lines.append("\t".join(row))
            lines.append("")
            return lines

        sep = "+" + "+".join("-" * (w + 2) for w in col_widths) + "+"

        lines = [sep]
        for ri, row in enumerate(grid):
            row_str = "| " + " | ".join(cell.ljust(col_widths[ci]) for ci, cell in enumerate(row)) + " |"
            lines.append(row_str)
            if ri == 0:
                lines.append(sep)
        lines.append(sep)
        lines.append("")
        return lines
