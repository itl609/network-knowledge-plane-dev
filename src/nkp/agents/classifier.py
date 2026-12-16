"""Classifier: one primary domain per candidate, plus related domains and team tags."""

from __future__ import annotations

from nkp.agents.schemas import ClassificationResult
from nkp.context import RunContext, profile
from nkp.domains import ALL_SCOPES, TEAMS, normalise_domain

BATCH = 20


def _prompt(ctx: RunContext, batch: list[dict], offset: int) -> str:
    probe = " ".join(c["entry"]["title"] for c in batch)
    corrections = ctx.memory.recall("classifier", probe, k=8)
    lines = ["## Past corrections from reviewers", *(f"- {c}" for c in corrections), "" if corrections else "None yet.", "",
             "## Candidates"]
    for i, c in enumerate(batch):
        e = c["entry"]
        lines.append(f"[{offset + i}] {e['title']}: {e['statement']} "
                     f"(extractor guess: {e['domain_hint']}; source: {c['source_system']} / {c['source_title']})")
    lines += ["", f"Classify every candidate. Use only these codes: {', '.join(ALL_SCOPES)}."]
    return "\n".join(lines)


async def run(ctx: RunContext, state: dict) -> dict:
    cands = state.get("candidates", [])
    prof = profile("classifier")
    for start in range(0, len(cands), BATCH):
        batch = cands[start:start + BATCH]
        try:
            res = await ctx.llm.structured(agent="classifier", system=prof["system"],
                                           prompt=_prompt(ctx, batch, start), schema=ClassificationResult)
            by_index = {c.index: c for c in res.items}
        except Exception as exc:
            ctx.report.errors.append(f"classifier: batch {start}: {exc}; using extractor guesses")
            by_index = {}
        for i, cand in enumerate(batch):
            cls = by_index.get(start + i)
            e = cand["entry"]
            domain = normalise_domain(cls.domain if cls else e["domain_hint"])
            also = [normalise_domain(d) for d in ((cls.also_relevant_to if cls else e.get("also_relevant_to")) or [])]
            cand["domain"] = domain
            cand["also_relevant_to"] = sorted({d for d in also if d != domain})
            teams = [t.upper() for t in (cls.team_tags if cls else []) if t.upper() in TEAMS]
            tags = list(dict.fromkeys([*e.get("tags", []), *(f"team:{t}" for t in teams)]))
            cand["tags"] = tags
    ctx.log.info("classifier: classified %d candidates", len(cands))
    return {"candidates": cands}
