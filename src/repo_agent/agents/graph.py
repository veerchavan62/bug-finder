"""Bounded orchestration for localize -> patch -> test -> debug retries."""

from __future__ import annotations

from collections.abc import Callable
from typing import TypedDict

from langgraph.graph import END, START, StateGraph

from repo_agent.agents.state import AgentState
from repo_agent.models import Patch, RunReport, Task, TestResult


class WorkflowState(TypedDict):
    state: AgentState


def run_task(task: Task, localize_fn: Callable[[AgentState], AgentState],
             patch_fn: Callable[[AgentState], Patch],
             test_fn: Callable[[Patch], TestResult],
             debug_fn: Callable[[AgentState, TestResult], str],
             run_id: str = "run", max_attempts: int = 3) -> RunReport:
    """Execute a task with a hard attempt cap and a report for either outcome."""
    attempt_limit = max(1, min(max_attempts, 3))

    def localize_node(context: WorkflowState) -> dict[str, AgentState]:
        return {"state": localize_fn(context["state"])}

    def patch_node(context: WorkflowState) -> dict[str, AgentState]:
        state = context["state"]
        state.attempt += 1
        state.patch = patch_fn(state)
        return {"state": state}

    def test_node(context: WorkflowState) -> dict[str, AgentState]:
        state = context["state"]
        assert state.patch is not None
        result = test_fn(state.patch)
        state.test_results.append(result)
        state.trace.append({"stage": "test", "attempt": state.attempt, "passed": result.passed})
        return {"state": state}

    def debug_node(context: WorkflowState) -> dict[str, AgentState]:
        state = context["state"]
        guidance = debug_fn(state, state.test_results[-1])
        state.trace.append({"stage": "debug", "guidance": guidance})
        return {"state": state}

    def route_after_test(context: WorkflowState) -> str:
        state = context["state"]
        return END if state.test_results[-1].passed or state.attempt >= attempt_limit else "debug"

    workflow = StateGraph(WorkflowState)
    workflow.add_node("localize", localize_node)
    workflow.add_node("patch", patch_node)
    workflow.add_node("test", test_node)
    workflow.add_node("debug", debug_node)
    workflow.add_edge(START, "localize")
    workflow.add_edge("localize", "patch")
    workflow.add_edge("patch", "test")
    workflow.add_conditional_edges("test", route_after_test, {"debug": "debug", END: END})
    workflow.add_edge("debug", "patch")
    result = workflow.compile().invoke({"state": AgentState(task=task)})["state"]
    final_result = result.test_results[-1]
    passed = final_result.passed
    return RunReport(run_id=run_id, task=task, status="completed" if passed else "failed",
                     attempts=result.attempt, patch=result.patch, test_result=final_result,
                     explanation="Selected tests passed." if passed else "Attempt limit reached with failing tests.",
                     trace=result.trace)
