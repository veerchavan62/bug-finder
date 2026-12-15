"""Provider-independent completion interface with budgets, retries, and call logs."""

from __future__ import annotations

import json
import os
import time
from urllib.request import Request, urlopen
from dataclasses import dataclass, field
from pathlib import Path
from typing import Protocol
from uuid import uuid4


@dataclass(frozen=True)
class Message:
    role: str
    content: str
    name: str | None = None
    tool_call_id: str | None = None
    tool_calls: list[dict[str, object]] | None = None

    def as_payload(self) -> dict[str, object]:
        return {key: value for key, value in self.__dict__.items() if value is not None}


@dataclass
class Budget:
    max_tokens: int = 20_000
    max_cost_usd: float = 2.0
    max_seconds: float = 1_800.0
    used_tokens: int = 0
    used_cost_usd: float = 0.0
    started_at: float = field(default_factory=time.monotonic)

    def reserve(self, tokens: int, cost: float = 0.0) -> None:
        if time.monotonic() - self.started_at > self.max_seconds:
            raise RuntimeError("LLM run time budget exceeded")
        if self.used_tokens + tokens > self.max_tokens or self.used_cost_usd + cost > self.max_cost_usd:
            raise RuntimeError("LLM run budget exceeded")
        self.used_tokens += tokens
        self.used_cost_usd += cost


@dataclass(frozen=True)
class Completion:
    content: str
    tool_calls: list[dict[str, object]] = field(default_factory=list)
    tokens: int = 0
    cost_usd: float = 0.0


class Provider(Protocol):
    def complete(self, messages: list[Message], tools: list[dict[str, object]] | None,
                 model: str) -> Completion: ...


class LLMClient:
    def __init__(self, provider: Provider, run_dir: Path, budget: Budget | None = None) -> None:
        self.provider = provider
        self.run_dir = run_dir
        self.budget = budget or Budget()
        self.run_dir.mkdir(parents=True, exist_ok=True)
        self.log_path = self.run_dir / "llm.jsonl"

    def complete(self, messages: list[Message], tools: list[dict[str, object]] | None = None,
                 model: str = "default", retries: int = 2) -> Completion:
        estimate = sum(len(message.content.split()) for message in messages) * 2 + 1000
        self.budget.reserve(estimate)
        last_error: Exception | None = None
        for attempt in range(retries + 1):
            try:
                result = self.provider.complete(messages, tools, model)
                self.budget.used_tokens -= estimate
                self.budget.reserve(result.tokens, result.cost_usd)
                record = {"id": str(uuid4()), "model": model, "attempt": attempt + 1,
                          "messages": [m.as_payload() for m in messages], "completion": result.__dict__,
                          "budget": self.budget.__dict__}
                with self.log_path.open("a", encoding="utf-8") as log:
                    log.write(json.dumps(record) + "\n")
                return result
            except Exception as error:
                last_error = error
                if attempt < retries:
                    time.sleep(0.1 * (2**attempt))
        raise RuntimeError("LLM completion failed after retries") from last_error


class FakeLLM:
    """Deterministic scripted provider for tests and offline evaluation."""

    def __init__(self, responses: list[Completion]) -> None:
        self.responses = list(responses)
        self.calls = 0

    def complete(self, messages: list[Message], tools: list[dict[str, object]] | None,
                 model: str) -> Completion:
        del messages, tools, model
        if self.calls >= len(self.responses):
            raise RuntimeError("FakeLLM response script exhausted")
        response = self.responses[self.calls]
        self.calls += 1
        return response


class OpenAICompatibleProvider:
    """Provider for OpenAI-compatible chat completion endpoints using the stdlib HTTP client."""

    def __init__(self, api_key: str | None = None, base_url: str | None = None,
                 input_usd_per_million: float | None = None,
                 output_usd_per_million: float | None = None) -> None:
        self.api_key = api_key or os.getenv("OPENAI_API_KEY", "")
        self.base_url = (base_url or os.getenv("OPENAI_BASE_URL", "https://api.openai.com/v1")).rstrip("/")
        input_rate = (os.getenv("LLM_INPUT_USD_PER_MILLION") if input_usd_per_million is None
                      else str(input_usd_per_million))
        output_rate = (os.getenv("LLM_OUTPUT_USD_PER_MILLION") if output_usd_per_million is None
                       else str(output_usd_per_million))
        if not input_rate:
            raise ValueError("Set LLM_INPUT_USD_PER_MILLION to the selected model's input price")
        if not output_rate:
            raise ValueError("Set LLM_OUTPUT_USD_PER_MILLION to the selected model's output price")
        self.input_rate = float(input_rate)
        self.output_rate = float(output_rate)
        if self.input_rate < 0 or self.output_rate < 0:
            raise ValueError("LLM token prices must be zero or greater")
        if not self.api_key:
            raise ValueError("Set OPENAI_API_KEY before using the live provider")

    def complete(self, messages: list[Message], tools: list[dict[str, object]] | None,
                 model: str) -> Completion:
        payload: dict[str, object] = {"model": model, "messages": [m.as_payload() for m in messages]}
        if tools:
            payload["tools"] = tools
            payload["tool_choice"] = "auto"
        request = Request(f"{self.base_url}/chat/completions", data=json.dumps(payload).encode(),
                          headers={"Authorization": f"Bearer {self.api_key}",
                                   "Content-Type": "application/json"}, method="POST")
        with urlopen(request, timeout=120) as response:
            result = json.loads(response.read())
        choice = result["choices"][0]["message"]
        usage = result.get("usage", {})
        prompt_tokens = int(usage.get("prompt_tokens", 0))
        completion_tokens = int(usage.get("completion_tokens", 0))
        calls = []
        for call in choice.get("tool_calls", []):
            calls.append({"id": call["id"], "name": call["function"]["name"],
                          "arguments": json.loads(call["function"].get("arguments", "{}"))})
        cost = (prompt_tokens * self.input_rate + completion_tokens * self.output_rate) / 1_000_000
        return Completion(content=choice.get("content") or "", tool_calls=calls,
                          tokens=prompt_tokens + completion_tokens, cost_usd=cost)
