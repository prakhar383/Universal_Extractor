from __future__ import annotations
from abc import ABC, abstractmethod
from ..model.elements import Document


class Renderer(ABC):
    @abstractmethod
    def render(self, doc: Document) -> str:
        """Render a Document to a string."""
