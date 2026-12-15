"""CLI compatibility module for building and optionally saving a graph."""

from __future__ import annotations

import argparse
import subprocess
from pathlib import Path

from repo_agent.graph.builder import build_graph
from repo_agent.graph.store import GraphStore


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("path", type=Path)
    parser.add_argument("--repo", default="local")
    parser.add_argument("--commit")
    parser.add_argument("--store", type=Path, default=Path(".cache/graphs"))
    args = parser.parse_args()
    graph = build_graph(args.path)
    commit = args.commit or subprocess.run(["git", "-C", str(args.path), "rev-parse", "HEAD"],
                                           capture_output=True, text=True).stdout.strip() or "working-tree"
    GraphStore(args.store).save(args.repo, commit, graph)
    print(f"nodes={graph.number_of_nodes()} edges={graph.number_of_edges()} key={args.repo}@{commit}")


if __name__ == "__main__":
    main()
