"""Config loading and file I/O helpers for the PDF extractor."""
from __future__ import annotations
import copy
import logging
from pathlib import Path

log = logging.getLogger(__name__)

_DEFAULT_CONFIG: dict = {
    "routing": {
        "garbled_char_ratio": 0.05,
        "min_text_chars": 50,
        "ocr_dpi": 300,
        "ocr_min_confidence": 60,
        "language": "eng",
    },
    "output": {
        "write_markdown": True,
        "write_text": True,
        "include_page_separators": True,
        "include_metadata_comments": True,
    },
    "llm": {
        "enabled": False,
        "provider": "none",
        "max_pages_per_pdf": 50,
    },
}


def load_config(config_path: str | Path | None = None) -> dict:
    """Load config.yaml, merging over built-in defaults."""
    cfg = copy.deepcopy(_DEFAULT_CONFIG)

    if config_path is None:
        config_path = Path(__file__).parent / "config.yaml"
    else:
        config_path = Path(config_path)

    if not config_path.exists():
        return cfg

    try:
        import yaml  # type: ignore
        with open(config_path, encoding="utf-8") as f:
            user_cfg = yaml.safe_load(f) or {}
        _deep_merge(cfg, user_cfg)
    except ImportError:
        log.warning("PyYAML not installed — using default PDF config. Run: pip install pyyaml")
    except Exception as exc:
        log.warning("Could not load PDF config %s: %s — using defaults", config_path, exc)

    return cfg


def _deep_merge(base: dict, override: dict) -> None:
    for k, v in override.items():
        if k in base and isinstance(base[k], dict) and isinstance(v, dict):
            _deep_merge(base[k], v)
        else:
            base[k] = v
