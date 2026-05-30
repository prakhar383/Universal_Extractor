"""
Offline OCR utility using Pytesseract + Pillow.

Windows setup (one-time):
  1. Download & install Tesseract from https://github.com/UB-Mannheim/tesseract/wiki
     Default install path: C:\\Program Files\\Tesseract-OCR\\tesseract.exe
  2. pip install pytesseract Pillow

The rest of the extractor works normally even if Tesseract is not installed —
all images become labelled stubs instead of OCR'd text.
"""
from __future__ import annotations
import hashlib
import io
import logging
import re
import struct
import subprocess
import tempfile
from pathlib import Path
from typing import Optional

log = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Lazy imports — the extractor must work even if these aren't installed
# ---------------------------------------------------------------------------
try:
    from PIL import Image, ImageFilter, ImageOps
    PIL_AVAILABLE = True
except ImportError:
    PIL_AVAILABLE = False
    log.warning("Pillow not installed. Image OCR disabled. Run: pip install Pillow")

try:
    import pytesseract
    _TESSERACT_AVAILABLE = False

    # Windows: auto-detect the UB Mannheim default install path
    import sys, os
    if sys.platform == "win32":
        _candidates = [
            r"C:\Program Files\Tesseract-OCR\tesseract.exe",
            r"C:\Program Files (x86)\Tesseract-OCR\tesseract.exe",
        ]
        for _p in _candidates:
            if os.path.isfile(_p):
                pytesseract.pytesseract.tesseract_cmd = _p
                break

    pytesseract.get_tesseract_version()
    _TESSERACT_AVAILABLE = True
except Exception:
    _TESSERACT_AVAILABLE = False
    log.warning(
        "Tesseract not found. Image OCR disabled.\n"
        "  Windows: download from https://github.com/UB-Mannheim/tesseract/wiki\n"
        "           install to 'C:\\Program Files\\Tesseract-OCR' (default path)"
    )


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------

def ocr_available() -> bool:
    return PIL_AVAILABLE and _TESSERACT_AVAILABLE


def image_hash(blob: bytes) -> str:
    return hashlib.sha256(blob).hexdigest()


def ocr_image_bytes(
    blob: bytes,
    lang: str = "eng",
    min_confidence: int = 30,
) -> str:
    """
    Run offline OCR on raw image bytes from a docx relationship.
    Returns extracted text, or "" on failure / no readable text.
    Degrades gracefully when Tesseract is not installed.
    """
    if not ocr_available() or not blob:
        return ""

    try:
        img = _load_image(blob)
    except Exception as exc:
        log.debug("Cannot load image blob: %s", exc)
        return ""

    if img is None:
        return ""

    w, h = img.size
    if w < 20 or h < 10:
        log.debug("Image too small for OCR (%dx%d) — skipped", w, h)
        return ""

    img = _preprocess(img)

    try:
        if min_confidence > 0:
            text = _ocr_with_confidence(img, lang, min_confidence)
        else:
            text = pytesseract.image_to_string(img, lang=lang).strip()
    except Exception as exc:
        log.debug("Tesseract error: %s", exc)
        return ""

    return _clean_text(text)


# ---------------------------------------------------------------------------
# Image loading
# ---------------------------------------------------------------------------

def _load_image(blob: bytes) -> Optional["Image.Image"]:
    fmt = _detect_format(blob)
    log.debug("Image format detected: %s", fmt)

    if fmt in ("PNG", "JPEG", "GIF", "BMP", "TIFF", "WEBP"):
        return Image.open(io.BytesIO(blob)).convert("RGB")

    if fmt in ("WMF", "EMF"):
        return _convert_metafile_windows(blob, fmt)

    if fmt == "SVG":
        return _rasterise_svg(blob)

    # Unknown — try PIL anyway
    try:
        return Image.open(io.BytesIO(blob)).convert("RGB")
    except Exception:
        return None


