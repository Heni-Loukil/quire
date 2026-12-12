"""Vector retrieval over source files, as an alternative to navigating the wiki.

The wiki answers what a part of a codebase does. This answers questions about
a specific file or line, where the distilled page is not enough.

Qdrant runs embedded here: it persists to a directory instead of a server, so
quire keeps its property of needing no infrastructure.
"""

from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Protocol

from pydantic import BaseModel

from quire.chunking import Chunk, chunk_repo

COLLECTION = "quire_source"
DEFAULT_MODEL = "all-MiniLM-L6-v2"
DEFAULT_TOP_K = 6


class Embedder(Protocol):
    def encode_texts(self, texts: list[str]) -> list[list[float]]: ...

    @property
    def dimensions(self) -> int: ...


class FakeEmbedder:
    """Deterministic vectors from a hash, so tests need no model download.

    Not semantic in any way. It exists so the store, the payloads and the
    search plumbing can be tested offline and in milliseconds.
    """

    def __init__(self, dimensions: int = 32) -> None:
        self._dimensions = dimensions

    @property
    def dimensions(self) -> int:
        return self._dimensions

    def encode_texts(self, texts: list[str]) -> list[list[float]]:
        vectors: list[list[float]] = []
        for text in texts:
            digest = hashlib.sha256(text.lower().encode()).digest()
            raw = [digest[i % len(digest)] / 255.0 for i in range(self._dimensions)]
            # crude bag of words signal so similar text lands nearer
            for word in text.lower().split():
                slot = int(hashlib.sha256(word.encode()).hexdigest(), 16) % self._dimensions
                raw[slot] += 1.0
            vectors.append(raw)
        return vectors


class SentenceTransformerEmbedder:
    """Local embeddings, downloaded once and cached."""

    def __init__(self, model: str = DEFAULT_MODEL) -> None:
        from sentence_transformers import SentenceTransformer

        self._model = SentenceTransformer(model)
        # renamed in sentence-transformers 5; keep working on both
        getter = getattr(self._model, "get_embedding_dimension", None)
        dimensions = getter() if getter else self._model.get_sentence_embedding_dimension()
        if dimensions is None:  # pragma: no cover - depends on the model card
            raise ValueError(f"model {model!r} does not report an embedding size")
        self._dimensions = int(dimensions)

    @property
    def dimensions(self) -> int:
        return self._dimensions

    def encode_texts(self, texts: list[str]) -> list[list[float]]:
        vectors = self._model.encode(texts, normalize_embeddings=True)
        return [list(map(float, vector)) for vector in vectors]


class Hit(BaseModel):
    chunk: Chunk
    score: float


class VectorIndex:
    """Embedded Qdrant over source chunks."""

    def __init__(self, path: Path, embedder: Embedder) -> None:
        from qdrant_client import QdrantClient

        path.mkdir(parents=True, exist_ok=True)
        self._client = QdrantClient(path=str(path))
        self._embedder = embedder

    def build(self, chunks: list[Chunk], batch: int = 128) -> int:
        """Replace the collection with these chunks. Returns how many were stored."""
        from qdrant_client.models import Distance, PointStruct, VectorParams

        if self._client.collection_exists(COLLECTION):
            self._client.delete_collection(COLLECTION)
        self._client.create_collection(
            collection_name=COLLECTION,
            vectors_config=VectorParams(
                size=self._embedder.dimensions, distance=Distance.COSINE
            ),
        )

        stored = 0
        for start in range(0, len(chunks), batch):
            window = chunks[start : start + batch]
            vectors = self._embedder.encode_texts([chunk.text for chunk in window])
            self._client.upsert(
                collection_name=COLLECTION,
                points=[
                    PointStruct(id=start + offset, vector=vector, payload=chunk.model_dump())
                    for offset, (chunk, vector) in enumerate(zip(window, vectors, strict=True))
                ],
            )
            stored += len(window)
        return stored

    def search(self, query: str, top_k: int = DEFAULT_TOP_K, repo: str | None = None) -> list[Hit]:
        from qdrant_client.models import FieldCondition, Filter, MatchValue

        condition = None
        if repo:
            condition = Filter(must=[FieldCondition(key="repo", match=MatchValue(value=repo))])

        vector = self._embedder.encode_texts([query])[0]
        response = self._client.query_points(
            collection_name=COLLECTION,
            query=vector,
            limit=top_k,
            query_filter=condition,
        )
        return [
            Hit(chunk=Chunk(**(point.payload or {})), score=point.score)
            for point in response.points
        ]


def index_repos(folder: Path, db: Path, embedder: Embedder) -> int:
    """Chunk every repository under folder and store the result."""
    from quire.git_scan import discover_repos

    chunks: list[Chunk] = []
    for repo in discover_repos(folder):
        chunks.extend(chunk_repo(repo))

    return VectorIndex(db, embedder).build(chunks)
