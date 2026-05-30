"""
Token counting for reporting LLM usage estimates.
Uses tiktoken cl100k_base as a cross-model estimator.
Falls back to a character-ratio estimate if tiktoken is not installed.
"""
from __future__ import annotations
import logging

log = logging.getLogger(__name__)

# Approximate tokens per page image sent to a vision LLM (Claude pricing baseline)
_IMAGE_TOKEN_ESTIMATE = 1_600


def count_tokens(text: str) -> int:
    """Count tokens in a string using tiktoken cl100k_base."""
    if not text:
        return 0
    try:
        import tiktoken
        encoder = tiktoken.get_encoding("cl100k_base")
        return len(encoder.encode(text))
    except ImportError:
        # Rough fallback: ~4 chars per token
        return max(1, len(text) // 4)
    except Exception as exc:
        log.debug("tiktoken error: %s — using char estimate", exc)
        return max(1, len(text) // 4)


def count_output_tokens(pages) -> int:
    """Total output tokens across all extracted pages."""
    return sum(count_tokens(p.text) for p in pages)


def llm_input_token_estimate(n_image_pages: int, text_context: str = "") -> int:
    """
    Estimate tokens sent TO the LLM:
      - Each image page ≈ 1,600 tokens (vision input estimate)
      - Plus any text context (existing extraction) passed alongside
    """
    image_tokens = n_image_pages * _IMAGE_TOKEN_ESTIMATE
    text_tokens = count_tokens(text_context) if text_context else 0
    return image_tokens + text_tokens
