"""Drop empties, collapse blank runs, remove page breaks, normalise whitespace."""
from __future__ import annotations
import re
from ..model.elements import Block, Paragraph, ListItem, PageBreak, HorizontalRule, Run, plain


_NBSPS = re.compile(r"[           ​]")
_MULTI_SPACE = re.compile(r" {2,}")


def _clean_run(run: Run) -> Run:
    text = _NBSPS.sub(" ", run.text)
    text = _MULTI_SPACE.sub(" ", text)
    return Run(
        text=text,
        bold=run.bold,
        italic=run.italic,
        underline=run.underline,
        strike=run.strike,
        hyperlink=run.hyperlink,
    )


def _clean_inline(runs):
    return [_clean_run(r) for r in runs]


def cleanup(
    blocks: list[Block],
    keep_section_breaks: bool = False,
) -> list[Block]:
    result: list[Block] = []
    prev_blank = False
    seen_content = False

    for block in blocks:
        if isinstance(block, PageBreak):
            if keep_section_breaks:
                result.append(HorizontalRule())
            continue

        if isinstance(block, (Paragraph, ListItem)):
            cleaned = _clean_inline(block.content)
            text = plain(cleaned).strip()
            if not text:
                if not prev_blank and seen_content:
                    prev_blank = True
                    result.append(Paragraph(content=[]))  # one blank-line separator
                continue
            prev_blank = False
            seen_content = True
            block.content = cleaned
            result.append(block)
            continue

        prev_blank = False
        result.append(block)

    return result
