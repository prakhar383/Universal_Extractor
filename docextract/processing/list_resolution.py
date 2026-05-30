"""Normalise list levels and detect fake list markers in plain paragraphs."""
from __future__ import annotations
import re
from ..model.elements import Block, Paragraph, ListItem, Run, plain

_FAKE_BULLET   = re.compile(r"^([•\-\*·▪▸►◆◇○●])\s+")
_FAKE_NUMBERED = re.compile(r"^(\d+[.):]|[a-zA-Z][.):]|\([a-zA-Z\d]\))\s+")


def resolve_lists(blocks: list[Block]) -> list[Block]:
    result = _detect_fake_lists(blocks)
    result = _normalise_levels(result)
    result = _assign_number_text(result)
    return result


def _detect_fake_lists(blocks: list[Block]) -> list[Block]:
    result: list[Block] = []
    for block in blocks:
        if not isinstance(block, Paragraph):
            result.append(block)
            continue
        text = plain(block.content)
        m = _FAKE_BULLET.match(text)
        if m:
            stripped = text[m.end():]
            result.append(ListItem(content=[Run(text=stripped)], ordered=False, level=0))
            continue
        m = _FAKE_NUMBERED.match(text)
        if m:
            marker = m.group(1)
            stripped = text[m.end():]
            result.append(ListItem(content=[Run(text=stripped)], ordered=True, level=0,
                                   number_text=marker))
            continue
        result.append(block)
    return result


def _normalise_levels(blocks: list[Block]) -> list[Block]:
    # Find minimum ilvl in use and shift so lowest is 0
    items = [b for b in blocks if isinstance(b, ListItem)]
    if not items:
        return blocks
    min_level = min(b.level for b in items)
    if min_level == 0:
        return blocks
    for b in items:
        b.level -= min_level
    return blocks


def _assign_number_text(blocks: list[Block]) -> list[Block]:
    # Track counters per (level, family) to assign sequential numbers
    counters: dict[tuple[int, int], int] = {}

    # Assign a "family" id to consecutive ordered list runs at the same level
    # Simple approach: reset counter when an unordered item or non-list item interrupts
    result: list[Block] = []
    for block in blocks:
        if isinstance(block, ListItem) and block.ordered and block.number_text is None:
            key = block.level
            counters[key] = counters.get(key, 0) + 1
            # Reset deeper levels
            for k in list(counters.keys()):
                if k > key:
                    del counters[k]
            block.number_text = f"{counters[key]}."
        elif not isinstance(block, ListItem):
            counters.clear()
        result.append(block)
    return result
