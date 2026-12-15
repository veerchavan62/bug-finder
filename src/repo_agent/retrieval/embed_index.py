"""Persistent ChromaDB vector index with pluggable local embeddings."""

from __future__ import annotations

import hashlib
import math
import re
from pathlib import Path
from typing import Protocol

from repo_agent.retrieval.chunker import Chunk


class Embedder(Protocol):
    def __call__(self, texts: list[str]) -> list[list[float]]: ...


class HashEmbedder:
    """Deterministic feature-hash fallback; use a semantic embedder for real evaluations."""

    def __init__(self, dimensions: int = 384) -> None:
        self.dimensions = dimensions

    def __call__(self, texts: list[str]) -> list[list[float]]:
        vectors: list[list[float]] = []
        for text in texts:
            vector = [0.0] * self.dimensions
            for token in re.findall(r"[a-zA-Z_][a-zA-Z_0-9]*", text.lower()):
                digest = hashlib.sha256(token.encode()).digest()
                index = int.from_bytes(digest[:4], "big") % self.dimensions
                vector[index] += 1.0 if digest[4] % 2 else -1.0
            norm = math.sqrt(sum(value * value for value in vector)) or 1.0
            vectors.append([value / norm for value in vector])
        return vectors


class ChromaIndex:
    def __init__(self, path: Path, collection: str = "repo-agent", embedder: Embedder | None = None) -> None:
        try:
            import chromadb
        except ImportError as error:
            raise RuntimeError("Install the vector extra to use ChromaDB") from error
        self.embedder = embedder or HashEmbedder()
        self.collection = chromadb.PersistentClient(path=str(path)).get_or_create_collection(collection)

    def add(self, chunks: list[Chunk]) -> None:
        if not chunks:
            return
        ids = [hashlib.sha256(f"{c.file}:{c.symbol}".encode()).hexdigest() for c in chunks]
        self.collection.upsert(ids=ids, documents=[c.text for c in chunks],
                               embeddings=self.embedder([c.text for c in chunks]),
                               metadatas=[{"file": c.file, "symbol": c.symbol,
                                           "kind": c.kind, "start_line": c.start_line,
                                           "end_line": c.end_line} for c in chunks])

    def search(self, query: str, k: int = 10) -> list[Chunk]:
        if self.collection.count() == 0:
            return []
        result = self.collection.query(query_embeddings=self.embedder([query]), n_results=k)
        chunks = []
        for metadata, text in zip(result["metadatas"][0], result["documents"][0]):
            chunks.append(Chunk(file=metadata["file"], symbol=metadata["symbol"], kind=metadata["kind"],
                                start_line=metadata["start_line"], end_line=metadata["end_line"], text=text))
        return chunks
