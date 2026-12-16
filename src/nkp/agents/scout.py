"""Scout: run every connector, keep only new or changed items.

Every item is parsed (so the catalogue and search index always cover all
sources and the tools can cross-check), but only changed items are passed on
to extraction. Change = content hash differs from the last published run.
"""

from __future__ import annotations

import fnmatch
from collections import Counter

from nkp.context import RunContext
from nkp.ingestion.parse import content_hash, parse


async def run(ctx: RunContext, state: dict) -> dict:
    raw_dir = ctx.work_dir / "raw"
    changed: list[str] = []
    new_hashes: dict[str, str] = {}
    systems: Counter[str] = Counter()
    deferred = 0
    for conn in ctx.connectors:
        for ref in conn.discover():
            key = f"{ref.connector}:{ref.item_id}"
            if any(fnmatch.fnmatch(ref.item_id, pat) or fnmatch.fnmatch(key, pat) for pat in ctx.settings.exclude):
                continue
            try:
                raw = conn.fetch(ref)
                items = parse(raw, raw_dir, ctx.catalog, ctx.settings.max_chars_per_item)
            except Exception as exc:  # one bad file must not stop the run
                ctx.report.errors.append(f"scout: {key}: {exc}")
                continue
            systems[ref.source_system] += 1
            h = content_hash(raw.content)
            is_changed = ctx.store.source_hashes.get(key) != h
            if is_changed and len(changed) >= ctx.settings.max_items_per_run:
                deferred += 1
                is_changed = False
                h = ctx.store.source_hashes.get(key, "")  # keep old hash so it is picked up next run
            for item in items:
                ctx.items[item.id] = item
                if is_changed:
                    changed.append(item.id)
            if h:
                new_hashes[key] = h
    ctx.report.items_seen = len(ctx.items)
    ctx.report.items_changed = len(changed)
    if deferred:
        ctx.report.notes.append(f"{deferred} changed items deferred to the next run (max_items_per_run).")
    ctx.log.info("scout: %d items, %d changed", len(ctx.items), len(changed))
    return {"changed_item_ids": changed, "new_hashes": new_hashes, "systems": dict(systems)}
