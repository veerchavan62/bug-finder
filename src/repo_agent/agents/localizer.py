"""Tool-bounded code localization."""

from __future__ import annotations

from collections.abc import Callable

from repo_agent.agents.state import AgentState


def localize(state: AgentState, search_code: Callable[[str], list[dict[str, object]]],
             hypotheses: list[str]) -> AgentState:
    state.hypotheses = hypotheses[:3]
    seen: set[str] = set()
    calls = 0
    for hypothesis in state.hypotheses:
        if calls >= 8:
            break
        for result in search_code(hypothesis)[:8]:
            calls += 1
            state.retrieved_context.append(result)
            path = str(result.get("file", ""))
            if path:
                seen.add(path)
            if calls >= 8:
                break
    state.candidate_files = sorted(seen)
    state.trace.append({"stage": "localize", "hypotheses": state.hypotheses,
                        "candidate_files": state.candidate_files})
    return state
