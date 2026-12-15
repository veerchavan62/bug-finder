"""Small dependency-free BM25 index used by hybrid retrieval."""

from __future__ import annotations

import math
import re
from collections import Counter

from repo_agent.retrieval.chunker import Chunk

TOKEN = re.compile(r"[a-zA-Z_][a-zA-Z_0-9]*")


class BM25Index:
    def __init__(self, chunks: list[Chunk], k1: float = 1.5, b: float = 0.75) -> None:
        self.chunks = chunks
        self.k1 = k1
        self.b = b
        self.tokens = [Counter(t.lower() for t in TOKEN.findall(c.text)) for c in chunks]
        self.lengths = [sum(doc.values()) for doc in self.tokens]
        self.avg_length = sum(self.lengths) / len(self.lengths) if self.lengths else 0.0
        self.document_frequency = Counter(token for doc in self.tokens for token in doc)

    def search(self, query: str, k: int = 10) -> list[tuple[Chunk, float]]:
        query_tokens = set(t.lower() for t in TOKEN.findall(query))
        scores: list[tuple[Chunk, float]] = []
        count = len(self.chunks)
        for chunk, doc, length in zip(self.chunks, self.tokens, self.lengths):
            score = 0.0
            for token in query_tokens:
                tf = doc[token]
                if tf:
                    df = self.document_frequency[token]
                    idf = math.log(1 + (count - df + 0.5) / (df + 0.5))
                    norm = tf + self.k1 * (1 - self.b + self.b * length / (self.avg_length or 1))
                    score += idf * tf * (self.k1 + 1) / norm
            scores.append((chunk, score))
        return sorted(scores, key=lambda item: item[1], reverse=True)[:k]
