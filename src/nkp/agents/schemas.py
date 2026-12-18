"""Structured outputs requested from Copilot, one family per agent.

Kept deliberately flat (no unions, closed objects) so the SDK's JSON-schema
enforcement works across Copilot models.

Do not use numeric bounds (``ge``/``le``/``gt``/``lt``) or length limits on
these models: some Copilot models reject ``minimum``/``maximum`` in structured
output schemas. Describe the range in ``description`` and clamp in code.
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator


class _Closed(BaseModel):
    model_config = ConfigDict(extra="forbid")


# ---------------------------------------------------------------- Extractor
class ExtractedEntry(_Closed):
    type: Literal["fact", "relationship", "rule", "practice", "decision", "definition", "lesson", "issue"]
    title: str = Field(description="Short noun phrase, max 12 words")
    statement: str = Field(description="One to three plain sentences that stand alone without the source")
    domain_hint: str = Field(description="METRO, CDN, SC, POP, PNT, MOBILE or SHARED")
    also_relevant_to: list[str] = Field(default_factory=list)
    nature: Literal["explicit", "implicit"]
    confidence: float = Field(description="Between 0 and 1")

    @field_validator("confidence")
    @classmethod
    def _clamp(cls, v: float) -> float:
        return min(1.0, max(0.0, float(v)))
    evidence_quote: str = Field(description="Verbatim quote, or the query and result that shows it")
    keys: list[str] = Field(default_factory=list, description="Identifiers mentioned: devices, links, TG, CHG, INC, PF, rule ids")
    tags: list[str] = Field(default_factory=list)
    valid_from: str | None = Field(default=None, description="ISO date the knowledge took effect, if stated")


class ExtractionResult(_Closed):
    entries: list[ExtractedEntry] = Field(default_factory=list)
    questions: list[str] = Field(default_factory=list, description="Questions a domain expert should answer")


# ---------------------------------------------------------------- Classifier
class Classification(_Closed):
    index: int
    domain: str
    also_relevant_to: list[str] = Field(default_factory=list)
    team_tags: list[str] = Field(default_factory=list, description="NPA or FCST when that team owns the knowledge")
    reason: str = ""


class ClassificationResult(_Closed):
    items: list[Classification]


# ---------------------------------------------------------------- Reconciler
class ReconcileDecision(_Closed):
    candidate_index: int
    action: Literal["new", "duplicate", "update", "contradiction", "supersede", "reject"]
    target_id: str | None = Field(default=None, description="Existing entry id the action refers to")
    merged_statement: str | None = Field(default=None, description="For update: the corrected full statement")
    winner: Literal["candidate", "existing", "unclear"] | None = Field(
        default=None, description="For contradiction: which side the authority order favours")
    authority_note: str | None = Field(default=None, description="Why that side wins, citing the authority order")
    question: str | None = Field(default=None, description="Question for the reviewer when unsure")


class ReconcileResult(_Closed):
    decisions: list[ReconcileDecision]


# ---------------------------------------------------------------- Learner
class ReviewAction(_Closed):
    kind: Literal["answer", "approve", "reject", "correct", "ruling", "ignore"]
    question_id: str | None = None
    entry_ids: list[str] = Field(default_factory=list)
    answer: str | None = None
    ruling: str | None = Field(default=None, description="Self-contained rule to apply in future runs")
    ruling_scope: str | None = Field(default=None, description="Domain the ruling applies to, or SHARED")
    corrected_statement: str | None = None
    corrected_domain: str | None = None
    winner_entry_id: str | None = Field(default=None, description="For a contradiction: the entry the reviewer backs")


class ReviewInterpretation(_Closed):
    actions: list[ReviewAction]


class DistilledAnswer(_Closed):
    question_id: str
    action: Literal["add", "confirm", "none"] = Field(
        description="add: the answer holds knowledge the wiki lacks; confirm: it only confirms the "
                    "question's entries; none: nothing for the wiki (e.g. a duplicate verdict)")
    type: Literal["fact", "relationship", "rule", "practice", "decision", "definition", "lesson", "issue"] = "fact"
    title: str = Field(default="", description="Short noun phrase, max 12 words (for add)")
    statement: str = Field(default="", description="One to three standalone sentences (for add)")


class DistillResult(_Closed):
    items: list[DistilledAnswer]


# ---------------------------------------------------------------- Scribe / Publisher
class DomainSummary(_Closed):
    summary: str = Field(description="Three to six sentences describing the domain from the entries")


class PRSummary(_Closed):
    headline: str
    highlights: list[str] = Field(default_factory=list)


# ---------------------------------------------------------------- Evaluation
class EvalAnswer(_Closed):
    answer: str
    cited_entry_ids: list[str] = Field(default_factory=list)


class EvalJudgement(_Closed):
    verdict: Literal["correct", "partial", "wrong"]
    reason: str
