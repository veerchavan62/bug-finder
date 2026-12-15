from repo_agent.agents.graph import run_task
from repo_agent.agents.localizer import localize
from repo_agent.agents.state import AgentState
from repo_agent.models import Patch, Task, TestResult


def test_retry_loop_stops_when_tests_pass() -> None:
    task = Task(repo_url="https://github.com/example/repo", base_commit="abcdef1234567", issue_text="bug")
    test_runs = iter([TestResult(passed=False, failed=["test_bug"], output="assertion"),
                      TestResult(passed=True)])

    report = run_task(task, lambda state: state, lambda state: Patch(diff="diff", files=["src/a.py"]),
                      lambda patch: next(test_runs), lambda state, result: "fix assertion")

    assert report.status == "completed"
    assert report.attempts == 2


def test_retry_loop_hard_caps_attempts() -> None:
    task = Task(repo_url="https://github.com/example/repo", base_commit="abcdef1234567", issue_text="bug")
    report = run_task(task, lambda state: state, lambda state: Patch(diff="", files=[]),
                      lambda patch: TestResult(passed=False, failed=["test_bug"]),
                      lambda state, result: "retry", max_attempts=9)

    assert report.status == "failed"
    assert report.attempts == 3


def test_localizer_caps_total_tool_calls() -> None:
    task = Task(repo_url="https://github.com/example/repo", base_commit="abcdef1234567", issue_text="bug")
    calls = 0

    def search(query):
        nonlocal calls
        calls += 1
        return [{"file": f"src/{calls}.py"}]

    state = localize(AgentState(task=task), search, ["first", "second", "third"])

    assert calls == 8
    assert len(state.retrieved_context) == 8
