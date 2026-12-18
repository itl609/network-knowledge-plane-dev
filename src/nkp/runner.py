"""One scheduled run, end to end: prepare the wiki branch, build services, run the graph."""

from __future__ import annotations

import json
import logging
import shutil
from pathlib import Path

from nkp.config import Settings
from nkp.connectors.base import build_connectors
from nkp.context import RunContext, new_run_id
from nkp.github.client import GitHubClient
from nkp.github.gitops import WikiRepo
from nkp.graph import build_graph, checkpoint_path
from nkp.ingestion.catalog import Catalog
from nkp.ingestion.docindex import DocIndex
from nkp.llm.base import LLM, build_llm
from nkp.memory.base import build_memory
from nkp.models import RunReport
from nkp.store.kb import KnowledgeStore

log = logging.getLogger("nkp")


def setup_logging(work_dir: Path, run_id: str, level: int = logging.INFO) -> Path:
    logs = work_dir / "logs"
    logs.mkdir(parents=True, exist_ok=True)
    path = logs / f"{run_id}.log"
    root = logging.getLogger()
    root.setLevel(level)
    fmt = logging.Formatter("%(asctime)s %(levelname)s %(name)s %(message)s")
    for h in list(root.handlers):
        root.removeHandler(h)
    for h in (logging.StreamHandler(), logging.FileHandler(path)):
        h.setFormatter(fmt)
        root.addHandler(h)
    for noisy in ("httpx", "httpcore"):
        logging.getLogger(noisy).setLevel(logging.WARNING)
    return path


def prepare_wiki(settings: Settings, wiki: WikiRepo, gh: GitHubClient | None,
                 run_id: str) -> tuple[str, dict | None, bool]:
    """Pick the branch this run writes to: the open knowledge PR's branch, a pushed branch that
    never got its PR, or a new branch from main. The flag says the branch still needs a PR."""
    if not wiki.is_repo:
        settings.wiki_path.mkdir(parents=True, exist_ok=True)
        return "local", None, False
    if gh is None:
        return wiki.current_branch(), None, False
    open_pr = gh.open_pr()
    if open_pr:
        branch = open_pr["head"]["ref"]
        wiki.checkout_pr_branch(branch)
        return branch, open_pr, False
    # A branch pushed by a run that failed before its PR was opened: continue on it, so its
    # knowledge is not extracted again, and open the PR at the end of this run.
    stale = gh.unpublished_branch() if hasattr(gh, "unpublished_branch") else None
    if stale:
        log.info("continuing on %s, which was pushed but has no PR yet", stale)
        wiki.checkout_pr_branch(stale)
        return stale, None, True
    branch = f"nkp/update-{run_id.removeprefix('run-')}"
    wiki.new_branch(branch, settings.wiki_base_branch)
    return branch, None, False


async def run_once(settings: Settings, llm: LLM | None = None, github: GitHubClient | None = None,
                   run_id: str | None = None) -> RunReport:
    run_id = run_id or new_run_id()
    work = Path(settings.work_dir)
    setup_logging(work, run_id)
    for stale in ("catalog.duckdb", "catalog.duckdb.wal", "docindex.sqlite", "raw"):
        p = work / stale
        if p.is_dir():
            shutil.rmtree(p)
        elif p.exists():
            p.unlink()

    wiki = WikiRepo(settings.wiki_path)
    token = settings.github_token
    gh = github if github is not None else (
        GitHubClient(settings.wiki_repo, token) if settings.publish and token and wiki.is_repo else None)
    branch, open_pr, needs_pr = prepare_wiki(settings, wiki, gh, run_id)
    log.info("run %s on branch %s (open PR: %s)", run_id, branch, open_pr["number"] if open_pr else "none")

    connectors, extra = build_connectors(settings.sources_file)
    own_llm = llm is None
    llm = llm or build_llm(settings)
    ctx = RunContext(
        settings=settings,
        llm=llm,
        memory=build_memory(settings, settings.wiki_path),
        store=KnowledgeStore.load(settings.wiki_path),
        catalog=Catalog(work / "catalog.duckdb"),
        docindex=DocIndex(work / "docindex.sqlite"),
        connectors=connectors,
        sources_extra=extra,
        github=gh,
        wiki=wiki,
        run_id=run_id,
    )
    try:
        try:
            from langgraph.checkpoint.sqlite.aio import AsyncSqliteSaver

            async with AsyncSqliteSaver.from_conn_string(str(checkpoint_path(ctx))) as saver:
                graph = build_graph(ctx, checkpointer=saver)
                final = await graph.ainvoke(
                    {"run_id": run_id, "branch": branch, "open_pr": open_pr, "needs_pr": needs_pr, "trace": []},
                    config={"configurable": {"thread_id": run_id}, "recursion_limit": 40},
                )
        except ImportError:  # pragma: no cover
            graph = build_graph(ctx)
            final = await graph.ainvoke({"run_id": run_id, "branch": branch, "open_pr": open_pr, "needs_pr": needs_pr, "trace": []})
        ctx.report.notes.append("agents: " + " -> ".join(final.get("trace", [])))
    finally:
        ctx.catalog.close()
        ctx.docindex.close()
        if own_llm:
            await llm.aclose()
    reports = work / "reports"
    reports.mkdir(parents=True, exist_ok=True)
    (reports / f"{run_id}.json").write_text(json.dumps(ctx.report.model_dump(mode="json"), indent=1))
    log.info("run %s finished: %s", run_id, json.dumps({
        "changed": ctx.report.items_changed, "added": len(ctx.report.added), "updated": len(ctx.report.updated),
        "contradictions": len(ctx.report.contradictions), "questions": len(ctx.report.questions),
        "errors": len(ctx.report.errors), "pr": ctx.report.pr_url}))
    return ctx.report
