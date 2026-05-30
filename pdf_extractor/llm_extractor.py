"""
Approach 3 — LLM fallback for pages that text extraction and OCR cannot
handle reliably (complex tables, garbled encoding, charts, mixed layouts).

This module defines a clean provider interface. The user wires in their
preferred LLM by implementing LLMProvider and registering it in get_provider().
The pipeline runs fully on Approaches 1 and 2 until a provider is wired in.
"""
from __future__ import annotations
from abc import ABC, abstractmethod
from dataclasses import dataclass
from pathlib import Path


@dataclass
class LLMResult:
    markdown: str
    input_tokens: int = 0
    output_tokens: int = 0


class LLMProvider(ABC):
    """
    Interface for an LLM that can extract content from a page image.
    Implement this class for your chosen provider.
    """

    @abstractmethod
    def extract_from_page_image(
        self,
        image_path: Path,
        existing_text: str | None = None,
        instructions: str | None = None,
    ) -> LLMResult:
        """
        Send the page image (and optionally the partially-extracted text) to
        the LLM and return clean markdown.

        Args:
            image_path: path to the PNG of the page
            existing_text: text already extracted by Approach 1 or 2 (may be garbled)
            instructions: custom prompt override (from config.yaml)
        """
        ...


class NoopProvider(LLMProvider):
    """Returned when LLM is disabled — passes through whatever Python extracted."""

    def extract_from_page_image(
        self,
        image_path: Path,
        existing_text: str | None = None,
        instructions: str | None = None,
    ) -> LLMResult:
        return LLMResult(markdown=existing_text or "", input_tokens=0, output_tokens=0)


# =============================================================================
# USER FILLS THIS IN
# Uncomment and complete one of the stubs below, then register it in get_provider()
# =============================================================================

# class ClaudeProvider(LLMProvider):
#     """Example: Anthropic Claude with vision."""
#     def extract_from_page_image(self, image_path, existing_text=None, instructions=None):
#         import anthropic, base64
#         client = anthropic.Anthropic()
#         with open(image_path, "rb") as f:
#             img_b64 = base64.b64encode(f.read()).decode()
#         prompt = instructions or _DEFAULT_PROMPT
#         if existing_text:
#             prompt += f"\n\n<existing_extraction>\n{existing_text}\n</existing_extraction>"
#         msg = client.messages.create(
#             model="claude-sonnet-4-6",
#             max_tokens=4096,
#             messages=[{"role": "user", "content": [
#                 {"type": "image", "source": {"type": "base64", "media_type": "image/png", "data": img_b64}},
#                 {"type": "text", "text": prompt},
#             ]}],
#         )
#         text = msg.content[0].text
#         return LLMResult(markdown=text, input_tokens=msg.usage.input_tokens, output_tokens=msg.usage.output_tokens)

# class GeminiProvider(LLMProvider):
#     """Example: Google Gemini with vision."""
#     def extract_from_page_image(self, image_path, existing_text=None, instructions=None):
#         import google.generativeai as genai
#         from PIL import Image as PILImage
#         model = genai.GenerativeModel("gemini-1.5-pro")
#         img = PILImage.open(image_path)
#         prompt = instructions or _DEFAULT_PROMPT
#         if existing_text:
#             prompt += f"\n\n<existing_extraction>\n{existing_text}\n</existing_extraction>"
#         resp = model.generate_content([img, prompt])
#         return LLMResult(markdown=resp.text, input_tokens=0, output_tokens=0)


_DEFAULT_PROMPT = """\
You are extracting content from a single page of a PDF. The user has already
run text extraction and OCR; the partial result is shown below in
<existing_extraction> if available. The page image is attached.

Your job:
1. Produce clean, complete markdown of EVERYTHING on this page.
2. Preserve all data — tables as markdown tables, lists as lists,
   headings with proper levels. Do not summarise.
3. If existing_extraction is mostly correct, fix only its errors.
   If it is broken, ignore it and read the image directly.
4. For charts/figures, describe what is shown in a > blockquote.
5. Do not invent content not visible on the page.

Return only the markdown — no preamble, no explanation.
"""


def get_provider(name: str | None) -> LLMProvider:
    """
    Factory — returns the configured LLM provider.
    Returns NoopProvider when LLM is disabled or provider is 'none'.
    """
    if not name or name.lower() in ("none", "noop", ""):
        return NoopProvider()
    # elif name == "claude":
    #     return ClaudeProvider()
    # elif name == "gemini":
    #     return GeminiProvider()
    raise NotImplementedError(
        f"LLM provider '{name}' is not wired up yet. "
        f"Implement it in pdf_extractor/llm_extractor.py."
    )
