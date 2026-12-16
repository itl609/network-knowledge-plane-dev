"""Learner: close the loop with reviewers. Runs first in every run.

1. Entries from merged knowledge PRs become ``approved``.
2. Every new human comment on a knowledge PR is interpreted into actions:
   answers, approvals, rejections, corrections and general rulings.
3. Rulings are stored in ``kb/rulings.jsonl`` and in the ``reviewer-rulings``
   memory bank; corrections and rejections are retained in the Classifier's
   and Extractor's banks, so later runs behave differently.
"""

from __future__ import annotations

import re

from nkp.agents.schemas import ReviewAction, ReviewInterpretation
from nkp.context import RunContext, profile
from nkp.domains import normalise_domain
from nkp.models import EntryStatus, Ruling

Q_ID = re.compile(r"\bQ-[A-Z]+-\d{4}\b")
E_ID = re.compile(r"\b(?:METRO|CDN|SC|POP|PNT|MOBILE|SHARED)-(?:FACT|REL|RULE|PRAC|DEC|DEF|LES|ISS)-\d{4}\b")


def _context_for(ctx: RunContext, comment: dict) -> str:
    qids = set(Q_ID.findall(comment["body"]))
    eids = set(E_ID.findall(comment["body"]) + E_ID.findall(comment.get("line_text") or ""))
    for q in qids:
        if q in ctx.store.questions:
            eids |= set(ctx.store.questions[q].entry_ids)
    lines = ["## Questions referenced"]
    for q in sorted(qids):
        if q in ctx.store.questions:
            oq = ctx.store.questions[q]
            lines.append(f"- {oq.id} [{oq.status}] {oq.question} (entries: {', '.join(oq.entry_ids)})")
    if not qids:
        lines += [f"- {q.id}: {q.question} (entries: {', '.join(q.entry_ids)})" for q in ctx.store.open_questions()[:15]]
    lines.append("## Entries referenced")
    for e in sorted(eids):
        if e in ctx.store.entries:
            x = ctx.store.entries[e]
            lines.append(f"- {x.id} [{x.status.value}, {x.domain}] {x.title}: {x.statement}"
                         + (f" (contradicts {', '.join(x.contradicts)})" if x.contradicts else ""))
    if comment.get("line_text"):
        lines += ["## Diff lines the comment is attached to", comment["line_text"]]
    return "\n".join(lines)


def _fallback(comment: dict) -> ReviewInterpretation:
    """Deterministic parsing of the documented command forms, used if the LLM fails."""
    actions: list[ReviewAction] = []
    for line in comment["body"].splitlines():
        s = line.strip()
        low = s.lower()
        if low.startswith("approve"):
            actions.append(ReviewAction(kind="approve", entry_ids=E_ID.findall(s)))
        elif low.startswith("reject"):
            actions.append(ReviewAction(kind="reject", entry_ids=E_ID.findall(s), answer=s))
        elif low.startswith("ruling:"):
            actions.append(ReviewAction(kind="ruling", ruling=s.split(":", 1)[1].strip(), ruling_scope="SHARED"))
        elif (m := Q_ID.match(s)):
            actions.append(ReviewAction(kind="answer", question_id=m.group(0), answer=s[len(m.group(0)):].lstrip(" :-")))
    return ReviewInterpretation(actions=actions)


def _add_ruling(ctx: RunContext, text: str, scope: str, source: str, qid: str | None, eids: list[str]) -> str:
    rid = ctx.store.next_ruling_id()
    ctx.store.rulings[rid] = Ruling(id=rid, text=text, scope=normalise_domain(scope), source=source,
                                    question_id=qid, entry_ids=eids)
    ctx.memory.retain("reviewer-rulings", text, context=source, tags=[scope or "SHARED"])
    return rid


