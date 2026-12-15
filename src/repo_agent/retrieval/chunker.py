"""Create one searchable text chunk per parsed function or class."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from pathlib import Path

from repo_agent.ingest.parser import parse_repository


@dataclass(frozen=True)
class Chunk:
    file: str
    symbol: str
    kind: str
    start_line: int
    end_line: int
    text: str


def chunk_repository(root: Path) -> list[Chunk]:
    chunks: list[Chunk] = []
    for parsed in parse_repository(root):
        if "/tests/" in f"/{parsed.path.lower()}/" or Path(parsed.path).name.startswith("test_"):
            continue
        source_lines = (root / parsed.path).read_text(encoding="utf-8").splitlines()
        for symbol in parsed.symbols:
            start, end = symbol.start_line, symbol.end_line
            text = "\n".join(source_lines[start - 1:end])
            chunks.append(Chunk(parsed.path, symbol.name, symbol.kind, start, end,
                                f"{symbol.name}\n{symbol.signature}\n{symbol.docstring}\n{text}"))
    return chunks


def chunk_to_dict(chunk: Chunk) -> dict[str, object]:
    return asdict(chunk)
