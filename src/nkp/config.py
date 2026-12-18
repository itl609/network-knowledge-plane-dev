"""Runtime settings.

Settings come from ``nkp.yaml`` (checked in) and are overridden by environment
variables prefixed ``NKP_`` (for CI secrets and one-off runs). Nothing secret
lives in the YAML file.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any, Literal

import yaml
from pydantic import BaseModel, Field


class ModelSettings(BaseModel):
    """Copilot model per agent weight class. ``auto`` lets Copilot choose."""

    heavy: str = "auto"  # Extractor, Reconciler, Learner
    light: str = "auto"  # Classifier, Profiler summaries, Scribe, Publisher
    timeout_s: float = 300.0
    max_retries: int = 3


class Settings(BaseModel):
    sources_file: Path = Path("sources.yaml")
    wiki_path: Path = Path("../network-knowledge-plane")  # local clone of the wiki repo
    work_dir: Path = Path(".nkp_work")  # scratch: DuckDB, doc index, checkpoints, logs
    wiki_repo: str = "ismailtacine11/network-knowledge-plane"  # owner/name for PRs
    wiki_base_branch: str = "main"
    pr_branch: str = "nkp/knowledge-update"
    reviewers: list[str] = Field(default_factory=list)
    llm_provider: Literal["copilot", "replay", "fake"] = "copilot"
    replay_file: Path | None = None  # cassette for llm_provider=replay
    record_file: Path | None = None  # when set, live calls are recorded here
    models: ModelSettings = Field(default_factory=ModelSettings)
    memory_backend: Literal["gitfile", "hindsight"] = "gitfile"
    hindsight_url: str = "http://localhost:8888"
    max_items_per_run: int = 200
    max_chars_per_item: int = 24000
    max_questions_per_item: int = 2  # extractor questions kept per source item
    max_new_questions_per_run: int = 40  # contradiction questions are always added on top
    exclude: list[str] = Field(default_factory=list)  # glob patterns of item ids to skip
    publish: bool = True  # False = write the wiki locally, no push or PR
    dry_run_learning: bool = False

    @property
    def github_token(self) -> str | None:
        return os.getenv("NKP_GITHUB_TOKEN") or os.getenv("GITHUB_TOKEN")


_ENV_MAP: dict[str, str] = {
    "NKP_WIKI_PATH": "wiki_path",
    "NKP_WORK_DIR": "work_dir",
    "NKP_WIKI_REPO": "wiki_repo",
    "NKP_LLM_PROVIDER": "llm_provider",
    "NKP_REPLAY_FILE": "replay_file",
    "NKP_RECORD_FILE": "record_file",
    "NKP_MEMORY_BACKEND": "memory_backend",
    "NKP_HINDSIGHT_URL": "hindsight_url",
    "NKP_SOURCES_FILE": "sources_file",
}


def load_settings(path: Path | str = "nkp.yaml", **overrides: Any) -> Settings:
    data: dict[str, Any] = {}
    p = Path(path)
    if p.exists():
        data = yaml.safe_load(p.read_text()) or {}
    for env, field in _ENV_MAP.items():
        if os.getenv(env):
            data[field] = os.environ[env]
    if os.getenv("NKP_MODEL_HEAVY") or os.getenv("NKP_MODEL_LIGHT"):
        models = dict(data.get("models") or {})
        if os.getenv("NKP_MODEL_HEAVY"):
            models["heavy"] = os.environ["NKP_MODEL_HEAVY"]
        if os.getenv("NKP_MODEL_LIGHT"):
            models["light"] = os.environ["NKP_MODEL_LIGHT"]
        data["models"] = models
    if os.getenv("NKP_EXCLUDE"):
        data["exclude"] = [*data.get("exclude", []), *os.environ["NKP_EXCLUDE"].split(",")]
    data.update({k: v for k, v in overrides.items() if v is not None})
    return Settings.model_validate(data)