def _detect_format(blob: bytes) -> str:
    if blob[:8] == b'\x89PNG\r\n\x1a\n':
        return "PNG"
    if blob[:2] == b'\xff\xd8':
        return "JPEG"
    if blob[:6] in (b'GIF87a', b'GIF89a'):
        return "GIF"
    if blob[:2] == b'BM':
        return "BMP"
    if blob[:4] in (b'II\x2a\x00', b'MM\x00\x2a'):
        return "TIFF"
    if blob[:4] == b'RIFF' and blob[8:12] == b'WEBP':
        return "WEBP"
    if blob[:4] == b'\xd7\xcd\xc6\x9a' or blob[:2] == b'\x01\x00':
        return "WMF"
    if len(blob) >= 4 and struct.unpack('<I', blob[:4])[0] == 1:
        return "EMF"
    if blob[:4] in (b'<svg', b'<?xm'):
        return "SVG"
    return "UNKNOWN"


def _convert_metafile_windows(blob: bytes, fmt: str) -> Optional["Image.Image"]:
    """
    Convert WMF/EMF on Windows using LibreOffice if available.
    Falls back silently if LibreOffice is not installed.
    """
    import shutil
    if not shutil.which("soffice"):
        log.debug("%s conversion skipped — LibreOffice (soffice) not found", fmt)
        return None

    suffix = ".wmf" if fmt == "WMF" else ".emf"
    try:
        with tempfile.TemporaryDirectory() as tmp:
            src = Path(tmp) / f"input{suffix}"
            src.write_bytes(blob)
            result = subprocess.run(
                ["soffice", "--headless", "--norestore",
                 "--convert-to", "png", "--outdir", tmp, str(src)],
                capture_output=True, timeout=30,
            )
            out = src.with_suffix(".png")
            if result.returncode == 0 and out.exists():
                return Image.open(out).convert("RGB")
    except Exception as exc:
        log.debug("Metafile conversion failed: %s", exc)
    return None


def _rasterise_svg(blob: bytes) -> Optional["Image.Image"]:
    try:
        import cairosvg  # type: ignore
        png = cairosvg.svg2png(bytestring=blob, output_width=1200)
        return Image.open(io.BytesIO(png)).convert("RGB")
    except ImportError:
        log.debug("cairosvg not installed — SVG skipped")
    except Exception as exc:
        log.debug("SVG rasterisation failed: %s", exc)
    return None


# ---------------------------------------------------------------------------
# Pre-processing for better Tesseract accuracy
# ---------------------------------------------------------------------------

def _preprocess(img: "Image.Image") -> "Image.Image":
    img = img.convert("L")

    w, h = img.size
    if w < 800:
        scale = max(2, 800 // w)
        img = img.resize((w * scale, h * scale), Image.LANCZOS)

    img = ImageOps.autocontrast(img, cutoff=2)

    threshold = _otsu_threshold(img)
    img = img.point(lambda p: 255 if p > threshold else 0, "1").convert("L")
    img = img.filter(ImageFilter.MedianFilter(size=3))
    return img


def _otsu_threshold(img: "Image.Image") -> int:
    hist = img.histogram()
    total = sum(hist)
    if total == 0:
        return 128
    sum_all = sum(i * hist[i] for i in range(256))
    sum_bg, weight_bg, max_var, threshold = 0.0, 0, 0.0, 128
    for i in range(256):
        weight_bg += hist[i]
        if not weight_bg:
            continue
        weight_fg = total - weight_bg
        if not weight_fg:
            break
        sum_bg += i * hist[i]
        m_bg = sum_bg / weight_bg
        m_fg = (sum_all - sum_bg) / weight_fg
        var = weight_bg * weight_fg * (m_bg - m_fg) ** 2
        if var > max_var:
            max_var = var
            threshold = i
    return threshold


def _ocr_with_confidence(img: "Image.Image", lang: str, min_conf: int) -> str:
    try:
        import pandas  # noqa: F401 — needed by pytesseract for DATAFRAME output
        data = pytesseract.image_to_data(
            img, lang=lang, output_type=pytesseract.Output.DATAFRAME
        )
        confident = data[(data.conf > min_conf) & (data.conf != -1)]
        if confident.empty:
            return ""
        return " ".join(confident["text"].dropna().astype(str)).strip()
    except (ImportError, Exception):
        return pytesseract.image_to_string(img, lang=lang).strip()


def _clean_text(text: str) -> str:
    text = re.sub(r'\n{3,}', '\n\n', text)
    lines = [ln for ln in text.splitlines()
             if not re.fullmatch(r'[^\w\s]{1,3}', ln.strip())]
    return "\n".join(lines).strip()
