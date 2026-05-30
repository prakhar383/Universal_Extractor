"""Heuristic heading promotion for documents without proper heading styles."""
from __future__ import annotations
import re
from collections import Counter
from ..model.elements import Block, Paragraph, Heading, Run, plain

_SHORT_WORD_LIMIT = 12
_TERMINAL_PUNCT   = re.compile(r"[.?!,;]\s*$")
_ALL_CAPS         = re.compile(r"^[A-Z0-9\s\-–—:]+$")


def _has_native_headings(blocks: list[Block]) -> bool:
    count = sum(1 for b in blocks if isinstance(b, Heading))
    total_paras = sum(1 for b in blocks if isinstance(b, Paragraph))
    if total_paras == 0:
        return True
    return count / total_paras > 0.02


def _font_size_from_run(run: Run) -> int | None:
    # Font size info isn't in IDM (it's stripped during extraction).
    # This heuristic works purely on text properties available in the IDM.
    return None


def _looks_like_heading(text: str, bold: bool, all_bold: bool) -> bool:
    words = text.split()
    if len(words) > _SHORT_WORD_LIMIT:
        return False
    if _TERMINAL_PUNCT.search(text.strip()):
        return False
    if bold or all_bold:
        return True
    if _ALL_CAPS.match(text.strip()) and len(text.strip()) > 2:
        return True
    return False


def detect_headings(blocks: list[Block], mode: str = "auto") -> list[Block]:
    if mode == "off":
        return blocks
    if mode == "auto" and _has_native_headings(blocks):
        return blocks

    result: list[Block] = []
    # Collect candidate paragraphs that look like headings
    # Bucket by rough "emphasis" level: ALL_CAPS bold → H1, bold only → H2, ALL_CAPS → H3
    for block in blocks:
        if not isinstance(block, Paragraph):
            result.append(block)
            continue

        text = plain(block.content).strip()
        if not text:
            result.append(block)
            continue

        all_bold = all(r.bold for r in block.content if r.text.strip())
        any_bold = any(r.bold for r in block.content if r.text.strip())

        if not _looks_like_heading(text, any_bold, all_bold):
            result.append(block)
            continue

        is_caps = bool(_ALL_CAPS.match(text)) and len(text) > 2

        if is_caps and all_bold:
            level = 1
        elif all_bold:
            level = 2
        elif is_caps:
            level = 3
        else:
            level = 4

        result.append(Heading(level=level, content=block.content))

    return result
