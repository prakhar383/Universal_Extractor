from .cleanup import cleanup
from .line_merge import merge_lines
from .heading_detection import detect_headings
from .list_resolution import resolve_lists


def run_pipeline(blocks, opts):
    """Run all processing steps in order."""
    blocks = cleanup(blocks, keep_section_breaks=opts.keep_section_breaks)
    blocks = resolve_lists(blocks)
    if opts.merge_lines != "off":
        blocks = merge_lines(blocks, mode=opts.merge_lines)
    blocks = detect_headings(blocks, mode=opts.heading_detection)
    return blocks
