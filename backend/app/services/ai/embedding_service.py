"""Configurable multilingual embedding service using Sentence Transformers."""

import hashlib
import math
from typing import Optional

from app.core.config import get_settings
from app.core.logging import get_logger

logger = get_logger(__name__)


class MultilingualEmbeddingService:
    """Generates dense vector embeddings locally for multilingual & code-switched text."""

    def __init__(self, model_name: Optional[str] = None) -> None:
        settings = get_settings()
        self.model_name = model_name or settings.embedding_model
        self._model = None
        self._dimension = 768

    def _load_model(self) -> None:
        if self._model is not None:
            return
        try:
            from sentence_transformers import SentenceTransformer

            self._model = SentenceTransformer(self.model_name)
            dim = self._model.get_sentence_embedding_dimension()
            if dim:
                self._dimension = dim
        except ImportError:
            logger.warning(
                "sentence_transformers_not_installed",
                model=self.model_name,
                fallback="deterministic_local_hash_projection",
            )
            self._model = False

    @property
    def dimension(self) -> int:
        return self._dimension

    def embed_texts(self, texts: list[str]) -> list[list[float]]:
        """Embed a list of texts locally."""
        self._load_model()
        if self._model:
            vectors = self._model.encode(texts, normalize_embeddings=True)
            return [v.tolist() for v in vectors]

        # Deterministic lightweight fallback when sentence-transformers is not installed
        results: list[list[float]] = []
        for text in texts:
            vec = [0.0] * self._dimension
            for token in text.lower().split():
                digest = hashlib.sha256(token.encode("utf-8")).digest()
                idx = int.from_bytes(digest[:4], "big") % self._dimension
                sign = 1.0 if (digest[4] & 1) == 0 else -1.0
                vec[idx] += sign
            norm = math.sqrt(sum(x * x for x in vec)) or 1.0
            results.append([x / norm for x in vec])
        return results
