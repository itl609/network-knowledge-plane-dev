"""Profiler: make each item fit an LLM context, and index everything for search.

Tables get a deterministic profile (schema, ranges, value distributions, all
rows when small, a sample otherwise) plus any catalogue description supplied
by the source. Documents, code, logs and table profiles go into the full-text
index that the ``search_sources`` tool reads.
"""

from __future__ import annotations

import json

from nkp.context import RunContext


def _catalogue_note(meta: dict) -> str:
    cat = meta.get("catalogue")
    if not cat:
        return ""
    keep = {k: v for k, v in cat.items() if k in (
        "table_name", "description", "domain", "time_grain", "table_family", "owner", "usage_guidance", "notes")}
    return "Source catalogue entry:\n" + json.dumps(keep or cat, indent=1, default=str)[:4000]


def _doc_header(meta: dict) -> str:
    idx = meta.get("index") or {}
    fields = {k: idx[k] for k in ("title", "path", "owner", "created", "last_modified", "version", "labels") if k in idx}
    return ("Document metadata: " + json.dumps(fields, default=str)) if fields else ""


async def run(ctx: RunContext, state: dict) -> dict:
    for item in ctx.items.values():
        if item.table_name:
            try:
                prof = ctx.catalog.profile(item.table_name)
            except Exception as exc:
                ctx.report.errors.append(f"profiler: {item.id}: {exc}")
                prof = f"Table {item.table_name} (profile failed: {exc})"
            note = _catalogue_note(item.metadata)
            item.profile = prof + ("\n\n" + note if note else "")
            ctx.docindex.add(item.id, item.source_system, item.title, item.profile[:6000])
        else:
            header = _doc_header(item.metadata)
            if header:
                item.text = header + "\n\n" + item.text
            ctx.docindex.add(item.id, item.source_system, item.title, item.text)
    ctx.log.info("profiler: profiled %d items", len(ctx.items))
    return {}
