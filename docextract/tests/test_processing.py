"""Unit tests for the processing layer."""
from __future__ import annotations
import pytest
from docextract.model.elements import Paragraph, ListItem, Heading, PageBreak, HorizontalRule, Run, plain


def p(text: str, bold: bool = False) -> Paragraph:
    return Paragraph(content=[Run(text=text, bold=bold)])


def li(text: str, ordered: bool = False, level: int = 0) -> ListItem:
    return ListItem(content=[Run(text=text)], ordered=ordered, level=level)


# --- cleanup ---

def test_cleanup_drops_empty():
    from docextract.processing.cleanup import cleanup
    blocks = [p(""), p("  "), p("hello")]
    result = cleanup(blocks)
    assert len(result) == 1
    assert plain(result[0].content) == "hello"


def test_cleanup_drops_page_breaks_by_default():
    from docextract.processing.cleanup import cleanup
    blocks = [p("before"), PageBreak(), p("after")]
    result = cleanup(blocks)
    assert not any(isinstance(b, PageBreak) for b in result)


def test_cleanup_keeps_section_breaks_as_hr():
    from docextract.processing.cleanup import cleanup
    blocks = [p("before"), PageBreak(), p("after")]
    result = cleanup(blocks, keep_section_breaks=True)
    assert any(isinstance(b, HorizontalRule) for b in result)


# --- line_merge ---

def test_line_merge_joins_split_lines():
    from docextract.processing.line_merge import merge_lines
    blocks = [p("The quick brown"), p("fox jumps")]
    result = merge_lines(blocks, mode="conservative")
    assert len(result) == 1
    assert "quick brown fox" in plain(result[0].content)


def test_line_merge_does_not_join_after_sentence_end():
    from docextract.processing.line_merge import merge_lines
    blocks = [p("First sentence."), p("Second sentence.")]
    result = merge_lines(blocks, mode="conservative")
    assert len(result) == 2


def test_line_merge_hyphen_join():
    from docextract.processing.line_merge import merge_lines
    blocks = [p("extra-"), p("ordinary")]
    result = merge_lines(blocks, mode="conservative")
    assert len(result) == 1
    assert "extraordinary" in plain(result[0].content)


# --- heading_detection ---

def test_heading_detection_promotes_short_bold():
    from docextract.processing.heading_detection import detect_headings
    blocks = [p("INTRODUCTION", bold=True), p("Some body text here that is long enough.")]
    result = detect_headings(blocks, mode="on")
    assert isinstance(result[0], Heading)
    assert isinstance(result[1], Paragraph)


def test_heading_detection_off_leaves_unchanged():
    from docextract.processing.heading_detection import detect_headings
    blocks = [p("INTRODUCTION", bold=True)]
    result = detect_headings(blocks, mode="off")
    assert isinstance(result[0], Paragraph)


# --- list_resolution ---

def test_fake_bullet_detected():
    from docextract.processing.list_resolution import resolve_lists
    blocks = [p("• Item one"), p("• Item two")]
    result = resolve_lists(blocks)
    assert all(isinstance(b, ListItem) for b in result)
    assert all(not b.ordered for b in result)


def test_fake_numbered_detected():
    from docextract.processing.list_resolution import resolve_lists
    blocks = [p("1. First"), p("2. Second")]
    result = resolve_lists(blocks)
    assert all(isinstance(b, ListItem) for b in result)
    assert all(b.ordered for b in result)


def test_number_text_assigned():
    from docextract.processing.list_resolution import resolve_lists
    blocks = [li("A", ordered=True), li("B", ordered=True)]
    result = resolve_lists(blocks)
    ordered = [b for b in result if isinstance(b, ListItem) and b.ordered]
    assert ordered[0].number_text == "1."
    assert ordered[1].number_text == "2."
