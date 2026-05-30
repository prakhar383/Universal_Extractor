from __future__ import annotations
from abc import ABC, abstractmethod
from ..model.elements import Document


class Extractor(ABC):
    @abstractmethod
    def extract(self, source: str) -> Document:
        """Extract content from a file path or document ID into a Document."""
