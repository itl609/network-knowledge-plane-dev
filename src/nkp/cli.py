"""Command line: ``nkp run | ingest | render | eval | mcp | graph``."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Optional

import typer

from nkp.config import load_settings

app = typer.Typer(add_completion=False, help="NDSS Network Knowledge Plane")


@app.command()
def run(
    config: Path = typer.Option(Path("nkp.yaml"), help="Settings file"),
    wiki: Optional[Path] = typer.Option(None, help="Local clone of the wiki repo"),
    exclude: list[str] = typer.Option([], help="Glob of item ids to skip (repeatable)"),
    no_publish: bool = typer.Option(False, "--no-publish", help="Write and commit locally; no push or PR"),
    provider: Optional[str] = typer.Option(None, help="copilot | replay"),
    max_items: Optional[int] = typer.Option(None, help="Cap changed items processed this run"),
) -> None:
    """Run the agentic loop once (what the schedule calls)."""
    from nkp.runner import run_once

    s = load_settings(config, wiki_path=wiki, llm_provider=provider, max_items_per_run=max_items)
    if exclude:
        s.exclude = [*s.exclude, *exclude]
    if no_publish:
        s.publish = False
    report = asyncio.run(run_once(s))
    typer.echo(json.dumps({"run": report.run_id, "changed_items": report.items_changed, "added": len(report.added),
                           "updated": len(report.updated), "merged": len(report.merged),
                           "contradictions": report.contradictions, "questions": len(report.questions),
                           "reviewer_actions": len(report.rulings_applied), "errors": len(report.errors),
                           "pr": report.pr_url}, indent=1))


@app.command()
def ingest(config: Path = typer.Option(Path("nkp.yaml"))) -> None:
    """Dry run of the ingestion layer: list items, data classes and profiles. No LLM."""
    from collections import Counter

    from nkp.connectors.base import build_connectors
    from nkp.ingestion.catalog import Catalog
    from nkp.ingestion.parse import parse

    s = load_settings(config)
    conns, _ = build_connectors(s.sources_file)
    cat = Catalog(Path(s.work_dir) / "ingest_preview.duckdb")
    counts: Counter = Counter()
    for c in conns:
        for ref in c.discover():
            for item in parse(c.fetch(ref), Path(s.work_dir) / "raw_preview", cat, s.max_chars_per_item):
                counts[(item.source_system, item.data_class)] += 1
    for (system, dc), n in sorted(counts.items()):
        typer.echo(f"{n:4d}  {system:28s} {dc}")
    cat.close()


@app.command()
def render(config: Path = typer.Option(Path("nkp.yaml")), wiki: Optional[Path] = typer.Option(None)) -> None:
    """Re-render the vault pages from kb/*.jsonl (no LLM)."""
    from nkp.domains import ALL_SCOPES
    from nkp.store.kb import KnowledgeStore
    from nkp.wiki.render import render_domain, render_index

    s = load_settings(config, wiki_path=wiki)
    store = KnowledgeStore.load(s.wiki_path)
    for d in ALL_SCOPES:
        (s.wiki_path / "domains" / f"{d}.md").write_text(render_domain(d, store))
    (s.wiki_path / "index.md").write_text(render_index(store))
    typer.echo(f"rendered {len(ALL_SCOPES)} pages from {len(store.entries)} entries")


@app.command("eval")
def evaluate(
    config: Path = typer.Option(Path("nkp.yaml")),
    wiki: Optional[Path] = typer.Option(None),
    pack: Path = typer.Option(Path("sample_data/ndss_kp_sample_pack")),
    no_llm: bool = typer.Option(False, "--no-llm", help="Fact coverage only"),
) -> None:
    """Score the wiki against the sample pack's ground truth."""
    from nkp.eval.score import evaluate as run_eval
    from nkp.llm.base import build_llm
    from nkp.store.kb import KnowledgeStore

    s = load_settings(config, wiki_path=wiki)
    llm = None if no_llm else build_llm(s)

    async def go():
        try:
            return await run_eval(KnowledgeStore.load(s.wiki_path), llm, pack, Path(s.work_dir) / "eval")
        finally:
            if llm is not None:
                await llm.aclose()

    asyncio.run(go())
    typer.echo((Path(s.work_dir) / "eval" / "eval.md").read_text())


@app.command()
def mcp(config: Path = typer.Option(Path("nkp.yaml")), wiki: Optional[Path] = typer.Option(None)) -> None:
    """Serve the knowledge base over MCP (stdio)."""
    from nkp.mcp_server import build_server

    s = load_settings(config, wiki_path=wiki)
    build_server(s.wiki_path).run()


@app.command()
def graph(config: Path = typer.Option(Path("nkp.yaml"))) -> None:
    """Print the agent graph as Mermaid."""
    from nkp.graph import build_graph

    class _Stub:  # graph topology does not need live services
        report = None
        log = None

    typer.echo(build_graph(_Stub()).get_graph().draw_mermaid())  # type: ignore[arg-type]


if __name__ == "__main__":
    app()
