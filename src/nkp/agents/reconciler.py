"""Reconciler: merge candidates into the knowledge base without losing history.

Steps:
1. Cluster near-identical candidates from this run (same domain, very similar
   wording, or same keys and type) so they become one entry with more evidence.
2. For each cluster, find similar existing entries (wording + shared keys).
   No neighbour -> a new entry, no LLM call.
3. Otherwise ask the LLM to decide: new, duplicate, update, contradiction,
   supersede or reject, applying the authority order and reviewer rulings.
4. Turn the decisions into entry changes and reviewer questions.
"""

from __future__ import annotations

import json
import re

from rapidfuzz import fuzz

from nkp.agents.schemas import ReconcileDecision, ReconcileResult
from nkp.agents.tools import get_entry_tool, search_sources_tool
from nkp.context import RunContext, profile
from nkp.domains import normalise_domain
from nkp.models import EntryStatus, Evidence, KnowledgeEntry, OpenQuestion

BATCH = 6
LOW_CONFIDENCE = 0.45


def _evidence(c: dict) -> Evidence:
    return Evidence(source_id=c["source_id"], source_system=c["source_system"], title=c.get("source_title", ""),
                    location=c["location"], quote=c["entry"].get("evidence_quote", "")[:600])


_NUMBER = re.compile(r"\d+(?:[.,]\d+)?\s*(?:%|percent|gbps|mbps|tbps|ms|days?|weeks?|months?)?", re.I)


def _numbers(text: str) -> set[str]:
    """Numeric values in a statement (80%, 10 Gbps, 3 weeks), normalised for comparison."""
    return {re.sub(r"\s+", "", m.group(0).lower()).replace(",", ".") for m in _NUMBER.finditer(text)}


def _cluster(cands: list[dict]) -> list[list[dict]]:
    """Group same-run candidates that say the same thing.

    Statements that differ only in a number ("upgrade at 70%" vs "at 80%") look nearly identical
    to fuzzy matching but are contradictions, so they are never grouped: each goes to the
    reconciler, which compares it with the other.
    """
    clusters: list[list[dict]] = []
    for c in cands:
        e = c["entry"]
        placed = False
        for cl in clusters:
            h = cl[0]
            if h["domain"] != c["domain"] or h["entry"]["type"] != e["type"]:
                continue
            if _numbers(h["entry"]["statement"]) != _numbers(e["statement"]):
                continue
            text_sim = fuzz.token_set_ratio(h["entry"]["statement"], e["statement"])
            shared = set(h["entry"]["keys"]) & set(e["keys"])
            if text_sim >= 90 or (text_sim >= 75 and len(shared) >= 2):
                cl.append(c)
                placed = True
                break
        if not placed:
            clusters.append([c])
    return clusters


def _new_entry(ctx: RunContext, cluster: list[dict]) -> KnowledgeEntry:
    head = cluster[0]
    e = head["entry"]
    entry = KnowledgeEntry(
        id=ctx.store.next_entry_id(head["domain"], e["type"]),
        type=e["type"],
        domain=head["domain"],
        title=e["title"].strip(),
        statement=e["statement"].strip(),
        also_relevant_to=head.get("also_relevant_to", []),
        tags=head.get("tags", []),
        keys=list(dict.fromkeys(k for c in cluster for k in c["entry"]["keys"]))[:25],
        nature=e["nature"],
        confidence=round(min(0.99, max(c["entry"]["confidence"] for c in cluster) + 0.05 * (len(cluster) - 1)), 2),
        evidence=[_evidence(c) for c in cluster],
        valid_from=e.get("valid_from"),
        first_run=ctx.run_id,
        last_run=ctx.run_id,
    )
    ctx.store.entries[entry.id] = entry
    ctx.report.added.append(entry.id)
    return entry


def _add_question(ctx: RunContext, domain: str, text: str, entry_ids: list[str], context: str = "",
                  force: bool = False) -> str | None:
    """Add a reviewer question unless a similar one is open or this run's budget is spent.

    ``force`` is for contradictions: a reviewer must always be asked to settle those.
    """
    for q in ctx.store.open_questions():
        if fuzz.token_set_ratio(q.question, text) >= 85:
            q.entry_ids = sorted(set(q.entry_ids) | set(entry_ids))
            return None
    if not force and len(ctx.report.questions) >= ctx.settings.max_new_questions_per_run:
        ctx.report.questions_dropped += 1
        return None
    qid = ctx.store.next_question_id(domain)
    ctx.store.questions[qid] = OpenQuestion(id=qid, domain=domain, question=text.strip(), context=context,
                                            entry_ids=entry_ids, raised_run=ctx.run_id)
    ctx.report.questions.append(qid)
    return qid


