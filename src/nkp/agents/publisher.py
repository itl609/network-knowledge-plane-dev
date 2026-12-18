"""Publisher: persist state, commit the vault, and open or update the PR."""

from __future__ import annotations

import json

from nkp.agents.schemas import PRSummary
from nkp.context import RunContext, profile
from nkp.models import RunReport, utcnow
from nkp.wiki.pr import build_pr_body


def _knowledge_changed(r: RunReport) -> bool:
    return any([r.added, r.updated, r.merged, r.contradictions, r.superseded, r.questions,
                r.rulings_applied, r.approved_on_merge])


def _branch_reports(ctx: RunContext, run_ids: list[str]) -> list[RunReport]:
    path = ctx.settings.wiki_path / ".nkp" / "state" / "runs.jsonl"
    out: list[RunReport] = []
    if path.exists():
        for line in path.read_text().splitlines():
            if line.strip():
                r = RunReport.model_validate(json.loads(line))
                if r.run_id in run_ids:
                    out.append(r)
    return out


async def _summary(ctx: RunContext, branch_ids: list[str], reports: list[RunReport]) -> PRSummary:
    r = ctx.report
    reports = reports or [r]
    added = len({i for x in reports for i in x.added})
    updated = len({i for x in reports for i in x.updated})
    contradictions = [c for x in reports for c in x.contradictions]
    fallback = PRSummary(
        headline=f"Knowledge update: {added} new, {updated} updated, "
                 f"{len(contradictions)} contradictions, {len(ctx.store.open_questions())} questions",
        highlights=[*(f"Contradiction: {c}" for c in contradictions[:3]),
                    *(f"Domains touched: {', '.join(r.domains_touched)}" for _ in [0] if r.domains_touched)],
    )
    if not branch_ids:
        return fallback
    listing = "\n".join(
        f"- {e.id} [{e.type}, {e.status.value}, conf {e.confidence:.2f}] {e.title}: {e.statement}"
        for e in (ctx.store.entries[i] for i in branch_ids[-80:] if i in ctx.store.entries))
    stats = json.dumps({"added": len(r.added), "updated": len(r.updated), "merged": len(r.merged),
                        "contradictions": r.contradictions, "questions": len(ctx.store.open_questions()),
                        "reviewer_actions": len(r.rulings_applied), "approved_on_merge": len(r.approved_on_merge)})
    try:
        return await ctx.llm.structured(agent="publisher", system=profile("publisher")["system"],
                                        prompt=f"Run stats: {stats}\n\nEntries in this PR:\n{listing}",
                                        schema=PRSummary)
    except Exception as exc:
        ctx.report.errors.append(f"publisher: summary: {exc}")
        return fallback


async def run(ctx: RunContext, state: dict) -> dict:
    store, settings, report = ctx.store, ctx.settings, ctx.report
    branch = state.get("branch") or "local"

    # 1. source hashes: keep the old hash for items whose extraction failed, so they are retried
    failed_keys = {i.split("#", 1)[0] for i in state.get("failed_item_ids", [])}
    if "new_hashes" in state:
        hashes = dict(state["new_hashes"])
        for k in failed_keys:
            if k in store.source_hashes:
                hashes[k] = store.source_hashes[k]
            else:
                hashes.pop(k, None)
        store.source_hashes = hashes

    # 2. remember which entries and runs belong to this branch (for approval on merge)
    touched = [*report.added, *report.updated, *report.merged, *report.superseded]
    be = store.state.setdefault("branch_entries", {})
    be[branch] = list(dict.fromkeys([*be.get(branch, []), *touched]))
    br = store.state.setdefault("branch_runs", {})
    br[branch] = [*br.get(branch, []), report.run_id]

    report.finished_at = utcnow()
    store.append_run(report)
    store.save()

    if not _knowledge_changed(report):
        report.notes.append("No knowledge changes in this run.")

    wiki = ctx.wiki
    if not wiki.is_repo:
        ctx.log.info("publisher: wiki path is not a git repo; files written locally only")
        return {"published": False}
    committed = wiki.commit_all(f"knowledge: {report.run_id} (+{len(report.added)} ~{len(report.updated)} "
                                f"!{len(report.contradictions)} ?{len(report.questions)} "
                                f"reviewer:{len(report.rulings_applied)} approved:{len(report.approved_on_merge)})")
    if not committed:
        ctx.log.info("publisher: nothing to commit")
        return {"published": False}
    if not (settings.publish and ctx.github):
        ctx.log.info("publisher: committed locally on %s (publishing disabled)", branch)
        return {"published": False}

    wiki.push(branch)
    reports = _branch_reports(ctx, br[branch])
    summary = await _summary(ctx, be[branch], reports)
    body = build_pr_body(store, be[branch], reports, summary.headline, summary.highlights,
                         wiki_url=f"https://github.com/{settings.wiki_repo}/blob/{branch}")
    title = f"Knowledge update: {summary.headline}"[:120] if not summary.headline.lower().startswith("knowledge") \
        else summary.headline[:120]
    pr = state.get("open_pr") or ctx.github.pr_for_branch(branch)
    if pr:
        pr = ctx.github.update_pr(pr["number"], title, body)
    else:
        pr = ctx.github.create_pr(branch, settings.wiki_base_branch, title, body)
        try:
            ctx.github.add_labels(pr["number"], ["knowledge-update"])
            ctx.github.request_reviewers(pr["number"], settings.reviewers)
        except Exception as exc:  # labels/reviewers are best effort
            report.errors.append(f"publisher: labels/reviewers: {exc}")
    report.pr_url = pr["html_url"]
    ctx.log.info("publisher: PR %s", report.pr_url)
    return {"published": True, "pr_url": report.pr_url}
