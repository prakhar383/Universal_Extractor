from __future__ import annotations
import re
import unicodedata


def normalise_whitespace(text: str) -> str:
    text = text.replace(" ", " ").replace("​", "")
    text = re.sub(r"[ \t]+", " ", text)
    return text


def strip_control(text: str) -> str:
    return "".join(ch for ch in text if not unicodedata.category(ch).startswith("C") or ch in "\n\t")


def slugify(text: str, max_len: int = 60) -> str:
    text = unicodedata.normalize("NFKD", text)
    text = re.sub(r"[^\w\s-]", "", text, flags=re.ASCII).strip().lower()
    text = re.sub(r"[\s_-]+", "-", text)
    return text[:max_len]


SENTENCE_END = re.compile(r"[.?!:;]\s*$")
HYPHEN_END   = re.compile(r"-$")


def ends_sentence(text: str) -> bool:
    return bool(SENTENCE_END.search(text.rstrip()))


def ends_hyphen(text: str) -> bool:
    return bool(HYPHEN_END.search(text.rstrip()))
