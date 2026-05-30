"""
Run this script once to generate the test fixture .docx files.
Usage:  python -m docextract.tests.create_fixtures
"""
from __future__ import annotations
from pathlib import Path
import docx
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.shared import Pt, RGBColor

FIXTURES = Path(__file__).parent / "fixtures"
FIXTURES.mkdir(exist_ok=True)


def make_clean_styled() -> None:
    doc = docx.Document()
    doc.add_heading("Document Title", level=1)
    doc.add_heading("Section One", level=2)
    p = doc.add_paragraph()
    run = p.add_run("This is ")
    run2 = p.add_run("bold")
    run2.bold = True
    run3 = p.add_run(" and ")
    run4 = p.add_run("italic")
    run4.italic = True
    run5 = p.add_run(" text.")
    doc.add_heading("Section Two", level=2)
    doc.add_paragraph("A normal paragraph with some content.")
    doc.save(FIXTURES / "clean_styled.docx")


def make_lists() -> None:
    doc = docx.Document()
    doc.add_heading("List Document", level=1)
    doc.add_paragraph("Bullet one", style="List Bullet")
    doc.add_paragraph("Bullet two", style="List Bullet")
    doc.add_paragraph("Bullet three", style="List Bullet")
    doc.add_paragraph("Number one", style="List Number")
    doc.add_paragraph("Number two", style="List Number")
    doc.add_paragraph("Number three", style="List Number")
    doc.save(FIXTURES / "lists.docx")


def make_tables() -> None:
    doc = docx.Document()
    doc.add_heading("Tables Document", level=1)
    table = doc.add_table(rows=3, cols=3)
    table.style = "Table Grid"
    for i, row in enumerate(table.rows):
        for j, cell in enumerate(row.cells):
            cell.text = f"R{i}C{j}"
    doc.save(FIXTURES / "tables.docx")


def make_edge_cases() -> None:
    doc = docx.Document()
    doc.add_heading("Edge Cases", level=1)
    doc.add_paragraph("")  # empty paragraph
    doc.add_paragraph("  ")  # whitespace-only
    doc.add_paragraph("Normal paragraph.")
    doc.add_paragraph("Another paragraph.")
    doc.save(FIXTURES / "edge_cases.docx")


def make_fake_lists() -> None:
    """Simulate PDF-converted files where list markers are literal text."""
    doc = docx.Document()
    doc.add_heading("Fake Lists", level=1)
    doc.add_paragraph("• Item one")
    doc.add_paragraph("• Item two")
    doc.add_paragraph("• Item three")
    doc.add_paragraph("1. First numbered")
    doc.add_paragraph("2. Second numbered")
    doc.save(FIXTURES / "fake_lists.docx")


if __name__ == "__main__":
    make_clean_styled()
    make_lists()
    make_tables()
    make_edge_cases()
    make_fake_lists()
    print(f"Fixtures written to {FIXTURES}")
