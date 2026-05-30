from __future__ import annotations
from dataclasses import dataclass, field


# OOXML namespace map used across extractors
NSMAP = {
    "w":   "http://schemas.openxmlformats.org/wordprocessingml/2006/main",
    "r":   "http://schemas.openxmlformats.org/officeDocument/2006/relationships",
    "wp":  "http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing",
    "a":   "http://schemas.openxmlformats.org/drawingml/2006/main",
    "pic": "http://schemas.openxmlformats.org/drawingml/2006/picture",
    "wps": "http://schemas.microsoft.com/office/word/2010/wordprocessingShape",
    "mc":  "http://schemas.openxmlformats.org/markup-compatibility/2006",
    "v":   "urn:schemas-microsoft-com:vml",
    "o":   "urn:schemas-microsoft-com:office:office",
    "w14": "http://schemas.microsoft.com/office/word/2010/wordml",
}


@dataclass
class RunOptions:
    input_dir: str = ""
    output_dir: str = "output"
    formats: list[str] = field(default_factory=lambda: ["md", "txt"])
    recursive: bool = False
    merge_lines: str = "conservative"   # off | conservative | aggressive
    heading_detection: str = "auto"     # auto | on | off
    include_headers_footers: bool = False
    include_footnotes: bool = False
    keep_section_breaks: bool = False
    gdocs_credentials: str | None = None
    gdocs_ids_file: str | None = None
    workers: int = 1
    log_level: str = "INFO"
    # OCR settings
    ocr_enabled: bool = True
    ocr_lang: str = "eng"
    ocr_min_confidence: int = 30
    ocr_skip_decorative: bool = True
