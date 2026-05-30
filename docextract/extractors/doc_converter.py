"""Convert legacy .doc files to .docx via LibreOffice."""
from __future__ import annotations
import logging
import shutil
import subprocess
import tempfile
from pathlib import Path

log = logging.getLogger(__name__)


def libreoffice_available() -> bool:
    return shutil.which("soffice") is not None


def convert_doc_to_docx(doc_path: str) -> str | None:
    """Convert a .doc file to .docx in a temp directory. Returns the .docx path or None on failure."""
    if not libreoffice_available():
        log.warning("LibreOffice (soffice) not found — cannot convert %s", doc_path)
        return None
    tmp = tempfile.mkdtemp(prefix="docextract_")
    try:
        result = subprocess.run(
            ["soffice", "--headless", "--convert-to", "docx", "--outdir", tmp, doc_path],
            capture_output=True, text=True, timeout=120,
        )
        if result.returncode != 0:
            log.error("LibreOffice conversion failed for %s:\n%s", doc_path, result.stderr)
            return None
        stem = Path(doc_path).stem
        out = Path(tmp) / f"{stem}.docx"
        if out.exists():
            return str(out)
        # LibreOffice may place it with a slightly different name
        candidates = list(Path(tmp).glob("*.docx"))
        if candidates:
            return str(candidates[0])
        log.error("LibreOffice ran but produced no .docx for %s", doc_path)
        return None
    except subprocess.TimeoutExpired:
        log.error("LibreOffice timed out converting %s", doc_path)
        return None
    except Exception as exc:
        log.error("LibreOffice conversion error for %s: %s", doc_path, exc)
        return None
