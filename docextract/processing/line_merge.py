"""Re-join lines split by PDF-to-Word conversion."""
from __future__ import annotations
import re
from ..model.elements import Block, Paragraph, Run, plain
from ..utils.textutils import ends_sentence, ends_hyphen

_LIST_MARKER = re.compile(r"^(\s*)([-•*]|\d+[.)]\s|\(?[a-zA-Z]\))")
_UPPER_START  = re.compile(r"^[A-Z][A-Z\s]{3,}$")  # ALL-CAPS fragment
_SECTION_MARKER = re.compile(r"^[▶►▷→•·◦◆◇■□▪▫❖✦✧★☆]")
_TIMESTAMP_OR_LOG = re.compile(
    r"("
    r"^\s*\[?\d{1,2}:\d{2}(:\d{2})?(\.\d{3})?\]?"
    r"|^\s*\d{1,2}:\d{2}(:\d{2})?(\.\d{3})?\s*-->"
    r"|^\s*\d+$"
    r")"
)


def _is_heading_like(text: str) -> bool:
    stripped = text.strip()
    return bool(_UPPER_START.match(stripped)) or bool(_SECTION_MARKER.match(stripped))


def _is_timestamp_or_log(text: str) -> bool:
    return bool(_TIMESTAMP_OR_LOG.search(text.strip()))


def _merge_two(a: Paragraph, b: Paragraph) -> Paragraph:
    a_text = plain(a.content)
    b_text = plain(b.content)
    if ends_hyphen(a_text):
        # join without space, remove trailing hyphen
        merged_text = a_text.rstrip()[:-1] + b_text
        return Paragraph(content=[Run(text=merged_text)])
    return Paragraph(content=a.content + [Run(text=" ")] + b.content)


def merge_lines(blocks: list[Block], mode: str = "conservative") -> list[Block]:
    if mode == "off":
        return blocks

    result: list[Block] = []
    i = 0
    while i < len(blocks):
        block = blocks[i]

        if not isinstance(block, Paragraph):
            result.append(block)
            i += 1
            continue

        # Look ahead for consecutive Paragraphs to merge
        current = block
        while i + 1 < len(blocks):
            nxt = blocks[i + 1]
            if not isinstance(nxt, Paragraph):
                break
            a_text = plain(current.content)
            b_text = plain(nxt.content)

            if not a_text.strip() or not b_text.strip():
                break
            if b_text.strip() and b_text.strip()[0].isupper():
                break
            if ends_sentence(a_text):
                break
            if _list_marker_start(b_text):
                break
            if _is_heading_like(a_text):
                break
            if _is_heading_like(b_text) and mode == "conservative":
                break
            if _is_timestamp_or_log(a_text) or _is_timestamp_or_log(b_text):
                break

            current = _merge_two(current, nxt)
            i += 1

        result.append(current)
        i += 1

    return result


def _list_marker_start(text: str) -> bool:
    return bool(_LIST_MARKER.match(text))
