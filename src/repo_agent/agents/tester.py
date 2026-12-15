"""Apply a validated patch and run selected tests through the sandbox."""

from pathlib import Path

from repo_agent.agents.patcher import validate_patch
from repo_agent.models import Patch, Task, TestResult
from repo_agent.sandbox.runner import apply_patch, run_tests


def test_patch(workspace: Path, task: Task, patch: Patch, timeout: int = 300) -> TestResult:
    validate_patch(workspace, patch)
    if not apply_patch(workspace, patch.diff):
        return TestResult(passed=False, failed=["patch-apply"], output="git apply --check rejected patch")
    return run_tests(workspace, task.fail_tests + task.pass_tests, timeout)
