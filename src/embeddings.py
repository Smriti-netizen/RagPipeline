from __future__ import annotations

import math
import os
from typing import Any


class LocalEmbedder:
    def __init__(self, model_name: str = "BAAI/bge-small-en-v1.5"):
        self.model_name = model_name
        self._backend: str | None = None
        self._model: Any = None
        self.available = False
        
        # Check for low memory mode (e.g. Render Free Tier with 512MB RAM)
        if os.getenv("LOW_MEMORY_MODE", "").lower() in ("true", "1", "yes"):
            return

        self._try_load()

    def _try_load(self):
        try:
            from fastembed import TextEmbedding
            self._model = TextEmbedding(model_name=self.model_name)
            self._backend = "fastembed"
            self.available = True
            return
        except Exception:
            pass

        try:
            from sentence_transformers import SentenceTransformer
            fallback = "all-MiniLM-L6-v2"
            self._model = SentenceTransformer(fallback)
            self.model_name = fallback
            self._backend = "sentence-transformers"
            self.available = True
        except Exception:
            self._model = None
            self._backend = None
            self.available = False

    def encode(self, texts: list[str]) -> list[list[float]]:
        if not self.available or not self._model or not texts:
            return []

        if self._backend == "fastembed":
            return [list(vec) for vec in self._model.embed(texts)]

        if self._backend == "sentence-transformers":
            return self._model.encode(texts, normalize_embeddings=True).tolist()

        return []

    @staticmethod
    def cosine(a: list[float], b: list[float]) -> float:
        if not a or not b or len(a) != len(b):
            return 0.0
        dot = sum(x * y for x, y in zip(a, b))
        norm_a = math.sqrt(sum(x * x for x in a))
        norm_b = math.sqrt(sum(y * y for y in b))
        if norm_a == 0 or norm_b == 0:
            return 0.0
        return dot / (norm_a * norm_b)

    def status(self) -> dict[str, str | bool]:
        return {
            "available": self.available,
            "backend": self._backend or "none",
            "model": self.model_name if self.available else "lexical-only",
        }
