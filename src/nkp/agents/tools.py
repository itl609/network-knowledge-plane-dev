"""Tools agents can call during an LLM turn.

The same functions are exposed to other agents over MCP (``nkp.mcp_server``),
in the spirit of the Hermes deck's Wrapster layer: the model asks for exactly
the slice of data it needs instead of receiving whole tables.
"""

from __future__ import annotations

import json

from pydantic import BaseModel, Field

from nkp.context import RunContext
from nkp.llm.base import ToolSpec


class QueryTableParams(BaseModel):
    sql: str = Field(description="Read-only DuckDB SQL (SELECT/WITH/DESCRIBE/SUMMARIZE). Quote table names.")
    limit: int = Field(default=30, description="Rows to return, 1 to 200")


class SearchParams(BaseModel):
    query: str = Field(description="Keywords or identifiers to look for")
    k: int = Field(default=5, description="Results to return, 1 to 10")


class EntryParams(BaseModel):
    entry_id: str


def query_table_tool(ctx: RunContext) -> ToolSpec:
    def run(p: QueryTableParams) -> str:
        return json.dumps(ctx.catalog.query(p.sql, min(200, max(1, p.limit))), default=str)[:12000]

    tables = ", ".join(sorted(ctx.catalog.tables()))[:3000]
    return ToolSpec(
        name="query_table",
        description=f"Run read-only SQL over the source catalogue. Tables: {tables}",
        params=QueryTableParams,
        handler=run,
    )


def search_sources_tool(ctx: RunContext) -> ToolSpec:
    def run(p: SearchParams) -> str:
        return json.dumps(ctx.docindex.search(p.query, min(10, max(1, p.k))))[:8000]

    return ToolSpec(
        name="search_sources",
        description="Full-text search across documents, code and logs from every source system.",
        params=SearchParams,
        handler=run,
    )


def get_entry_tool(ctx: RunContext) -> ToolSpec:
    def run(p: EntryParams) -> str:
        e = ctx.store.entries.get(p.entry_id)
        return e.model_dump_json() if e else json.dumps({"error": f"no entry {p.entry_id}"})

    return ToolSpec(
        name="get_entry",
        description="Fetch one existing knowledge entry with its evidence and status.",
        params=EntryParams,
        handler=run,
    )