def _prompt(ctx: RunContext, batch: list[tuple[int, list[dict], list]]) -> str:
    rulings = "\n".join(f"- {r.id} ({r.scope}): {r.text}" for r in ctx.store.rulings.values()) or "None yet."
    memory = ctx.memory.recall("reconciler", " ".join(cl[0]["entry"]["title"] for _, cl, _ in batch), k=5)
    parts = ["## Reviewer rulings (highest authority)", rulings, "",
             "## Lessons from earlier runs", "\n".join(f"- {m}" for m in memory) or "None yet.", ""]
    for idx, cluster, neighbours in batch:
        head = cluster[0]
        e = head["entry"]
        srcs = "; ".join(f"{c['source_system']} '{c['source_title']}'" for c in cluster)
        meta = []
        for c in cluster:
            item = ctx.items.get(c["source_id"])
            if item and item.metadata.get("index", {}).get("last_modified"):
                meta.append(f"{c['source_title']} last modified {item.metadata['index']['last_modified']}")
        parts += [
            f"### Candidate {idx} ({head['domain']}, {e['type']})",
            f"Title: {e['title']}",
            f"Statement: {e['statement']}",
            f"Evidence: {e.get('evidence_quote', '')[:400]}",
            f"Sources: {srcs}" + (f" ({'; '.join(meta)})" if meta else ""),
            f"Keys: {', '.join(e['keys'])}",
            "Similar existing entries:",
        ]
        for n, score in neighbours:
            ev = "; ".join(f"{x.source_system}: {x.location.split('/')[-1]}" for x in n.evidence[:3])
            diff = ""
            mine, theirs = _numbers(e["statement"]), _numbers(n.statement)
            if mine and theirs and mine != theirs:
                diff = f" NUMBERS DIFFER: {', '.join(sorted(mine))} vs {', '.join(sorted(theirs))}"
            parts.append(f"- {n.id} [{n.status.value}, {n.type}, sim {score:.0f}] {n.title}: {n.statement} "
                         f"(sources: {ev}){diff}")
        parts.append("")
    parts.append("Decide one action per candidate (use candidate_index).")
    return "\n".join(parts)


def _apply(ctx: RunContext, cluster: list[dict], d: ReconcileDecision) -> None:
    target = ctx.store.entries.get(d.target_id or "")
    action = d.action
    if action in ("duplicate", "update", "contradiction", "supersede") and target is None:
        action = "new"
    if action == "reject":
        ctx.report.notes.append(f"rejected candidate '{cluster[0]['entry']['title']}' ({d.authority_note or 'no reason'})")
        return
    if action == "new":
        entry = _new_entry(ctx, cluster)
        if d.question:
            _add_question(ctx, entry.domain, d.question, [entry.id])
        return
    assert target is not None
    if action == "duplicate":
        known = {(ev.source_id, ev.quote) for ev in target.evidence}
        for c in cluster:
            ev = _evidence(c)
            if (ev.source_id, ev.quote) not in known:
                target.evidence.append(ev)
        target.keys = list(dict.fromkeys([*target.keys, *(k for c in cluster for k in c["entry"]["keys"])]))[:25]
        target.confidence = round(min(0.99, target.confidence + 0.03), 2)
        target.touch(ctx.run_id)
        ctx.report.merged.append(target.id)
        return
    if action == "update":
        if d.merged_statement:
            target.statement = d.merged_statement.strip()
        target.evidence.extend(_evidence(c) for c in cluster)
        target.keys = list(dict.fromkeys([*target.keys, *(k for c in cluster for k in c["entry"]["keys"])]))[:25]
        if target.status == EntryStatus.APPROVED:
            target.status = EntryStatus.PROPOSED  # changed wording needs review again
        target.touch(ctx.run_id)
        ctx.report.updated.append(target.id)
        if d.question:
            _add_question(ctx, target.domain, d.question, [target.id])
        return
    entry = _new_entry(ctx, cluster)
    if action == "supersede":
        entry.supersedes = [target.id]
        entry.authority_note = d.authority_note
        target.status = EntryStatus.SUPERSEDED
        target.superseded_by = entry.id
        target.touch(ctx.run_id)
        ctx.report.superseded.append(target.id)
        if d.question:
            _add_question(ctx, entry.domain, d.question, [entry.id, target.id])
        return
    # contradiction: keep both, mark disputed, explain which side the authority order favours
    entry.contradicts = [target.id]
    target.contradicts = sorted(set(target.contradicts) | {entry.id})
    entry.status = EntryStatus.DISPUTED
    target.status = EntryStatus.DISPUTED
    note = d.authority_note or "Authority unclear."
    if d.winner == "candidate":
        entry.authority_note = f"Likely authoritative. {note}"
        target.authority_note = f"Likely stale: {entry.id} is favoured. {note}"
    elif d.winner == "existing":
        entry.authority_note = f"Likely stale: {target.id} is favoured. {note}"
        target.authority_note = f"Likely authoritative. {note}"
    else:
        entry.authority_note = note
    target.touch(ctx.run_id)
    ctx.report.contradictions.append(f"{entry.id} vs {target.id}")
    question = d.question or f"{entry.id} and {target.id} disagree. Which one is correct?"
    _add_question(ctx, entry.domain, question, [entry.id, target.id], context=note, force=True)


