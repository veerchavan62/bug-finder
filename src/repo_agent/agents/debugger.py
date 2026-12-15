"""Translate test output into actionable retry guidance."""

from repo_agent.models import TestResult


def debug_failure(result: TestResult, issue_text: str) -> str:
    excerpt = result.output[-3000:]
    return f"Re-read the issue and failing tests {result.failed}; revise the patch.\n{excerpt}"
