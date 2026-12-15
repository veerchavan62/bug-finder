"""Benchmark callback adapter for the built-in agent runner."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from repo_agent.models import Task
from repo_agent.run import run_one


def run_task(task: Task, mode: str, debug_loop: bool, test_patch: str) -> dict[str, Any]:
    """Run a single benchmark case without exposing its source gold patch to the agent."""
    try:
        run_dir = run_one(task, mode=mode, max_attempts=3 if debug_loop else 1,
                          run_root=Path("reports/benchmark-runs"), test_patch=test_patch)
        details = json.loads((run_dir / "trace.json").read_text(encoding="utf-8"))
        report = details["trace"]
        result = report.get("test_result") or {}
        output = str(result.get("output", "")).lower()
        failed = result.get("failed", [])
        if report.get("status") == "completed":
            category = None
        elif "patch-apply" in failed:
            category = "bad diff"
        elif "timeout" in output:
            category = "timeout"
        elif result:
            category = "tests still fail"
        else:
            category = "agent or sandbox error"
        return {"resolved": report.get("status") == "completed",
                "attempts": report.get("attempts", 0),
                "cost_usd": details.get("budget", {}).get("used_cost_usd", 0.0),
                "tokens": details.get("budget", {}).get("used_tokens", 0),
                "failure_category": category, "run_dir": str(run_dir)}
    except Exception as error:
        return {"resolved": False, "attempts": 0, "cost_usd": 0.0, "tokens": 0,
                "failure_category": "agent or sandbox error", "error": str(error)}