async def run(ctx: RunContext, state: dict) -> dict:
    cands = state.get("candidates", [])
    for c in cands:
        c["domain"] = normalise_domain(c.get("domain"))
    clusters = _cluster(cands)
    pending: list[tuple[int, list[dict], list]] = []
    low_conf: list[KnowledgeEntry] = []
    for idx, cluster in enumerate(clusters):
        head = cluster[0]["entry"]
        neighbours = ctx.store.similar(head["title"], head["statement"], head["keys"])
        if not neighbours:
            entry = _new_entry(ctx, cluster)
            if entry.confidence < LOW_CONFIDENCE:
                low_conf.append(entry)
        else:
            pending.append((idx, cluster, neighbours))

    prof = profile("reconciler")
    tools = [get_entry_tool(ctx), search_sources_tool(ctx)]
    for start in range(0, len(pending), BATCH):
        batch = pending[start:start + BATCH]
        try:
            res = await ctx.llm.structured(agent="reconciler", system=prof["system"], prompt=_prompt(ctx, batch),
                                           schema=ReconcileResult, weight="heavy", tools=tools)
            decisions = {d.candidate_index: d for d in res.decisions}
        except Exception as exc:
            ctx.report.errors.append(f"reconciler: batch {start}: {exc}; adding as new with a question")
            decisions = {}
        for idx, cluster, neighbours in batch:
            d = decisions.get(idx) or ReconcileDecision(
                candidate_index=idx, action="new",
                question=f"Is this new or a duplicate of {neighbours[0][0].id}? " + cluster[0]["entry"]["title"])
            _apply(ctx, cluster, d)

    # Question budget order: contradictions (always), reconciler questions, weakest new entries,
    # then the extractor's open questions.
    for entry in sorted(low_conf, key=lambda e: e.confidence):
        _add_question(ctx, entry.domain, f"Please confirm {entry.id}: {entry.statement}", [entry.id])

    for q in state.get("extractor_questions", []):
        related = [e.id for e in ctx.store.entries.values()
                   if e.last_run == ctx.run_id and any(ev.source_id == q["source_id"] for ev in e.evidence)][:5]
        domain = ctx.store.entries[related[0]].domain if related else normalise_domain(q.get("domain_hint"))
        _add_question(ctx, domain, q["question"], related, context=f"Raised while reading {q['source_title']}")

    touched = sorted({ctx.store.entries[i].domain for i in [*ctx.report.added, *ctx.report.updated, *ctx.report.merged]
                      if i in ctx.store.entries})
    ctx.report.domains_touched = sorted(set(ctx.report.domains_touched) | set(touched))
    ctx.log.info("reconciler: %s", json.dumps({"added": len(ctx.report.added), "updated": len(ctx.report.updated),
                                               "merged": len(ctx.report.merged),
                                               "contradictions": len(ctx.report.contradictions),
                                               "questions": len(ctx.report.questions),
                                               "questions_dropped": ctx.report.questions_dropped}))
    return {}
