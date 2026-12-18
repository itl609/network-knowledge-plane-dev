"""Extractor: draft knowledge entries from each changed source item."""

from __future__ import annotations

import asyncio
import json

from rapidfuzz import fuzz

from nkp.agents.schemas import ExtractionResult
from nkp.agents.tools import query_table_tool, search_sources_tool
from nkp.context import RunContext, profile
from nkp.domains import DOMAINS
from nkp.models import SourceItem


def _rulings_block(ctx: RunContext, probe: str, k: int = 8) -> str:
    rulings = sorted(ctx.store.rulings.values(), key=lambda r: -fuzz.token_set_ratio(probe, r.text))[:k]
    if not rulings:
        return "None yet."
    return "\n".join(f"- {r.id} ({r.scope}): {r.text}" for r in rulings)


def build_prompt(ctx: RunContext, item: SourceItem) -> str:
    body = item.profile if item.table_name else item.text
    probe = f"{item.title} {body[:800]}"
    lessons = ctx.memory.recall("extractor", probe, k=5)
    meta = {k: v for k, v in (item.metadata.get("index") or {}).items()
            if k in ("last_modified", "version", "owner", "path", "labels")}
    return "\n".join([
        "## Source item",
        f"- id: {item.id}",
        f"- system: {item.source_system}",
        f"- title: {item.title}",
        f"- data class: {item.data_class} ({item.format})",
        f"- location: {item.location}",
        f"- metadata: {json.dumps(meta, default=str)}" if meta else "",
        "",
        "## Domains",
        *[f"- {k}: {v}" for k, v in DOMAINS.items()],
        "- SHARED: applies to every domain",
        "",
        "## Reviewer rulings you must respect",
        _rulings_block(ctx, probe),
        "",
        "## Lessons from earlier runs",
        "\n".join(f"- {x}" for x in lessons) or "None yet.",
        "",
        "## Content" + (" (table profile; use query_table for more)" if item.table_name else ""),
        "<<<",
        body,
        ">>>",
        "",
        "Return the knowledge entries this item supports, and any questions for a domain expert.",
    ])


async def _extract_one(ctx: RunContext, item: SourceItem, sem: asyncio.Semaphore) -> tuple[SourceItem, ExtractionResult | None]:
    prof = profile("extractor")
    tools = [search_sources_tool(ctx)]
    if item.table_name:
        tools.insert(0, query_table_tool(ctx))
    async with sem:
        try:
            res = await ctx.llm.structured(
                agent="extractor", system=prof["system"], prompt=build_prompt(ctx, item),
                schema=ExtractionResult, weight="heavy", tools=tools,
            )
            return item, res
        except Exception as exc:
            ctx.report.errors.append(f"extractor: {item.id}: {exc}")
            return item, None


async def run(ctx: RunContext, state: dict) -> dict:
    ids = state.get("changed_item_ids", [])
    sem = asyncio.Semaphore(3)
    results = await asyncio.gather(*[_extract_one(ctx, ctx.items[i], sem) for i in ids if i in ctx.items])
    candidates: list[dict] = []
    questions: list[dict] = []
    failed: list[str] = []
    for item, res in results:
        if res is None:
            failed.append(item.id)
            continue
        for e in res.entries:
            if not e.statement.strip() or not e.title.strip():
                continue  # an entry without a statement cannot be reviewed or reused
            data = e.model_dump()
            data["keys"] = list(dict.fromkeys([*e.keys, *ctx.extract_keys(e.statement, e.evidence_quote)]))[:25]
            candidates.append({
                "cand_id": f"c{len(candidates)}",
                "source_id": item.id,
                "source_system": item.source_system,
                "source_title": item.title,
                "location": item.location,
                "entry": data,
            })
        for q in res.questions[: ctx.settings.max_questions_per_item]:
            questions.append({"source_id": item.id, "source_title": item.title, "question": q,
                              "domain_hint": res.entries[0].domain_hint if res.entries else "SHARED"})
    if ids and len(failed) == len(ids):
        # Nothing was extracted: do not publish an empty PR, fail the run loudly instead.
        first = next((e for e in ctx.report.errors if e.startswith("extractor:")), "unknown error")
        raise RuntimeError(f"All {len(ids)} extractions failed; nothing published. First error: {first}")
    ctx.report.candidates = len(candidates)
    ctx.log.info("extractor: %d candidates, %d questions from %d items", len(candidates), len(questions), len(ids))
    return {"candidates": candidates, "extractor_questions": questions, "failed_item_ids": failed}
