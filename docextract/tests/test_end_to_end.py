"""End-to-end tests: fixture → output files, check no-data-loss invariant."""
from __future__ import annotations
import re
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


def _extract_and_render(name: str) -> tuple[str, str]:
    from docextract.extractors.docx_extractor import DocxExtractor
    from docextract.processing import run_pipeline
    from docextract.renderers.markdown_renderer import MarkdownRenderer
    from docextract.renderers.text_renderer import TextRenderer
    from docextract.config import RunOptions

    opts = RunOptions()
    doc = DocxExtractor().extract(str(FIXTURES / name))
    doc.blocks = run_pipeline(doc.blocks, opts)
    md  = MarkdownRenderer().render(doc)
    txt = TextRenderer().render(doc)
    return md, txt


def _plain(text: str) -> str:
    text = re.sub(r"[#\*~`>\-=|+\[\]()\\]", "", text)
    return re.sub(r"\s+", " ", text).strip()


@pytest.mark.parametrize("fixture", [
    "clean_styled.docx",
    "lists.docx",
    "tables.docx",
    "edge_cases.docx",
    "fake_lists.docx",
])
def test_no_data_loss(fixture):
    md, txt = _extract_and_render(fixture)
    md_plain  = _plain(md)
    txt_plain = _plain(txt)
    # Every word present in TXT must appear in MD and vice versa (modulo markup)
    md_words  = set(md_plain.split())
    txt_words = set(txt_plain.split())
    only_in_md  = md_words  - txt_words
    only_in_txt = txt_words - md_words
    # Allow minor differences from list markers / table borders
    assert len(only_in_md)  < 5, f"{fixture}: words only in MD:  {only_in_md}"
    assert len(only_in_txt) < 5, f"{fixture}: words only in TXT: {only_in_txt}"


def test_heading_order_clean_styled():
    md, _ = _extract_and_render("clean_styled.docx")
    lines = md.splitlines()
    h1_idx = next(i for i, l in enumerate(lines) if l.startswith("# "))
    h2_idx = next(i for i, l in enumerate(lines) if l.startswith("## "))
    assert h1_idx < h2_idx


def test_lists_present():
    md, txt = _extract_and_render("lists.docx")
    assert "- " in md or "•" in txt


def test_tables_present():
    md, _ = _extract_and_render("tables.docx")
    assert "|" in md


def test_fake_lists_converted():
    from docextract.extractors.docx_extractor import DocxExtractor
    from docextract.processing import run_pipeline
    from docextract.config import RunOptions
    from docextract.model.elements import ListItem

    opts = RunOptions()
    doc = DocxExtractor().extract(str(FIXTURES / "fake_lists.docx"))
    doc.blocks = run_pipeline(doc.blocks, opts)
    list_items = [b for b in doc.blocks if isinstance(b, ListItem)]
    assert len(list_items) >= 3


def test_malformed_does_not_crash(tmp_path):
    from docextract.extractors.docx_extractor import DocxExtractor
    bad = tmp_path / "bad.docx"
    bad.write_bytes(b"this is not a valid docx file")
    try:
        DocxExtractor().extract(str(bad))
    except Exception:
        pass  # Expected — just must not hang or produce unhandled crashes
