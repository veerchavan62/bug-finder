"""Persist and query NetworkX graphs by repository and revision."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Iterable, cast

import networkx as nx


class GraphStore:
    """Filesystem-backed graph cache with safe path keys and typed edge filtering."""

    def __init__(self, root: Path) -> None:
        self.root = root

    def _path(self, repo: str, commit: str) -> Path:
        key = hashlib.sha256(f"{repo}@{commit}".encode()).hexdigest()
        return self.root / f"{key}.json"

    def save(self, repo: str, commit: str, graph: nx.MultiDiGraph) -> None:
        path = self._path(repo, commit)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(nx.node_link_data(graph, edges="edges")), encoding="utf-8")

    def load(self, repo: str, commit: str) -> nx.MultiDiGraph:
        graph_data = json.loads(self._path(repo, commit).read_text(encoding="utf-8"))
        graph = cast(nx.MultiDiGraph, nx.node_link_graph(graph_data, directed=True, multigraph=True, edges="edges"))
        if not isinstance(graph, nx.MultiDiGraph):
            raise TypeError("Stored graph has an unexpected format")
        return graph


def neighbors(graph: nx.MultiDiGraph, node: str, hops: int = 1,
              edge_types: Iterable[str] | None = None) -> set[str]:
    """Return nodes reachable in at most ``hops`` over selected edge types."""
    allowed = set(edge_types) if edge_types is not None else None
    seen, frontier = {node}, {node}
    for _ in range(hops):
        next_frontier: set[str] = set()
        for current in frontier:
            for _, target, data in graph.out_edges(current, data=True):
                if allowed is None or data.get("type") in allowed:
                    if target not in seen:
                        next_frontier.add(target)
        seen.update(next_frontier)
        frontier = next_frontier
    return seen - {node}
