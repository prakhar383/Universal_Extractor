"""Unit tests for the docx extractor."""
from __future__ import annotations
import pytest
from pathlib import Path

FIXTURES = Path(__file__).parent / "fixtures"


@pytest.fixture(scope="session", autouse=True)
def build_fixtures():
    from docextract.tests.create_fixtures import (
        make_clean_styled, make_lists, make_tables, make_edge_cases, make_fake_lists,
    )
    make_clean_styled()
    make_lists()
    make_tables()
    make_edge_cases()
    make_fake_lists()


def extract(name: str):
    from docextract.extractors.docx_extractor import DocxExtractor
    return DocxExtractor().extract(str(FIXTURES / name))


def test_headings_extracted():
    doc = extract("clean_styled.docx")
    from docextract.model.elements import Heading
    headings = [b for b in doc.blocks if isinstance(b, Heading)]
    assert len(headings) >= 3
    assert headings[0].level == 1
    assert "Title" in "".join(r.text for r in headings[0].content)


def test_inline_formatting():
    doc = extract("clean_styled.docx")
    from docextract.model.elements import Paragraph
    paras = [b for b in doc.blocks if isinstance(b, Paragraph)]
    all_runs = [r for p in paras for r in p.content]
    bold_runs = [r for r in all_runs if r.bold]
    italic_runs = [r for r in all_runs if r.italic]
    assert any("bold" in r.text for r in bold_runs)
    assert any("italic" in r.text for r in italic_runs)


def test_list_items():
    doc = extract("lists.docx")
    from docextract.model.elements import ListItem
    items = [b for b in doc.blocks if isinstance(b, ListItem)]
    assert len(items) >= 6
    bullets   = [i for i in items if not i.ordered]
    numbered  = [i for i in items if i.ordered]
    assert len(bullets) >= 3
    assert len(numbered) >= 3


def test_table_extracted():
    doc = extract("tables.docx")
    from docextract.model.elements import Table
    tables = [b for b in doc.blocks if isinstance(b, Table)]
    assert len(tables) >= 1
    tbl = tables[0]
    assert len(tbl.rows) == 3
    assert len(tbl.rows[0]) == 3


def test_empty_paragraphs_not_crash():
    doc = extract("edge_cases.docx")
    assert doc is not None
    assert len(doc.blocks) > 0


def test_document_order_preserved():
    doc = extract("clean_styled.docx")
    from docextract.model.elements import Heading, plain
    texts = [plain(b.content) for b in doc.blocks if isinstance(b, Heading)]
    assert texts[0].startswith("Document")
    assert texts[1].startswith("Section One")
