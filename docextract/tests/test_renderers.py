"""Unit tests for markdown and text renderers."""
from __future__ import annotations
import re
import pytest
from docextract.model.elements import (
    Document, Heading, Paragraph, ListItem, Table, Cell, WordArt,
    HorizontalRule, Run, plain,
)
from docextract.renderers.markdown_renderer import MarkdownRenderer
from docextract.renderers.text_renderer import TextRenderer


def _doc(*blocks) -> Document:
    return Document(blocks=list(blocks), source_path="test")


def _run(text, **kw) -> Run:
    return Run(text=text, **kw)


def _p(text: str) -> Paragraph:
    return Paragraph(content=[_run(text)])


def _h(level: int, text: str) -> Heading:
    return Heading(level=level, content=[_run(text)])


def _li(text: str, ordered=False, level=0, number_text=None) -> ListItem:
    return ListItem(content=[_run(text)], ordered=ordered, level=level, number_text=number_text)


def _table(*rows) -> Table:
    cells = [[Cell(blocks=[_p(c)]) for c in row] for row in rows]
    return Table(rows=cells)


# --- Markdown renderer ---

def test_md_heading():
    out = MarkdownRenderer().render(_doc(_h(1, "Hello")))
    assert out.startswith("# Hello")


def test_md_heading_levels():
    out = MarkdownRenderer().render(_doc(_h(2, "Sub"), _h(3, "Sub2")))
    assert "## Sub" in out
    assert "### Sub2" in out


def test_md_bold_italic():
    doc = _doc(Paragraph(content=[
        _run("normal "),
        _run("bold", bold=True),
        _run(" and "),
        _run("italic", italic=True),
    ]))
    out = MarkdownRenderer().render(doc)
    assert "**bold**" in out
    assert "*italic*" in out


def test_md_unordered_list():
    doc = _doc(_li("A"), _li("B"), _li("C"))
    out = MarkdownRenderer().render(doc)
    assert "- A" in out
    assert "- B" in out


def test_md_ordered_list():
    doc = _doc(_li("X", ordered=True, number_text="1."),
               _li("Y", ordered=True, number_text="2."))
    out = MarkdownRenderer().render(doc)
    assert "1." in out


def test_md_table():
    doc = _doc(_table(["H1", "H2"], ["a", "b"], ["c", "d"]))
    out = MarkdownRenderer().render(doc)
    assert "| H1 |" in out
    assert "| ---" in out
    assert "| a |" in out


def test_md_wordart():
    doc = _doc(WordArt(content=[_run("Cool Text")], source="vml"))
    out = MarkdownRenderer().render(doc)
    assert "Word Art" in out
    assert "Cool Text" in out


def test_md_hr():
    out = MarkdownRenderer().render(_doc(HorizontalRule()))
    assert "---" in out


def test_md_hyperlink():
    doc = _doc(Paragraph(content=[_run("click", hyperlink="https://example.com")]))
    out = MarkdownRenderer().render(doc)
    assert "[click](https://example.com)" in out


# --- Text renderer ---

def test_txt_h1_underline():
    out = TextRenderer().render(_doc(_h(1, "Title")))
    lines = out.splitlines()
    assert lines[0] == "Title"
    assert lines[1] == "=" * len("Title")


def test_txt_h2_underline():
    out = TextRenderer().render(_doc(_h(2, "Section")))
    lines = out.splitlines()
    assert lines[0] == "Section"
    assert lines[1] == "-" * len("Section")


def test_txt_bullet():
    out = TextRenderer().render(_doc(_li("Item")))
    assert "• Item" in out


def test_txt_ordered():
    out = TextRenderer().render(_doc(_li("Item", ordered=True, number_text="1.")))
    assert "1. Item" in out


def test_txt_table_borders():
    doc = _doc(_table(["Name", "Value"], ["foo", "bar"]))
    out = TextRenderer().render(doc)
    assert "+" in out
    assert "Name" in out
    assert "foo" in out


def test_txt_wordart():
    out = TextRenderer().render(_doc(WordArt(content=[_run("Wow")], source="drawingml")))
    assert "[WORD ART]" in out
    assert "Wow" in out


# --- No-data-loss invariant ---

def _strip_markup(text: str) -> str:
    text = re.sub(r"[#\*~`>\-=|+\[\]()\\]", "", text)
    text = re.sub(r"\s+", " ", text)
    return text.strip()


def test_no_data_loss():
    """MD and TXT must contain the same plain text."""
    doc = _doc(
        _h(1, "Title"),
        _p("A paragraph of text."),
        _li("Bullet item"),
        _li("Numbered item", ordered=True, number_text="1."),
        _table(["H1", "H2"], ["val1", "val2"]),
        WordArt(content=[_run("Art")], source="vml"),
    )
    md_plain  = _strip_markup(MarkdownRenderer().render(doc))
    txt_plain = _strip_markup(TextRenderer().render(doc))

    for word in ["Title", "paragraph", "Bullet", "Numbered", "H1", "val1", "Art"]:
        assert word in md_plain,  f"MD missing: {word}"
        assert word in txt_plain, f"TXT missing: {word}"
