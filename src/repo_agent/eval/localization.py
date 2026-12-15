"""Measure changed-file localization hit rate for retrieval modes."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

from repo_agent.models import Task


def localization_hits(tasks: list[tuple[Task, set[str]]], retrieve: Callable[[str, int, str], list[dict[str, object]]],
                       modes: list[str], output: Path) -> dict[str, dict[str, float]]:
    counts = {mode: {"top5": 0, "top10": 0, "total": 0} for mode in modes}
    for task, gold_files in tasks:
        for mode in modes:
            results = retrieve(task.issue_text, k=10, mode=mode)
            ranked = [str(item["file"]) for item in results]
            counts[mode]["total"] += 1
            counts[mode]["top5"] += int(bool(set(ranked[:5]) & gold_files))
            counts[mode]["top10"] += int(bool(set(ranked[:10]) & gold_files))
    summary = {mode: {metric: value / max(stats["total"], 1)
                      for metric, value in stats.items() if metric != "total"}
               for mode, stats in counts.items()}
    lines = ["| Mode | Top-5 hit rate | Top-10 hit rate |", "|---|---:|---:|"]
    lines.extend(f"| {mode} | {values['top5']:.1%} | {values['top10']:.1%} |"
                 for mode, values in summary.items())
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return summary
