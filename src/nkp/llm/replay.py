"""Offline providers: cassette replay and in-code fakes."""

from __future__ import annotations

import json
from collections.abc import Callable
from pathlib import Path
from typing import Any, TypeVar

from pydantic import BaseModel

from nkp.llm.base import LLMError, ToolSpec, Weight, call_key

T = TypeVar("T", bound=BaseModel)


class ReplayLLM:
    """Replays responses recorded from live Copilot runs (``record_file``)."""

    def __init__(self, cassette: Path):
        self.responses: dict[str, Any] = {}
        for line in Path(cassette).read_text().splitlines():
            if line.strip():
                row = json.loads(line)
                self.responses[row["key"]] = row["response"]

    async def structured(self, *, agent: str, system: str, prompt: str, schema: type[T],
                         weight: Weight = "light", tools: list[ToolSpec] | None = None) -> T:
        key = call_key(agent, system, prompt)
        if key not in self.responses:
            raise LLMError(f"no recorded response for {agent} call {key}")
        return schema.model_validate(self.responses[key])

    async def aclose(self) -> None:
        return None


class FakeLLM:
    """Calls ``handlers[agent](prompt, schema, tools)`` and validates the result."""

    def __init__(self, handlers: dict[str, Callable[..., Any]]):
        self.handlers = handlers
        self.log: list[tuple[str, str]] = []

    async def structured(self, *, agent: str, system: str, prompt: str, schema: type[T],
                         weight: Weight = "light", tools: list[ToolSpec] | None = None) -> T:
        self.log.append((agent, prompt))
        if agent not in self.handlers:
            raise LLMError(f"FakeLLM has no handler for agent {agent}")
        out = self.handlers[agent](prompt, schema, tools or [])
        return out if isinstance(out, schema) else schema.model_validate(out)

    async def aclose(self) -> None:
        return None
