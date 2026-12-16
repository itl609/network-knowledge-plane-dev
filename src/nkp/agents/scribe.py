"""Scribe: refresh domain summaries that are out of date, then write the vault.

Page bodies are rendered deterministically from the store; only the summary
paragraph uses the LLM, and only for domains whose entries changed.
"""

from __future__ import annotations

import hashlib

from nkp.agents.schemas import DomainSummary
from nkp.context import RunContext, profile
from nkp.domains import ALL_SCOPES, domain_title
from nkp.models import DomainMeta
from nkp.wiki.render import write_vault


def _entries_hash(ctx: RunContext, domain: str) -> str:
    live = sorted(ctx.store.active(domain), key=lambda e: e.id)
    blob = "|".join(f"{e.id}:{e.status.value}:{e.statement}" for e in live)
    return hashlib.sha256(blob.encode()).hexdigest()[:16]


async def refresh_summaries(ctx: RunContext) -> list[str]:
    prof = profile("scribe")
    refreshed: list[str] = []
    for d in ALL_SCOPES:
        live = ctx.store.active(d)
        if not live:
            continue
        h = _entries_hash(ctx, d)
        meta = ctx.store.meta.get(d) or DomainMeta(domain=d)
        if meta.summary and meta.summary_entry_hash == h:
            continue
        listing = "\n".join(f"- {e.id} [{e.type}, {e.status.value}] {e.title}: {e.statement}"
                            for e in sorted(live, key=lambda e: (-e.confidence, e.id))[:60])
        try:
            res = await ctx.llm.structured(
                agent="scribe", system=prof["system"],
                prompt=f"Domain: {d} ({domain_title(d)})\n\nEntries:\n{listing}\n\nWrite the summary.",
                schema=DomainSummary)
            meta.summary = res.summary.strip()
            meta.summary_entry_hash = h
            ctx.store.meta[d] = meta
            refreshed.append(d)
        except Exception as exc:
            ctx.report.errors.append(f"scribe: summary {d}: {exc}")
    return refreshed


async def run(ctx: RunContext, state: dict) -> dict:
    refreshed = await refresh_summaries(ctx)
    files = write_vault(ctx.settings.wiki_path, ctx.store, ctx.report, ctx.sources_extra, state.get("systems", {}))
    ctx.log.info("scribe: refreshed summaries for %s; wrote %d pages", refreshed or "none", len(files))
    return {"summaries_refreshed": refreshed}
