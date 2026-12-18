"""Core data contracts shared by connectors, agents and the wiki.

Two families of models live here:

* Source-side: ``ItemRef`` -> ``RawItem`` -> ``SourceItem`` (what connectors and
  parsers produce; agents never see a source system directly).
* Knowledge-side: ``KnowledgeEntry`` with ``Evidence``, ``OpenQuestion`` and
  ``Ruling`` (what the agents produce and the wiki renders).

LLM-facing schemas (what we ask Copilot to return) are kept separate, in
``nkp.agents.schemas``, so prompts can evolve without touching storage.
"""

from __future__ import annotations

from datetime import datetime, timezone
from enum import Enum
from typing import Any, Literal

from pydantic import BaseModel, Field


def utcnow() -> datetime:
    return datetime.now(timezone.utc).replace(microsecond=0)


# --------------------------------------------------------------------------
# Source side
# --------------------------------------------------------------------------

DataClass = Literal["document", "table", "code", "log", "record_set", "metadata"]


class ItemRef(BaseModel):
    """Pointer to one item a connector can fetch (a page, a table, a file)."""

    connector: str
    item_id: str  # stable within the connector, e.g. a relative path or page id
    source_system: str  # e.g. "Confluence", "PlanNet", "Sauron"
    data_class: DataClass
    location: str  # URL or path a human can follow
    format: str  # pdf, csv, json, jsonl, xlsx, log, py, yaml, md, txt
    metadata: dict[str, Any] = Field(default_factory=dict)


class RawItem(BaseModel):
    ref: ItemRef
    content: bytes
    fetched_at: datetime = Field(default_factory=utcnow)

    model_config = {"arbitrary_types_allowed": True}


class SourceItem(BaseModel):
    """Format-neutral view of one item, ready for the agents."""

    id: str  # "<connector>:<item_id>"
    source_system: str
    data_class: DataClass
    title: str
    location: str
    format: str
    content_hash: str
    text: str = ""  # documents, code, log digests, record sets as text
    table_name: str | None = None  # registered in the DuckDB catalogue when tabular
    profile: str | None = None  # compact profile the Profiler writes
    metadata: dict[str, Any] = Field(default_factory=dict)
    fetched_at: datetime = Field(default_factory=utcnow)


# --------------------------------------------------------------------------
# Knowledge side
# --------------------------------------------------------------------------

EntryType = Literal[
    "fact", "relationship", "rule", "practice", "decision", "definition", "lesson", "issue"
]


class EntryStatus(str, Enum):
    PROPOSED = "proposed"  # in an open PR, not yet reviewed
    APPROVED = "approved"  # merged, no open dispute
    DISPUTED = "disputed"  # contradiction or reviewer challenge pending
    SUPERSEDED = "superseded"  # replaced by a newer entry
    REJECTED = "rejected"  # reviewer rejected; kept so it is not re-proposed


class Evidence(BaseModel):
    source_id: str
    source_system: str
    location: str
    title: str = ""  # human title of the source (page title, file name)
    quote: str = Field(default="", description="Short verbatim quote or the query/observation used")
    retrieved_at: datetime = Field(default_factory=utcnow)


class KnowledgeEntry(BaseModel):
    id: str  # METRO-RULE-0007
    type: EntryType
    domain: str  # one of nkp.domains.ALL_SCOPES
    title: str
    statement: str
    also_relevant_to: list[str] = Field(default_factory=list)
    tags: list[str] = Field(default_factory=list)
    keys: list[str] = Field(
        default_factory=list,
        description="Canonical identifiers mentioned (device, link, TG, INC, decision ids)",
    )
    nature: Literal["explicit", "implicit"] = "explicit"
    confidence: float = Field(default=0.7, ge=0.0, le=1.0)
    evidence: list[Evidence] = Field(default_factory=list)
    status: EntryStatus = EntryStatus.PROPOSED
    supersedes: list[str] = Field(default_factory=list)
    superseded_by: str | None = None
    contradicts: list[str] = Field(default_factory=list)
    authority_note: str | None = None  # why one side of a contradiction wins
    valid_from: str | None = None
    generated_by: str = "nkp/0.1"
    verified_by: list[str] = Field(default_factory=list)
    first_run: str | None = None
    last_run: str | None = None
    created_at: datetime = Field(default_factory=utcnow)
    updated_at: datetime = Field(default_factory=utcnow)

    def touch(self, run_id: str) -> None:
        self.last_run = run_id
        self.updated_at = utcnow()


class OpenQuestion(BaseModel):
    id: str  # Q-METRO-0003
    domain: str
    question: str
    context: str = ""
    entry_ids: list[str] = Field(default_factory=list)
    status: Literal["open", "answered", "withdrawn"] = "open"
    answer: str | None = None
    answered_by: str | None = None
    raised_run: str | None = None
    answered_run: str | None = None
    distilled: bool = False  # the answer has been turned into wiki entries/approvals
    knowledge_ids: list[str] = Field(default_factory=list)  # entries created from the answer
    created_at: datetime = Field(default_factory=utcnow)


class Ruling(BaseModel):
    """A reviewer decision the agents must respect in later runs."""

    id: str  # R-0001
    text: str  # normalised, self-contained statement of the ruling
    scope: str = "SHARED"  # domain the ruling applies to
    source: str  # "PR #12 comment by @alice"
    question_id: str | None = None
    entry_ids: list[str] = Field(default_factory=list)
    created_at: datetime = Field(default_factory=utcnow)


class DomainMeta(BaseModel):
    domain: str
    summary: str = ""
    summary_entry_hash: str = ""  # hash of entries the summary was written from


class RunReport(BaseModel):
    run_id: str
    started_at: datetime = Field(default_factory=utcnow)
    finished_at: datetime | None = None
    items_seen: int = 0
    items_changed: int = 0
    candidates: int = 0
    added: list[str] = Field(default_factory=list)
    updated: list[str] = Field(default_factory=list)
    merged: list[str] = Field(default_factory=list)
    contradictions: list[str] = Field(default_factory=list)
    superseded: list[str] = Field(default_factory=list)
    questions: list[str] = Field(default_factory=list)
    questions_dropped: int = 0  # questions skipped because the per-run budget was spent
    rulings_applied: list[str] = Field(default_factory=list)
    approved_on_merge: list[str] = Field(default_factory=list)
    domains_touched: list[str] = Field(default_factory=list)
    pr_url: str | None = None
    errors: list[str] = Field(default_factory=list)
    notes: list[str] = Field(default_factory=list)
