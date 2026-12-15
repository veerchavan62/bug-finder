"""Run one task locally while executing repository tests only in Docker."""

from __future__ import annotations

import argparse
import json
import os
import re
import time
from pathlib import Path
from uuid import uuid4

from repo_agent.agents.graph import run_task
from repo_agent.agents.patcher import validate_patch
from repo_agent.agents.state import AgentState
from repo_agent.llm.client import Budget, LLMClient, Message, OpenAICompatibleProvider, Provider
from repo_agent.models import Patch, Task, TestResult
from repo_agent.retrieval.chunker import chunk_repository
from repo_agent.retrieval.embed_index import ChromaIndex
from repo_agent.retrieval.retriever import Retriever
from repo_agent.sandbox.runner import (apply_patch, cleanup_workspace, install_dependencies,
                                       prepare_workspace, run_tests)


def run_one(task: Task, mode: str = "hybrid+graph", max_attempts: int = 3,
            run_root: Path = Path("runs"), test_patch: str = "",
            provider: Provider | None = None, budget: Budget | None = None) -> Path:
    started = time.monotonic()
    run_id = str(uuid4())
    run_dir = run_root / run_id
    run_dir.mkdir(parents=True, exist_ok=True)
    client = LLMClient(provider or OpenAICompatibleProvider(), run_dir, budget=budget)
    workspace = prepare_workspace(task)
    try:
        install_dependencies(workspace)
        # The indexer reads source only; it never imports or executes benchmark code.
        from repo_agent.graph.builder import build_graph
        graph = build_graph(workspace)
        chunks = chunk_repository(workspace)
        vector_index = ChromaIndex(run_dir / "chroma")
        vector_index.add(chunks)
        retriever = Retriever(chunks, graph, vector_search=vector_index)
        base_commit = task.base_commit

        def localizer(state: AgentState) -> AgentState:
            state.budget = client.budget
            model = os.getenv("OPENAI_MODEL", "gpt-4.1-mini")
            results = [] if mode == "no-retrieval" else retriever.retrieve(task.issue_text, 10, mode)
            state.retrieved_context = results
            state.candidate_files = list(dict.fromkeys(str(item["file"]) for item in results))
            def search_code(query: str) -> list[dict[str, object]]:
                return retriever.retrieve(query, 8, mode if mode != "no-retrieval" else "hybrid")

            def read_file(file: str, start: int = 1, end: int = 200) -> str:
                target = (workspace / file).resolve()
                if not target.is_relative_to(workspace.resolve()) or not target.is_file():
                    return "File is unavailable"
                return "\n".join(target.read_text(encoding="utf-8").splitlines()[max(0, start - 1):end])[:12_000]

            def symbol_info(file: str, symbol: str) -> dict[str, object]:
                for chunk in chunks:
                    if chunk.file == file and chunk.symbol == symbol:
                        return {"file": file, "symbol": symbol, "text": chunk.text}
                return {"error": "Symbol not found"}

            def graph_lookup(file: str, symbol: str, direction: str) -> list[str]:
                node = f"{file}::{symbol}"
                if node not in graph:
                    return []
                edges = graph.in_edges(node, data=True) if direction == "callers" else graph.out_edges(node, data=True)
                return [str(source if direction == "callers" else target)
                        for source, target, data in edges if data.get("type") == "CALLS"][:30]

            tool_defs = [
                {"type": "function", "function": {"name": "search_code", "description": "Search implementation symbols",
                 "parameters": {"type": "object", "properties": {"query": {"type": "string"}}, "required": ["query"]}}},
                {"type": "function", "function": {"name": "get_symbol", "description": "Read a parsed symbol",
                 "parameters": {"type": "object", "properties": {"file": {"type": "string"}, "symbol": {"type": "string"}}, "required": ["file", "symbol"]}}},
                {"type": "function", "function": {"name": "read_file", "description": "Read a bounded line range",
                 "parameters": {"type": "object", "properties": {"file": {"type": "string"}, "start": {"type": "integer"}, "end": {"type": "integer"}}, "required": ["file"]}}},
                *[{"type": "function", "function": {"name": name, "description": f"Find direct {direction} in the code graph",
                   "parameters": {"type": "object", "properties": {"file": {"type": "string"}, "symbol": {"type": "string"}}, "required": ["file", "symbol"]}}}
                  for name, direction in (("get_callers", "callers"), ("get_callees", "callees"))],
            ]
            messages = [Message("system", "Use code tools to investigate the issue. Call no more than eight tools. Finish with up to three concise hypotheses and file candidates."),
                        Message("user", task.issue_text)]
            if mode == "no-retrieval":
                answer = client.complete([Message("system", "Suggest up to three plausible causes from the issue text only."),
                                          Message("user", task.issue_text)], model=model)
                state.hypotheses = [line.strip(" -*\t") for line in answer.content.splitlines() if line.strip()][:3]
                state.trace.append({"stage": "localize", "candidates": [], "hypotheses": state.hypotheses})
                return state
            tool_count = 0
            for _ in range(9):
                answer = client.complete(messages, tools=tool_defs, model=model)
                if not answer.tool_calls:
                    state.hypotheses = [line.strip(" -*\t") for line in answer.content.splitlines() if line.strip()][:3]
                    break
                calls = answer.tool_calls[:max(0, 8 - tool_count)]
                if not calls:
                    break
                messages.append(Message("assistant", answer.content, tool_calls=calls))
                for call in calls:
                    name = str(call.get("name", ""))
                    args = call.get("arguments", {})
                    if not isinstance(args, dict):
                        args = {}
                    if name == "search_code":
                        result = search_code(str(args.get("query", task.issue_text)))
                        for item in result:
                            path = str(item.get("file", ""))
                            if path and path not in state.candidate_files:
                                state.candidate_files.append(path)
                    elif name == "get_symbol":
                        result = symbol_info(str(args.get("file", "")), str(args.get("symbol", "")))
                    elif name == "read_file":
                        result = read_file(str(args.get("file", "")), int(args.get("start", 1)), int(args.get("end", 200)))
                    elif name in {"get_callers", "get_callees"}:
                        direction = "callers" if name == "get_callers" else "callees"
                        result = graph_lookup(str(args.get("file", "")), str(args.get("symbol", "")), direction)
                    else:
                        result = "Unknown tool"
                    messages.append(Message("tool", json.dumps(result), tool_call_id=str(call.get("id", "")), name=name))
                    tool_count += 1
                    state.trace.append({"stage": "tool", "name": name})
                if tool_count >= 8:
                    messages.append(Message("system", "Stop calling tools and return hypotheses now."))
            state.hypotheses = state.hypotheses[:3]
            state.trace.append({"stage": "localize", "candidates": results, "hypotheses": state.hypotheses})
            return state

        def patcher(state: AgentState) -> Patch:
            model = os.getenv("OPENAI_MODEL", "gpt-4.1-mini")
            paths = state.candidate_files or ["issue context only"]
            context = []
            for path in state.candidate_files[:10]:
                file_path = (workspace / path).resolve()
                if file_path.is_relative_to(workspace.resolve()) and file_path.is_file():
                    context.append(f"### {path}\n{file_path.read_text(encoding='utf-8')[:20_000]}")
            messages = [Message("system", "Return a unified git diff only. Change implementation files only; never edit tests."),
                        Message("user", f"Issue:\n{task.issue_text}\n\nHypotheses:\n{state.hypotheses}\n"
                                 f"\nPrevious test output:\n{state.trace[-1] if state.trace and state.trace[-1].get('stage') == 'debug' else ''}"
                                 f"\nCandidate files: {paths}\n\nCode:\n" + "\n".join(context))]
            diff = client.complete(messages, model=model).content
            files = sorted(set(re.findall(r"^(?:\+\+\+|---) [ab]/(.+)$", diff, re.M)))
            patch = Patch(diff=diff, files=[name for name in files if name != "/dev/null"])
            try:
                validate_patch(workspace, patch)
            except ValueError as error:
                repaired = client.complete([Message("system", "Repair the diff format and return a unified diff only."),
                                            Message("user", f"Validation error: {error}\n\nDiff:\n{diff}")],
                                           model=model).content
                files = sorted(set(re.findall(r"^(?:\+\+\+|---) [ab]/(.+)$", repaired, re.M)))
                patch = Patch(diff=repaired, files=[name for name in files if name != "/dev/null"])
                validate_patch(workspace, patch)
            return patch

        def tester(patch: Patch) -> TestResult:
            # Every attempt begins at the pinned task revision.
            import subprocess
            subprocess.run(["git", "-C", str(workspace), "reset", "--hard", base_commit],
                           check=True, capture_output=True)
            subprocess.run(["git", "-C", str(workspace), "clean", "-fd"], check=True, capture_output=True)
            try:
                if test_patch and not apply_patch(workspace, test_patch):
                    return TestResult(passed=False, failed=["hidden-tests-apply"],
                                      output="Evaluation test patch did not apply")
                if not apply_patch(workspace, patch.diff):
                    return TestResult(passed=False, failed=["patch-apply"], output="Patch did not apply")
                remaining = client.budget.max_seconds - (time.monotonic() - client.budget.started_at)
                if remaining <= 0:
                    return TestResult(passed=False, failed=["timeout"], output="Run time budget exceeded")
                return run_tests(workspace, task.fail_tests + task.pass_tests,
                                 timeout=max(1, min(300, int(remaining))))
            except Exception as error:
                return TestResult(passed=False, failed=["test-runner"], output=str(error))

        def debugger(state: AgentState, result: TestResult) -> str:
            model = os.getenv("OPENAI_MODEL", "gpt-4.1-mini")
            guidance = client.complete([Message("system", "Explain why this patch failed and give concise guidance; do not write code."),
                                        Message("user", f"Issue:\n{task.issue_text}\n\nPatch:\n{state.patch.diff if state.patch else ''}"
                                        f"\n\nFailure:\n{result.output[-8000:]}")], model=model).content
            return guidance

        report = run_task(task, localizer, patcher, tester, debugger, run_id=run_id, max_attempts=max_attempts)
        (run_dir / "patch.diff").write_text(report.patch.diff if report.patch else "", encoding="utf-8")
        (run_dir / "trace.json").write_text(json.dumps({"trace": report.model_dump(mode="json"),
                                                       "budget": client.budget.__dict__}, indent=2), encoding="utf-8")
        test_output = report.test_result.output[-8000:] if report.test_result else "No test result"
        failed = ", ".join(report.test_result.failed) if report.test_result else ""
        summary = (f"# Run {run_id}\n\nStatus: **{report.status}**\n\nAttempts: {report.attempts}\n\n"
                   f"Elapsed seconds: {time.monotonic() - started:.1f}\n\n"
                   f"Tokens: {client.budget.used_tokens}\n\nCost: ${client.budget.used_cost_usd:.6f}\n\n"
                   f"{report.explanation}\n\nTests passed: {report.test_result.passed if report.test_result else False}\n\n"
                   f"Failed tests: {failed}\n\n## Test output\n\n```text\n{test_output}\n```\n\n"
                   "Patch: see `patch.diff`. Full agent trace: see `trace.json`.\n")
        (run_dir / "report.md").write_text(summary, encoding="utf-8")
        return run_dir
    finally:
        cleanup_workspace(workspace)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--task", required=True, help="JSONL task file or task-id filename in data/tasks; optional #row index")
    parser.add_argument("--mode", choices=["no-retrieval", "vector", "hybrid", "hybrid+graph"], default="hybrid+graph")
    args = parser.parse_args()
    task_arg, _, row = args.task.partition("#")
    task_index = int(row or 0)
    task_path = Path(task_arg)
    if not task_path.exists():
        task_path = Path("data/tasks") / f"{task_arg}.jsonl"
    rows = task_path.read_text(encoding="utf-8").splitlines()
    task = Task.model_validate_json(rows[task_index])
    gold_name = task_path.name.removesuffix(".validated.jsonl") + ".gold.jsonl"
    if not task_path.name.endswith(".validated.jsonl"):
        gold_name = task_path.name.removesuffix(".jsonl") + ".gold.jsonl"
    gold_path = task_path.with_name(gold_name)
    test_patch = ""
    if gold_path.exists():
        gold_records = {item["task_id"]: item for item in
                        map(json.loads, gold_path.read_text(encoding="utf-8").splitlines())}
        test_patch = gold_records.get(task.task_id, {}).get("test_patch", "")
    print(run_one(task, mode=args.mode, test_patch=test_patch))


if __name__ == "__main__":
    main()

