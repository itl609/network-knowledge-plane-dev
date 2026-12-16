"""Provider-neutral LLM interface used by every agent.

Agents ask for *structured* output: a Pydantic model in, a validated instance
out. Optional tools let the model query data (SQL over the catalogue, full-text
search, knowledge-base lookup) while it works.

Providers:
* ``CopilotLLM``  - the Microsoft Copilot SDK (production; the only approved LLM)
* ``ReplayLLM``   - replays a recorded cassette (tests, offline demos)
* ``FakeLLM``     - Python callables per agent (unit tests)
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any, Literal, Protocol, TypeVar

from pydantic import BaseModel

T = TypeVar("T", bound=BaseModel)
Weight = Literal["heavy", "light"]


@dataclass
class ToolSpec:
    name: str
    description: str
    params: type[BaseModel]
    handler: Callable[[BaseModel], str]


@dataclass
class LLMCall:
    agent: str
    system: str
    prompt: str
    schema_name: str
    weight: Weight
    tools: list[str] = field(default_factory=list)


class LLM(Protocol):
    async def structured(
        self,
        *,
        agent: str,
        system: str,
        prompt: str,
        schema: type[T],
        weight: Weight = "light",
        tools: list[ToolSpec] | None = None,
    ) -> T: ...

    async def aclose(self) -> None: ...


class LLMError(RuntimeError):
    pass


def call_key(agent: str, system: str, prompt: str) -> str:
    import hashlib

    return hashlib.sha256(f"{agent}\x00{system}\x00{prompt}".encode()).hexdigest()[:24]


def build_llm(settings: Any) -> LLM:
    provider = settings.llm_provider
    if provider == "copilot":
        from nkp.llm.copilot import CopilotLLM

        from pathlib import Path

        return CopilotLLM(settings.models, record_file=settings.record_file,
                          base_directory=Path(settings.work_dir) / "copilot")
    if provider == "replay":
        from nkp.llm.replay import ReplayLLM

        if not settings.replay_file:
            raise LLMError("llm_provider=replay needs replay_file / NKP_REPLAY_FILE")
        return ReplayLLM(settings.replay_file)
    raise LLMError(f"llm provider '{provider}' must be constructed in code (tests)")
