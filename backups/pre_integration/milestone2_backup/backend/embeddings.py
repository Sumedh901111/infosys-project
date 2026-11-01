"""
Embedding module using sentence-transformers.

Loads the ``all-MiniLM-L6-v2`` model once and reuses it across all
embedding requests.  Provides helpers for embedding document chunks
and user search queries.
"""

from __future__ import annotations

import logging
from typing import Any

import numpy as np

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
#  Model configuration
# ---------------------------------------------------------------------------

MODEL_NAME: str = "sentence-transformers/all-MiniLM-L6-v2"

# ---------------------------------------------------------------------------
#  Lazy-loaded singleton
# ---------------------------------------------------------------------------

_model = None


def _get_model():
    """Return the SentenceTransformer model, loading it on first call."""
    global _model
    if _model is not None:
        return _model

    try:
        from sentence_transformers import SentenceTransformer
    except ImportError as exc:
        raise RuntimeError(
            "sentence-transformers is not installed.  "
            "Run:  pip install sentence-transformers"
        ) from exc

    logger.info("Loading embedding model %s …", MODEL_NAME)
    try:
        _model = SentenceTransformer(MODEL_NAME)
    except Exception as exc:
        raise RuntimeError(
            f"Failed to load the embedding model '{MODEL_NAME}': {exc}"
        ) from exc

    logger.info(
        "Embedding model loaded – dimension = %d",
        _model.get_sentence_embedding_dimension(),
    )
    return _model


# ---------------------------------------------------------------------------
#  Public helpers
# ---------------------------------------------------------------------------

def get_model_name() -> str:
    """Return the model identifier string."""
    return MODEL_NAME


def get_embedding_dimension() -> int:
    """Return the dimensionality of the embedding vectors."""
    return _get_model().get_sentence_embedding_dimension()


def embed_texts(texts: list[str]) -> list[list[float]]:
    """Return a list of embedding vectors for the given texts.

    Each vector is a Python list of floats so that it is JSON-serialisable
    and compatible with ChromaDB's ``add()`` API.
    """
    if not texts:
        return []

    model = _get_model()
    embeddings: np.ndarray = model.encode(
        texts,
        show_progress_bar=False,
        normalize_embeddings=True,
        convert_to_numpy=True,
    )
    return embeddings.tolist()


def embed_query(query: str) -> list[float]:
    """Return the embedding vector for a single search query."""
    if not query or not query.strip():
        raise ValueError("Query must not be empty.")

    result = embed_texts([query])
    return result[0]


def is_model_loaded() -> bool:
    """Return True if the embedding model is already in memory."""
    return _model is not None
