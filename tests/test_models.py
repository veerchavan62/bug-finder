"""Smoke tests for the shared model contracts."""

import pytest
from pydantic import ValidationError

from repo_agent.models import Patch, RunReport, Task, TestResult


def test_models_validate_and_round_trip() -> None:
    task = Task(
        repo_url="https://github.com/example/project",
        base_commit="abcdef1234567",
        issue_text="Handle an empty input.",
        fail_tests=["tests/test_parse.py::test_empty"],
    )
    report = RunReport(
        run_id="run-1",
        task=task,
        status="completed",
        attempts=1,
        patch=Patch(diff="", files=[]),
        test_result=TestResult(passed=True),
    )

    restored = RunReport.model_validate_json(report.model_dump_json())

    assert restored == report
    assert restored.task.fail_tests == ["tests/test_parse.py::test_empty"]


def test_task_rejects_short_commit() -> None:
    with pytest.raises(ValidationError):
        Task(repo_url="https://github.com/example/project", base_commit="abc", issue_text="Bug")
