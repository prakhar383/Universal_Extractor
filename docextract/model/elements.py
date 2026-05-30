from __future__ import annotations
from dataclasses import dataclass, field
from typing import Union, Literal


@dataclass
class ImageRef:
    """Internal: image anchor scraped from OOXML, not emitted as a Block."""
    r_id: str
    alt_text: str = ""
    title: str = ""
    kind: Literal["drawing", "vml"] = "drawing"


@dataclass
class ImageBlock:
    """IDM block for an embedded image — contains OCR text and/or alt text."""
    ocr_text: str = ""
    alt_text: str = ""
    title: str = ""
    source: Literal["drawing", "vml"] = "drawing"


@dataclass
class Run:
    text: str
    bold: bool = False
    italic: bool = False
    underline: bool = False
    strike: bool = False
    hyperlink: str | None = None
    superscript: bool = False
    subscript: bool = False


InlineText = list[Run]


def plain(inline: InlineText) -> str:
    return "".join(r.text for r in inline)


@dataclass
class Heading:
    level: int
    content: InlineText


@dataclass
class Paragraph:
    content: InlineText


@dataclass
class ListItem:
    content: InlineText
    ordered: bool
    level: int
    number_text: str | None = None


@dataclass
class Cell:
    blocks: list["Block"] = field(default_factory=list)
    col_span: int = 1
    row_span: int = 1
    is_merged_continuation: bool = False


@dataclass
class Table:
    rows: list[list[Cell]] = field(default_factory=list)


@dataclass
class WordArt:
    content: InlineText
    source: str  # "drawingml" | "vml" | "textbox"


@dataclass
class PageBreak:
    pass


@dataclass
class HorizontalRule:
    pass


Block = Union[Heading, Paragraph, ListItem, Table, WordArt, ImageBlock, PageBreak, HorizontalRule]


@dataclass
class Document:
    blocks: list[Block] = field(default_factory=list)
    source_path: str = ""
    metadata: dict = field(default_factory=dict)
    header_blocks: list[Block] = field(default_factory=list)
    footer_blocks: list[Block] = field(default_factory=list)
    footnotes: dict = field(default_factory=dict)  # {fn_id: InlineText}
