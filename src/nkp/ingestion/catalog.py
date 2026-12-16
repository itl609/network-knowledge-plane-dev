"""Tabular catalogue on DuckDB.

DuckDB stands in for the diagram's Trino lakehouse: tables from any source are
registered under a stable name and queried with SQL. Swapping in Trino or
BigQuery later means implementing the same three methods (``register_file``,
``profile``, ``query``) against that engine.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

import duckdb

_SAFE = re.compile(r"[^a-zA-Z0-9_]+")


def table_name_for(item_id: str) -> str:
    path, _, sheet = item_id.partition("#")
    stem = Path(path).stem + (f"_{sheet}" if sheet else "")
    name = _SAFE.sub("_", stem).strip("_").lower()
    if not name or name[0].isdigit():
        name = f"t_{name}"
    return name[:60]


class Catalog:
    def __init__(self, db_path: Path):
        db_path.parent.mkdir(parents=True, exist_ok=True)
        self.db_path = db_path
        self.con = duckdb.connect(str(db_path))

    def close(self) -> None:
        self.con.close()

    # ------------------------------------------------------------------
    def register_file(self, table: str, path: Path, fmt: str) -> int:
        """Create or replace ``table`` from a local file. Returns row count."""
        p = str(path).replace("'", "''")
        if fmt == "csv":
            src = f"read_csv_auto('{p}', header=true, sample_size=-1)"
        elif fmt in ("json", "jsonl"):
            src = f"read_json_auto('{p}', format='newline_delimited')"
        else:
            raise ValueError(f"cannot register format {fmt}")
        self.con.execute(f'CREATE OR REPLACE TABLE "{table}" AS SELECT * FROM {src}')
        return int(self.con.execute(f'SELECT count(*) FROM "{table}"').fetchone()[0])

    def tables(self) -> list[str]:
        return [r[0] for r in self.con.execute("SHOW TABLES").fetchall()]

    def query(self, sql: str, limit: int = 50) -> dict[str, Any]:
        """Run a read-only query. Only SELECT/WITH/DESCRIBE/SHOW are allowed."""
        head = sql.strip().split(None, 1)[0].upper() if sql.strip() else ""
        if head not in {"SELECT", "WITH", "DESCRIBE", "SHOW", "SUMMARIZE"}:
            return {"error": "only read-only SELECT/WITH/DESCRIBE/SHOW/SUMMARIZE queries are allowed"}
        try:
            cur = self.con.execute(sql)
            cols = [d[0] for d in cur.description] if cur.description else []
            rows = cur.fetchmany(limit)
            return {"columns": cols, "rows": [[_jsonable(v) for v in r] for r in rows], "truncated_at": limit}
        except Exception as exc:  # surfaced to the agent so it can fix its SQL
            return {"error": str(exc)}

    def profile(self, table: str, sample_rows: int = 5, full_text_max_rows: int = 150,
                full_text_max_chars: int = 16000) -> str:
        """Compact, LLM-friendly description of a table."""
        n = int(self.con.execute(f'SELECT count(*) FROM "{table}"').fetchone()[0])
        cols = self.con.execute(f'DESCRIBE "{table}"').fetchall()
        lines = [f"Table `{table}`: {n} rows, {len(cols)} columns."]
        for name, ctype, *_ in cols:
            q = f'"{name}"'
            stats = self.con.execute(
                f'SELECT count(DISTINCT {q}), min({q})::VARCHAR, max({q})::VARCHAR, '
                f'sum(CASE WHEN {q} IS NULL THEN 1 ELSE 0 END) FROM "{table}"'
            ).fetchone()
            distinct, mn, mx, nulls = stats
            desc = f"- {name} ({ctype}): {distinct} distinct"
            if nulls:
                desc += f", {nulls} null"
            if distinct and distinct <= 12 and "VARCHAR" in ctype.upper():
                top = self.con.execute(
                    f'SELECT {q}, count(*) c FROM "{table}" GROUP BY 1 ORDER BY c DESC LIMIT 12'
                ).fetchall()
                desc += "; values: " + ", ".join(f"{_short(v)} ({c})" for v, c in top)
            elif mn is not None:
                desc += f"; range {_short(mn)} .. {_short(mx)}"
            lines.append(desc)
        if 0 < n <= full_text_max_rows:
            text = self._as_csv(table, n)
            if len(text) <= full_text_max_chars:
                lines.append(f"All {n} rows (CSV):")
                lines.append(text)
                return "\n".join(lines)
        lines.append(f"Sample of {min(sample_rows, n)} rows (CSV):")
        lines.append(self._as_csv(table, sample_rows))
        return "\n".join(lines)

    def _as_csv(self, table: str, limit: int) -> str:
        cur = self.con.execute(f'SELECT * FROM "{table}" LIMIT {int(limit)}')
        cols = [d[0] for d in cur.description]
        out = [",".join(cols)]
        for row in cur.fetchall():
            out.append(",".join(_csv_cell(v) for v in row))
        return "\n".join(out)


def _short(v: Any, n: int = 40) -> str:
    s = str(v)
    return s if len(s) <= n else s[: n - 1] + "…"


def _csv_cell(v: Any) -> str:
    if v is None:
        return ""
    s = json.dumps(v, default=str) if isinstance(v, (dict, list)) else str(v)
    if any(ch in s for ch in [",", "\n", '"']):
        s = '"' + s.replace('"', '""') + '"'
    return s


def _jsonable(v: Any) -> Any:
    if isinstance(v, (int, float, str, bool)) or v is None:
        return v
    return str(v)
