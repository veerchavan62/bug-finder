"""Combine lexical/vector retrieval and graph expansion."""

from __future__ import annotations

from collections import defaultdict
from typing import Protocol

import networkx as nx

from repo_agent.graph.store import neighbors
from repo_agent.retrieval.bm25 import BM25Index
from repo_agent.retrieval.chunker import Chunk


class VectorIndex(Protocol):
    def search(self, query: str, k: int = 10) -> list[Chunk]: ...


class Retriever:
    """Rank code symbols with BM25 and optional caller-supplied vector scores."""

    def __init__(self, chunks: list[Chunk], graph: nx.MultiDiGraph,
                 vector_search: VectorIndex | Callable[[str, int], list[Chunk]] | None = None) -> None:
        self.chunks = chunks
        self.graph = graph
        self.bm25 = BM25Index(chunks)
        self.vector_search = vector_search

    def retrieve(self, query: str, k: int = 10, mode: str = "hybrid") -> list[dict[str, object]]:
        if mode not in {"vector", "hybrid", "hybrid+graph"}:
            raise ValueError(f"Unsupported retrieval mode: {mode}")
        if mode != "no-retrieval" and self.vector_search is None:
            raise RuntimeError("Configure a vector index before running vector or hybrid retrieval")
        rankings: list[list[Chunk]] = []
        bm25 = [item[0] for item in self.bm25.search(query, max(k, 20))]
        if mode != "vector":
            rankings.append(bm25)
        if self.vector_search is not None:
            if callable(self.vector_search):
                rankings.append(self.vector_search(query, max(k, 20)))
            else:
                rankings.append(self.vector_search.search(query, k=max(k, 20)))
        scores: dict[tuple[str, str], float] = defaultdict(float)
        by_key = {(c.file, c.symbol): c for c in self.chunks}
        for ranking in rankings:
            for rank, chunk in enumerate(ranking, 1):
                scores[(chunk.file, chunk.symbol)] += 1 / (60 + rank)
        if mode == "hybrid+graph":
            seeds = sorted(scores.items(), key=lambda pair: pair[1], reverse=True)[:k]
            for (file, symbol), score in seeds:
                node = f"{file}::{symbol}"
                for nearby in neighbors(self.graph, node, hops=2, edge_types={"CALLS", "IMPORTS", "TESTS"}):
                    attrs = self.graph.nodes[nearby]
                    if attrs.get("kind") == "file":
                        imported_file = str(attrs.get("path", nearby))
                        for key in by_key:
                            if key[0] == imported_file:
                                scores[key] += score * 0.5
                    else:
                        key = (str(attrs.get("file", "")), str(attrs.get("name", "")))
                        if key in by_key:
                            scores[key] += score * 0.5
        output = []
        for (file, symbol), score in sorted(scores.items(), key=lambda pair: pair[1], reverse=True)[:k]:
            chunk = by_key[(file, symbol)]
            output.append({"file": file, "symbol": symbol, "score": score,
                           "reason": f"Matched issue terms in {file}:{chunk.start_line}"})
        return output
