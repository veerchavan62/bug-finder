"""Run state shared by agent stages."""

from __future__ import annotations

from dataclasses import dataclass, field

from repo_agent.llm.client import Budget
from repo_agent.models import Patch, Task, TestResult


@dataclass
class AgentState:
    task: Task
    retrieved_context: list[dict[str, object]] = field(default_factory=list)
    hypotheses: list[str] = field(default_factory=list)
    candidate_files: list[str] = field(default_factory=list)
    patch: Patch | None = None
    test_results: list[TestResult] = field(default_factory=list)
    attempt: int = 0
    budget: Budget = field(default_factory=Budget)
    trace: list[dict[str, object]] = field(default_factory=list)
