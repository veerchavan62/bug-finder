from __future__ import annotations

from pathlib import Path

from repo_agent.graph.builder import build_graph
from repo_agent.graph.store import neighbors
from repo_agent.ingest.parser import parse_file
from repo_agent.retrieval.bm25 import BM25Index
from repo_agent.retrieval.chunker import Chunk


def test_parser_and_graph_capture_calls(tmp_path: Path) -> None:
    source = tmp_path / "sample.py"
    source.write_text("def target():\n    return 1\n\ndef caller():\n    return target()\n", encoding="utf-8")

    parsed = parse_file(source, tmp_path)
    graph = build_graph(tmp_path)

    assert {symbol.name for symbol in parsed.symbols} == {"target", "caller"}
    assert graph.has_edge("sample.py::caller", "sample.py::target")
    assert "sample.py::target" in neighbors(graph, "sample.py::caller", edge_types={"CALLS"})


def test_test_functions_link_called_symbols(tmp_path: Path) -> None:
    source = tmp_path / "test_sample.py"
    source.write_text("def target():\n    return 1\n\ndef test_target():\n    target()\n", encoding="utf-8")

    graph = build_graph(tmp_path)

    edges = graph.get_edge_data("test_sample.py::test_target", "test_sample.py::target")
    assert edges and any(edge.get("type") == "TESTS" for edge in edges.values())


def test_bm25_ranks_matching_chunk() -> None:
    matching = Chunk("parser.py", "parse_empty", "function", 1, 4, "handle empty input")
    other = Chunk("cache.py", "load_cache", "function", 1, 4, "load cached result")

    results = BM25Index([matching, other]).search("empty input")

    assert results[0][0] == matching

