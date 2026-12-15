"""Run evaluator-supplied agents against validated JSONL tasks."""

from __future__ import annotations

import argparse
import importlib
import json
import time
from pathlib import Path
from typing import Any, Callable

from repo_agent.models import Task

MODES = ["no-retrieval", "vector", "hybrid", "hybrid+graph"]


def load_runner(spec: str) -> Callable[[Task, str, bool, str], dict[str, Any]]:
    module_name, function_name = spec.split(":", 1)
    return getattr(importlib.import_module(module_name), function_name)


def run_benchmark(tasks_path: Path, runner: Callable[[Task, str, bool, str], dict[str, Any]],
                  output: Path, modes: list[str] | None = None) -> list[dict[str, Any]]:
    modes = modes or MODES
    existing = []
    if output.exists():
        existing = [json.loads(line) for line in output.read_text(encoding="utf-8").splitlines() if line]
    completed = {(str(r["task_id"]), r["mode"], r["debug_loop"]) for r in existing}
    if tasks_path.name.endswith(".validated.jsonl"):
        gold_name = tasks_path.name.removesuffix(".validated.jsonl") + ".gold.jsonl"
    else:
        gold_name = tasks_path.name.removesuffix(".jsonl") + ".gold.jsonl"
    gold_path = tasks_path.with_name(gold_name)
    gold = {item["task_id"]: item for item in
            map(json.loads, gold_path.read_text(encoding="utf-8").splitlines())} if gold_path.exists() else {}
    output.parent.mkdir(parents=True, exist_ok=True)
    results = list(existing)
    with output.open("a", encoding="utf-8") as stream:
        for index, line in enumerate(tasks_path.read_text(encoding="utf-8").splitlines()):
            if not line.strip():
                continue
            task = Task.model_validate_json(line)
            task_id = task.task_id or str(index)
            for mode in modes:
                for debug_loop in (False, True):
                    key = (task_id, mode, debug_loop)
                    if key in completed:
                        continue
                    start = time.monotonic()
                    outcome = runner(task, mode, debug_loop, gold.get(task_id, {}).get("test_patch", ""))
                    record = {"task_id": task_id, "mode": mode, "debug_loop": debug_loop,
                              "elapsed_seconds": time.monotonic() - start, **outcome}
                    stream.write(json.dumps(record) + "\n")
                    stream.flush()
                    results.append(record)
    return results


def summarize(results: list[dict[str, Any]], destination: Path) -> None:
    groups: dict[tuple[str, bool], list[dict[str, Any]]] = {}
    for item in results:
        groups.setdefault((item["mode"], item["debug_loop"]), []).append(item)
    lines = ["| Retrieval | Debug loop | Resolved | Avg attempts | Avg cost | Avg seconds |",
             "|---|---:|---:|---:|---:|---:|"]
    for (mode, debug), rows in sorted(groups.items()):
        total = len(rows) or 1
        resolved = sum(bool(row.get("resolved")) for row in rows) / total
        attempts = sum(float(row.get("attempts", 0)) for row in rows) / total
        cost = sum(float(row.get("cost_usd", 0)) for row in rows) / total
        elapsed = sum(float(row.get("elapsed_seconds", 0)) for row in rows) / total
        lines.append(f"| {mode} | {debug} | {resolved:.1%} | {attempts:.2f} | ${cost:.4f} | {elapsed:.1f} |")
    failures: dict[str, int] = {}
    for item in results:
        category = item.get("failure_category")
        if category:
            failures[category] = failures.get(category, 0) + 1
    if failures:
        lines.extend(["", "Failure categories:", ""])
        lines.extend(f"- {category}: {count}" for category, count in sorted(failures.items()))
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_text("\n".join(lines) + "\n", encoding="utf-8")


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--tasks", type=Path, required=True)
    parser.add_argument("--runner", required=True, help="Python function module:function")
    parser.add_argument("--output", type=Path, default=Path("reports/results.jsonl"))
    args = parser.parse_args()
    results = run_benchmark(args.tasks, load_runner(args.runner), args.output)
    summarize(results, Path("reports/summary.md"))


if __name__ == "__main__":
    main()
