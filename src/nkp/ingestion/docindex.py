"""Full-text index over document, code and log text (SQLite FTS5).

Stands in for the diagram's OpenSearch log and doc store. Agents use it through
the ``search_docs`` tool to pull related passages from other sources while
extracting or reconciling.
"""

from __future__ import annotations

import re
import sqlite3
from pathlib import Path

_WORD = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.\-]+")


class DocIndex:
    def __init__(self, db_path: Path, chunk_chars: int = 1200):
        db_path.parent.mkdir(parents=True, exist_ok=True)
        self.con = sqlite3.connect(str(db_path))
        self.chunk_chars = chunk_chars
        self.con.execute(
            "CREATE VIRTUAL TABLE IF NOT EXISTS chunks USING fts5("
            "source_id UNINDEXED, source_system UNINDEXED, title, body, tokenize='porter unicode61')"
        )

    def close(self) -> None:
        self.con.commit()
        self.con.close()

    def add(self, source_id: str, source_system: str, title: str, text: str) -> int:
        self.con.execute("DELETE FROM chunks WHERE source_id = ?", (source_id,))
        n = 0
        for chunk in _chunks(text, self.chunk_chars):
            self.con.execute(
                "INSERT INTO chunks(source_id, source_system, title, body) VALUES (?,?,?,?)",
                (source_id, source_system, title, chunk),
            )
            n += 1
        self.con.commit()
        return n

    def search(self, query: str, k: int = 5, exclude_source: str | None = None) -> list[dict]:
        terms = [t for t in _WORD.findall(query) if len(t) > 2][:12]
        if not terms:
            return []
        match = " OR ".join('"' + t.replace('"', "") + '"' for t in terms)
        rows = self.con.execute(
            "SELECT source_id, source_system, title, snippet(chunks, 3, '[', ']', ' … ', 40) "
            "FROM chunks WHERE chunks MATCH ? ORDER BY rank LIMIT ?",
            (match, k * 3),
        ).fetchall()
        out: list[dict] = []
        for sid, system, title, snip in rows:
            if exclude_source and sid == exclude_source:
                continue
            out.append({"source_id": sid, "source_system": system, "title": title, "snippet": snip})
            if len(out) >= k:
                break
        return out


def _chunks(text: str, size: int) -> list[str]:
    paras = [p.strip() for p in re.split(r"\n\s*\n", text) if p.strip()]
    out: list[str] = []
    buf = ""
    for p in paras:
        if len(buf) + len(p) + 2 > size and buf:
            out.append(buf)
            buf = ""
        while len(p) > size:
            out.append(p[:size])
            p = p[size:]
        buf = f"{buf}\n\n{p}" if buf else p
    if buf:
        out.append(buf)
    return out
