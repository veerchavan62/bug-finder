import json

import pytest

from repo_agent.llm.client import Budget, Completion, FakeLLM, LLMClient, Message


def test_fake_provider_logs_completion_and_updates_budget(tmp_path) -> None:
    fake = FakeLLM([Completion(content="ok", tokens=12, cost_usd=0.002)])
    client = LLMClient(fake, tmp_path, Budget(max_tokens=3000, max_cost_usd=0.01))

    result = client.complete([Message("user", "test")], model="fake")

    assert result.content == "ok"
    record = json.loads((tmp_path / "llm.jsonl").read_text(encoding="utf-8"))
    assert record["completion"]["tokens"] == 12
    assert record["budget"]["used_cost_usd"] == 0.002


def test_budget_stops_oversized_prompt(tmp_path) -> None:
    client = LLMClient(FakeLLM([Completion(content="unused")]), tmp_path,
                       Budget(max_tokens=10, max_cost_usd=0.01))

    with pytest.raises(RuntimeError, match="budget exceeded"):
        client.complete([Message("user", "large prompt")])