def apply_action(ctx: RunContext, a: ReviewAction, comment: dict, pr_number: int) -> str | None:
    store = ctx.store
    who = f"@{comment['author']} (PR #{pr_number})"
    ids = [i for i in a.entry_ids if i in store.entries]
    if a.kind == "approve" and ids:
        for i in ids:
            e = store.entries[i]
            e.status = EntryStatus.APPROVED
            e.verified_by = list(dict.fromkeys([*e.verified_by, who]))
            e.touch(ctx.run_id)
        return f"approved {', '.join(ids)} ({who})"
    if a.kind == "reject" and ids:
        for i in ids:
            e = store.entries[i]
            e.status = EntryStatus.REJECTED
            e.touch(ctx.run_id)
            ctx.memory.retain("extractor", f"Reviewer rejected '{e.title}': {e.statement}. Reason: {a.answer or 'not given'}",
                              context=who, tags=[e.domain])
        return f"rejected {', '.join(ids)} ({who})"
    if a.kind == "correct" and ids:
        out = []
        for i in ids:
            e = store.entries[i]
            if a.corrected_statement:
                e.statement = a.corrected_statement.strip()
            new_dom = normalise_domain(a.corrected_domain) if a.corrected_domain else e.domain
            if new_dom != e.domain:
                ctx.memory.retain("classifier", f"'{e.title}' belongs to {new_dom}, not {e.domain}.", context=who,
                                  tags=[new_dom, e.domain])
                new = e.model_copy(deep=True)
                new.id = store.next_entry_id(new_dom, e.type)
                new.domain = new_dom
                new.supersedes = [e.id]
                new.first_run = ctx.run_id
                store.entries[new.id] = new
                e.status = EntryStatus.SUPERSEDED
                e.superseded_by = new.id
                ctx.report.added.append(new.id)
                out.append(f"{e.id}->{new.id}")
            e.verified_by = list(dict.fromkeys([*e.verified_by, who]))
            e.touch(ctx.run_id)
            ctx.report.updated.append(e.id)
        return f"corrected {', '.join(out or ids)} ({who})"
    if a.kind == "answer" and a.question_id in store.questions:
        q = store.questions[a.question_id]
        q.status = "answered"
        q.answer = a.answer
        q.answered_by = who
        q.answered_run = ctx.run_id
        msg = f"answered {q.id}"
        if a.winner_entry_id and a.winner_entry_id in store.entries:
            win = store.entries[a.winner_entry_id]
            for loser_id in [*win.contradicts, *(i for i in q.entry_ids if i != win.id)]:
                loser = store.entries.get(loser_id)
                if loser and loser.id != win.id and loser.status == EntryStatus.DISPUTED:
                    loser.status = EntryStatus.SUPERSEDED
                    loser.superseded_by = win.id
                    loser.touch(ctx.run_id)
                    ctx.report.superseded.append(loser.id)
            win.status = EntryStatus.APPROVED
            win.authority_note = f"Confirmed by {who}: {a.answer}"
            win.verified_by = list(dict.fromkeys([*win.verified_by, who]))
            win.touch(ctx.run_id)
            msg += f", {win.id} wins"
        if a.answer:
            _add_ruling(ctx, a.ruling or f"{q.question} Answer: {a.answer}", a.ruling_scope or q.domain, who, q.id, q.entry_ids)
        return msg
    if a.kind == "ruling" and a.ruling:
        rid = _add_ruling(ctx, a.ruling, a.ruling_scope or "SHARED", who, a.question_id, ids)
        return f"ruling {rid} ({who})"
    return None


def approve_merged(ctx: RunContext, merged: list[dict]) -> None:
    done = set(ctx.store.state.get("merged_processed", []))
    branch_entries = ctx.store.state.get("branch_entries", {})
    for pr in merged:
        if pr["number"] in done:
            continue
        for i in branch_entries.get(pr["head"]["ref"], []):
            e = ctx.store.entries.get(i)
            if e and e.status == EntryStatus.PROPOSED:
                e.status = EntryStatus.APPROVED
                e.verified_by = list(dict.fromkeys([*e.verified_by, f"merged in PR #{pr['number']}"]))
                ctx.report.approved_on_merge.append(i)
        done.add(pr["number"])
    ctx.store.state["merged_processed"] = sorted(done)


async def run(ctx: RunContext, state: dict) -> dict:
    gh = ctx.github
    if gh is None:
        return {}
    try:
        prs = gh.list_prs("all")
    except Exception as exc:
        ctx.report.errors.append(f"learner: cannot list PRs: {exc}")
        return {}
    approve_merged(ctx, [p for p in prs if p.get("merged_at")])
    seen = set(ctx.store.state.get("seen_comments", []))
    prof = profile("learner")
    recent = [p for p in prs if p["state"] == "open" or p.get("merged_at")][:10]
    for pr in recent:
        try:
            comments = [c for c in gh.feedback(pr["number"]) if c["id"] not in seen]
        except Exception as exc:
            ctx.report.errors.append(f"learner: PR #{pr['number']} comments: {exc}")
            continue
        for c in comments:
            prompt = f"## Comment by @{c['author']}\n{c['body']}\n\n{_context_for(ctx, c)}"
            try:
                interp = await ctx.llm.structured(agent="learner", system=prof["system"], prompt=prompt,
                                                  schema=ReviewInterpretation, weight="heavy")
            except Exception as exc:
                ctx.report.errors.append(f"learner: comment {c['id']}: {exc}; using command parsing")
                interp = _fallback(c)
            if not ctx.settings.dry_run_learning:
                for a in interp.actions:
                    msg = apply_action(ctx, a, c, pr["number"])
                    if msg:
                        ctx.report.rulings_applied.append(msg)
            seen.add(c["id"])
    ctx.store.state["seen_comments"] = sorted(seen)
    ctx.log.info("learner: %d approvals on merge, %d reviewer actions",
                 len(ctx.report.approved_on_merge), len(ctx.report.rulings_applied))
    touched = {ctx.store.entries[i].domain for i in ctx.report.approved_on_merge if i in ctx.store.entries}
    ctx.report.domains_touched = sorted(set(ctx.report.domains_touched) | touched)
    return {}
