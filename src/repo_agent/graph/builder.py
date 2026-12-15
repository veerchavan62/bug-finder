"""Construct a best-effort NetworkX graph from parsed Python code."""

from __future__ import annotations

import argparse
from pathlib import Path

import networkx as nx

from repo_agent.ingest.parser import parse_repository


def build_graph(root: Path) -> nx.MultiDiGraph:
    """Build file, class, function, and test nodes with definition and reference edges."""
    graph = nx.MultiDiGraph()
    parsed = parse_repository(root)
    symbols_by_name: dict[str, list[str]] = {}
    classes: list[tuple[str, str, tuple[str, ...]]] = []
    for file in parsed:
        graph.add_node(file.path, kind="file", path=file.path)
        test_file = "/test" in file.path.lower() or file.path.lower().startswith("test")
        for symbol in file.symbols:
            node_id = f"{file.path}::{symbol.name}"
            kind = "test" if test_file and symbol.kind == "function" and symbol.name.split(".")[-1].startswith("test") else symbol.kind
            graph.add_node(node_id, kind=kind, file=file.path, name=symbol.name, signature=symbol.signature,
                           docstring=symbol.docstring, start_line=symbol.start_line, end_line=symbol.end_line)
            graph.add_edge(file.path, node_id, type="DEFINES")
            symbols_by_name.setdefault(symbol.name.split(".")[-1], []).append(node_id)
            if symbol.kind == "class":
                classes.append((node_id, symbol.name, symbol.bases))
    for source, _, bases in classes:
        for base in bases:
            for target in symbols_by_name.get(base.split(".")[-1], []):
                graph.add_edge(source, target, type="INHERITS")
    for file in parsed:
        for imported in file.imports:
            for target in parsed:
                module = target.path.removesuffix(".py").replace("/", ".")
                if imported.strip(".") == module:
                    graph.add_edge(file.path, target.path, type="IMPORTS")
        for call in file.calls:
            candidates = symbols_by_name.get(call.callee, [])
            caller_id = f"{file.path}::{call.caller}" if call.caller else file.path
            for target in candidates:
                graph.add_edge(caller_id, target, type="CALLS", unresolved=False, line=call.line)
            if not candidates:
                unresolved_id = f"unresolved::{call.callee}"
                graph.add_node(unresolved_id, kind="unresolved", name=call.callee)
                graph.add_edge(caller_id, unresolved_id, type="CALLS", unresolved=True, line=call.line)
        if file.path.lower().startswith("test") or "/test" in file.path.lower():
            for symbol in file.symbols:
                test_node = f"{file.path}::{symbol.name}"
                if graph.nodes[test_node].get("kind") != "test":
                    continue
                # Snapshot CALLS edges before adding TESTS edges to the same node.
                for _, target, data in list(graph.out_edges(test_node, data=True)):
                    if data.get("type") == "CALLS" and not data.get("unresolved"):
                        graph.add_edge(test_node, target, type="TESTS")
    return graph


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("path", type=Path)
    root = parser.parse_args().path
    graph = build_graph(root)
    print(f"nodes={graph.number_of_nodes()} edges={graph.number_of_edges()}")


if __name__ == "__main__":
    main()
