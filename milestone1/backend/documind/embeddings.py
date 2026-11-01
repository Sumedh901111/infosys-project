from __future__ import annotations

import logging
from threading import Lock

import numpy as np

logger = logging.getLogger(__name__)
MODEL_NAME = "sentence-transformers/all-MiniLM-L6-v2"
_model = None
_model_lock = Lock()


def _get_model():
    global _model
    if _model is not None:
        return _model

    with _model_lock:
        if _model is not None:
            return _model
        try:
            from sentence_transformers import SentenceTransformer
        except ImportError as exc:
            raise RuntimeError("sentence-transformers is not installed. Run: pip install sentence-transformers") from exc

        logger.info("Loading embedding model %s…", MODEL_NAME)
        _model = SentenceTransformer(MODEL_NAME)
        logger.info("Embedding model loaded – dimension = %d", _model.get_sentence_embedding_dimension())
    return _model


def get_model_name() -> str:
    return MODEL_NAME


def get_embedding_dimension() -> int:
    return _get_model().get_sentence_embedding_dimension()


def embed_texts(texts: list[str]) -> list[list[float]]:
    if not texts:
        return []
    model = _get_model()
    embeddings = model.encode(texts, show_progress_bar=False, normalize_embeddings=True, convert_to_numpy=True)
    return embeddings.tolist()


def embed_query(query: str) -> list[float]:
    if not query or not query.strip():
        raise ValueError("Query must not be empty.")
    return embed_texts([query])[0]


def is_model_loaded() -> bool:
    return _model is not None
