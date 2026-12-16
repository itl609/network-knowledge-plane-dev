"""Microsoft Copilot SDK provider.

Every agent call opens a fresh, isolated Copilot session:

* ``mode="empty"`` client: no built-in coding tools, no repo instructions, no
  cross-session memory. The only tools the model sees are the ones the agent
  passes (SQL over the catalogue, document search, knowledge-base lookup).
* system message replaced with the agent's profile prompt.
* structured output enforced by the SDK (``send_and_wait_typed``) and
  validated with Pydantic.

Authentication: set ``COPILOT_GITHUB_TOKEN`` (CI) or sign in once with the
Copilot CLI on a laptop. The account needs a Copilot entitlement.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
from pathlib import Path
from typing import Any, TypeVar

from pydantic import BaseModel

from nkp.llm.base import LLMError, ToolSpec, Weight, call_key

log = logging.getLogger(__name__)
T = TypeVar("T", bound=BaseModel)


class CopilotLLM:
    def __init__(self, models: Any, record_file: Path | None = None, base_directory: Path | None = None):
        self.models = models
        # empty mode keeps Copilot state per tenant, never in ~/.copilot
        self.base_directory = Path(base_directory or ".nkp_work/copilot").resolve()
        self.record_file = Path(record_file) if record_file else None
        self._client: Any = None
        self._lock = asyncio.Lock()
        self.calls = 0

    async def _ensure_client(self) -> Any:
        async with self._lock:
            if self._client is None:
                self._client = self._new_client()
                await self._client.start()
                log.info("Copilot client started")
            return self._client

    def _new_client(self) -> Any:
        try:
            from copilot import CopilotClient, RuntimeConnection
        except ImportError as exc:  # pragma: no cover
            raise LLMError("microsoft-copilot-sdk is not installed") from exc
        token = os.getenv("COPILOT_GITHUB_TOKEN") or os.getenv("GH_TOKEN")  # never the wiki token
        github = {"token": token} if token else {"use_logged_in_user": True}
        self.base_directory.mkdir(parents=True, exist_ok=True)
        return CopilotClient(
            mode="empty",
            runtime=RuntimeConnection.for_default(base_directory=str(self.base_directory)),
            github=github,
        )

    @staticmethod
    def session_tools(tool_defs: list[Any]) -> dict[str, Any]:
        """Empty mode needs an explicit allow-list: only our custom tools, no built-ins."""
        from copilot import ToolSet

        allowed = ToolSet()
        for t in tool_defs:
            allowed = allowed.add_custom(t.name)
        return {"definitions": tool_defs, "available_tools": allowed}

    async def structured(
        self,
        *,
        agent: str,
        system: str,
        prompt: str,
        schema: type[T],
        weight: Weight = "light",
        tools: list[ToolSpec] | None = None,
    ) -> T:
        from copilot import PermissionHandler, define_tool

        client = await self._ensure_client()
        model = self.models.heavy if weight == "heavy" else self.models.light
        tool_defs = [
            define_tool(
                t.name,
                description=t.description,
                params_type=t.params,
                handler=(lambda params, inv, _h=t.handler: _h(params)),
                skip_permission=True,
                idempotent=True,
            )
            for t in (tools or [])
        ]
        last_exc: Exception | None = None
        for attempt in range(self.models.max_retries):
            session = None
            try:
                session = await client.create_session(
                    model=None if model == "auto" else model,
                    name=f"nkp-{agent}",
                    system_message={"mode": "replace", "content": system},
                    tools=self.session_tools(tool_defs),
                    permissions={"on_request": PermissionHandler.approve_all},
                )
                result = await session.send_and_wait_typed(
                    prompt,
                    schema,
                    max_tool_turns=12 if tool_defs else None,
                    timeout=self.models.timeout_s,
                )
                self.calls += 1
                self._record(agent, system, prompt, result)
                return result
            except Exception as exc:  # network, validation, timeout
                last_exc = exc
                wait = 2 ** attempt
                log.warning("Copilot call for %s failed (attempt %d): %s", agent, attempt + 1, exc)
                await asyncio.sleep(wait)
            finally:
                if session is not None:
                    try:
                        await session.disconnect()
                    except Exception:  # pragma: no cover
                        pass
        raise LLMError(f"Copilot call for {agent} failed after retries: {last_exc}")

    def _record(self, agent: str, system: str, prompt: str, result: BaseModel) -> None:
        if not self.record_file:
            return
        self.record_file.parent.mkdir(parents=True, exist_ok=True)
        with self.record_file.open("a") as fh:
            fh.write(json.dumps({
                "key": call_key(agent, system, prompt),
                "agent": agent,
                "response": result.model_dump(mode="json"),
            }) + "\n")

    async def aclose(self) -> None:
        if self._client is not None:
            await self._client.stop()
            self._client = None
