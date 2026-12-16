"""Agent memory: one bank per agent, plus a shared ``reviewer-rulings`` bank.

Two backends share one small interface (``retain`` / ``recall``):

* ``GitFileMemory`` (default): JSON lines in the wiki repo under
  ``.nkp/memory/<bank>.jsonl``. Survives stateless CI runners because it is
  committed with the knowledge, and reviewers can read exactly what the agents
  remember.
* ``HindsightMemory``: the Hindsight server (retain / recall over HTTP, with its
  LLM provider set to ``github-copilot``). Use it where a long-lived Hindsight
  instance is available. Every retain is mirrored to the git files too, so
  switching backends never loses memory.
"""

from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Protocol

import httpx
from rapidfuzz import fuzz

from nkp.models import utcnow

log = logging.getLogger(__name__)

BANKS = ["extractor", "classifier", "reconciler", "learner", "reviewer-rulings"]


class Memory(Protocol):
    def retain(self, bank: str, content: str, context: str = "", tags: list[str] | None = None) -> None: ...

    def recall(self, bank: str, query: str, k: int = 5) -> list[str]: ...


class GitFileMemory:
    def __init__(self, root: Path):
        self.dir = Path(root) / ".nkp" / "memory"

    def _path(self, bank: str) -> Path:
        return self.dir / f"{bank}.jsonl"

    def _rows(self, bank: str) -> list[dict]:
        p = self._path(bank)
        if not p.exists():
            return []
        return [json.loads(x) for x in p.read_text().splitlines() if x.strip()]

    def retain(self, bank: str, content: str, context: str = "", tags: list[str] | None = None) -> None:
        rows = self._rows(bank)
        if any(r["content"] == content for r in rows):
            return
        self.dir.mkdir(parents=True, exist_ok=True)
        with self._path(bank).open("a") as fh:
            fh.write(json.dumps({"content": content, "context": context, "tags": tags or [],
                                 "at": utcnow().isoformat()}, ensure_ascii=False) + "\n")

    def recall(self, bank: str, query: str, k: int = 5) -> list[str]:
        rows = self._rows(bank)
        scored = sorted(rows, key=lambda r: -fuzz.token_set_ratio(query, r["content"] + " " + " ".join(r["tags"])))
        return [r["content"] for r in scored[:k] if fuzz.token_set_ratio(query, r["content"]) > 30]

    def all(self, bank: str) -> list[str]:
        return [r["content"] for r in self._rows(bank)]


class HindsightMemory:
    """Thin REST client for a Hindsight server, mirrored to git files."""

    def __init__(self, base_url: str, mirror: GitFileMemory, timeout: float = 60.0):
        self.base = base_url.rstrip("/")
        self.mirror = mirror
        self.http = httpx.Client(timeout=timeout)

    def retain(self, bank: str, content: str, context: str = "", tags: list[str] | None = None) -> None:
        self.mirror.retain(bank, content, context, tags)
        try:
            self.http.post(
                f"{self.base}/v1/default/banks/nkp-{bank}/memories",
                json={"items": [{"content": content, "context": context, "tags": tags or [],
                                 "timestamp": utcnow().isoformat()}], "async": True},
            ).raise_for_status()
        except httpx.HTTPError as exc:
            log.warning("Hindsight retain failed, kept in git mirror only: %s", exc)

    def recall(self, bank: str, query: str, k: int = 5) -> list[str]:
        try:
            r = self.http.post(
                f"{self.base}/v1/default/banks/nkp-{bank}/memories/recall",
                json={"query": query[:1500], "max_tokens": 1500, "budget": "mid"},
            )
            r.raise_for_status()
            return [x["text"] for x in r.json().get("results", [])][:k]
        except (httpx.HTTPError, KeyError, ValueError) as exc:
            log.warning("Hindsight recall failed, using git mirror: %s", exc)
            return self.mirror.recall(bank, query, k)


def build_memory(settings, wiki_root: Path) -> Memory:
    mirror = GitFileMemory(wiki_root)
    if settings.memory_backend == "hindsight":
        return HindsightMemory(settings.hindsight_url, mirror)
    return mirror
