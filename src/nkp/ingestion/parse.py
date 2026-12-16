"""Turn a connector's ``RawItem`` into format-neutral ``SourceItem`` objects.

Handling depends on the *data class*, not the source system:

* document -> extracted text (PDF, Markdown, JSON policy files)
* code     -> source text with its path (Python, YAML, CI, git logs)
* log      -> a digest: time span, message templates, warnings and errors
* table    -> registered in the DuckDB catalogue; the Profiler describes it

Add a format by adding a branch here; connectors and agents stay unchanged.
"""

from __future__ import annotations

import csv
import hashlib
import io
import json
import re
from collections import Counter
from pathlib import Path

from nkp.ingestion.catalog import Catalog, table_name_for
from nkp.models import RawItem, SourceItem


def content_hash(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()[:16]


def _title(raw: RawItem) -> str:
    idx = raw.ref.metadata.get("index") or {}
    if idx.get("title"):
        return str(idx["title"])
    return Path(raw.ref.item_id.split("#")[0]).name


def _base(raw: RawItem, **kw) -> SourceItem:
    ref = raw.ref
    meta = dict(ref.metadata)
    return SourceItem(
        id=f"{ref.connector}:{ref.item_id}",
        source_system=ref.source_system,
        data_class=ref.data_class,
        title=_title(raw),
        location=ref.location,
        format=ref.format,
        content_hash=content_hash(raw.content),
        metadata=meta,
        fetched_at=raw.fetched_at,
        **kw,
    )


def parse(raw: RawItem, raw_dir: Path, catalog: Catalog, max_chars: int = 24000) -> list[SourceItem]:
    dc = raw.ref.data_class
    fmt = raw.ref.format
    if dc == "table":
        return _parse_table(raw, raw_dir, catalog)
    if dc == "log":
        return [_base(raw, text=_log_digest(raw.content.decode("utf-8", "replace"), max_chars))]
    if fmt == "pdf":
        return [_base(raw, text=_pdf_text(raw.content)[:max_chars])]
    text = raw.content.decode("utf-8", "replace")
    if fmt == "json":
        try:
            text = json.dumps(json.loads(text), indent=1)
        except json.JSONDecodeError:
            pass
    header = f"# File: {raw.ref.item_id}\n" if dc == "code" else ""
    return [_base(raw, text=(header + text)[:max_chars])]


# ---------------------------------------------------------------------------
def _pdf_text(data: bytes) -> str:
    from pypdf import PdfReader

    reader = PdfReader(io.BytesIO(data))
    pages = [p.extract_text() or "" for p in reader.pages]
    text = "\n\n".join(pages)
    # drop repeated export banners
    return re.sub(r"\n.*\|\s*page \d+\s*\|.*\n", "\n", text)


_NUM = re.compile(r"\b\d+(?:[.:/-]\d+)*\b")
_LEVEL = re.compile(r"\b(ERROR|CRITICAL|WARN(?:ING)?|FAIL(?:ED|URE)?|ALARM|-[0-3]-|-4-)\b", re.I)


def _log_digest(text: str, max_chars: int) -> str:
    lines = [ln for ln in text.splitlines() if ln.strip()]
    if len(text) <= max_chars:
        return text
    templates = Counter(_NUM.sub("#", ln.split(": ", 1)[-1])[:160] for ln in lines)
    important = [ln for ln in lines if _LEVEL.search(ln)]
    out = [
        f"Log digest: {len(lines)} lines.",
        f"First line: {lines[0][:300]}",
        f"Last line: {lines[-1][:300]}",
        "Most frequent message templates (count, template):",
    ]
    out += [f"{c:6d}  {t}" for t, c in templates.most_common(25)]
    out.append(f"Warning/error/alarm lines ({len(important)} total, first 120 shown):")
    out += [ln[:300] for ln in important[:120]]
    digest = "\n".join(out)
    return digest[:max_chars]


def _records_from_json(data: bytes) -> list[dict] | None:
    try:
        obj = json.loads(data)
    except json.JSONDecodeError:
        return None
    if isinstance(obj, list) and obj and isinstance(obj[0], dict):
        return obj
    if isinstance(obj, dict):  # paginated REST export: pick the largest list of objects
        lists = [v for v in obj.values() if isinstance(v, list) and v and isinstance(v[0], dict)]
        if lists:
            return max(lists, key=len)
    return None


def _parse_table(raw: RawItem, raw_dir: Path, catalog: Catalog) -> list[SourceItem]:
    raw_dir.mkdir(parents=True, exist_ok=True)
    fmt = raw.ref.format
    items: list[SourceItem] = []
    if fmt == "xlsx":
        import openpyxl

        wb = openpyxl.load_workbook(io.BytesIO(raw.content), read_only=True, data_only=True)
        for ws in wb.worksheets:
            rows = [r for r in ws.iter_rows(values_only=True) if any(c is not None for c in r)]
            if len(rows) < 2:  # README-style sheets become text
                note = "\n".join(" ".join(str(c) for c in r if c is not None) for r in rows)
                if note:
                    items.append(_base(raw, text=f"Sheet {ws.title}: {note}"))
                    items[-1].id += f"#{ws.title}"
                continue
            buf = io.StringIO()
            csv.writer(buf).writerows(rows)
            sub_id = f"{raw.ref.item_id}#{ws.title}"
            table = table_name_for(sub_id)
            path = raw_dir / f"{table}.csv"
            path.write_text(buf.getvalue())
            catalog.register_file(table, path, "csv")
            item = _base(raw, table_name=table)
            item.id += f"#{ws.title}"
            item.title = f"{item.title} / {ws.title}"
            items.append(item)
        return items

    table = table_name_for(raw.ref.item_id)
    if fmt == "csv":
        path = raw_dir / f"{table}.csv"
        path.write_bytes(raw.content)
        catalog.register_file(table, path, "csv")
    elif fmt in ("json", "jsonl"):
        path = raw_dir / f"{table}.jsonl"
        if fmt == "json":
            records = _records_from_json(raw.content)
            if records is None:  # not tabular after all: keep as a document
                return [_base(raw, text=raw.content.decode("utf-8", "replace")[:24000])]
            path.write_text("\n".join(json.dumps(r) for r in records))
        else:
            path.write_bytes(raw.content)
        catalog.register_file(table, path, "jsonl")
    else:
        return [_base(raw, text=raw.content.decode("utf-8", "replace")[:24000])]
    return [_base(raw, table_name=table)]
