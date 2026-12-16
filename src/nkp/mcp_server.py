"""MCP server over the published knowledge (the arrow between the loop and the vault).

Future agents (work prioritisation, network intents, upgrade suggestions) can
connect to this server instead of parsing Markdown. Run with ``nkp mcp``.
"""

from __future__ import annotations

from pathlib import Path

from fastmcp import FastMCP

from nkp.domains import ALL_SCOPES, domain_title
from nkp.eval.score import retrieve
from nkp.store.kb import KnowledgeStore


def build_server(wiki_path: Path) -> FastMCP:
    mcp = FastMCP("nkp-knowledge")

    def store() -> KnowledgeStore:
        return KnowledgeStore.load(wiki_path)  # reload on every call: always the latest checkout

    @mcp.tool
    def list_domains() -> list[dict]:
        """Domains with entry and open-question counts."""
        s = store()
        return [{"domain": d, "title": domain_title(d), "entries": len(s.active(d)),
                 "open_questions": len(s.open_questions(d))} for d in ALL_SCOPES]

    @mcp.tool
    def search_knowledge(query: str, domain: str | None = None, k: int = 10) -> list[dict]:
        """Find knowledge entries relevant to a question or identifiers (device, link, TG, INC...)."""
        s = store()
        hits = retrieve(s, query, k=k * 3)
        hits = [e for e in hits if domain is None or e.domain == domain.upper()][:k]
        return [e.model_dump(mode="json", include={"id", "type", "domain", "title", "statement", "status",
                                                   "confidence", "keys", "contradicts"}) for e in hits]

    @mcp.tool
    def get_entry(entry_id: str) -> dict:
        """One entry with its evidence, status and links."""
        e = store().entries.get(entry_id)
        return e.model_dump(mode="json") if e else {"error": f"no entry {entry_id}"}

    @mcp.tool
    def domain_rules(domain: str) -> list[dict]:
        """Approved or proposed rules, thresholds and policies for a domain."""
        s = store()
        return [e.model_dump(mode="json", include={"id", "title", "statement", "status", "confidence"})
                for e in s.active(domain.upper()) if e.type == "rule"]

    @mcp.tool
    def list_open_questions(domain: str | None = None) -> list[dict]:
        """Questions the agents are waiting for reviewers to answer."""
        return [q.model_dump(mode="json") for q in store().open_questions(domain.upper() if domain else None)]

    return mcp
