"""Run context: the services every agent shares during one run.

LangGraph state holds only serialisable data (ids, candidates, decisions).
Long-lived services (LLM, memory, store, catalogue, index, GitHub) live here
and are handed to each node when the graph is built.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
from functools import lru_cache
from importlib import resources
from pathlib import Path
from typing import Any

import yaml

from nkp.config import Settings
from nkp.ingestion.catalog import Catalog
from nkp.ingestion.docindex import DocIndex
from nkp.llm.base import LLM
from nkp.memory.base import Memory
from nkp.models import RunReport, SourceItem, utcnow
from nkp.store.kb import KnowledgeStore


@lru_cache(maxsize=None)
def profile(agent: str) -> dict[str, Any]:
    text = resources.files("nkp.agents.profiles").joinpath(f"{agent}.yaml").read_text()
    return yaml.safe_load(text)


def new_run_id() -> str:
    return "run-" + utcnow().strftime("%Y%m%d-%H%M")


@dataclass
class RunContext:
    settings: Settings
    llm: LLM
    memory: Memory
    store: KnowledgeStore
    catalog: Catalog
    docindex: DocIndex
    connectors: list[Any]
    sources_extra: dict[str, Any]
    github: Any | None  # nkp.github.client.GitHubClient
    wiki: Any  # nkp.github.gitops.WikiRepo
    run_id: str = field(default_factory=new_run_id)
    report: RunReport | None = None
    items: dict[str, SourceItem] = field(default_factory=dict)
    log: logging.Logger = field(default_factory=lambda: logging.getLogger("nkp"))

    def __post_init__(self) -> None:
        if self.report is None:
            self.report = RunReport(run_id=self.run_id)
        self._key_res = [re.compile(p) for p in self.sources_extra.get("key_patterns", [])]

    def extract_keys(self, *texts: str) -> list[str]:
        found: list[str] = []
        for t in texts:
            for rx in self._key_res:
                for m in rx.findall(t or ""):
                    if m not in found:
                        found.append(m)
        return found[:25]

    @property
    def work_dir(self) -> Path:
        return Path(self.settings.work_dir)
