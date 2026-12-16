"""File-drop connector: reads exported files from a folder.

This is the connector the sample pack uses. Each folder pattern is mapped in
``sources.yaml`` to the source system it imitates (PlanNet, Sauron, ...) and a
data class. When a real API connector exists for a system, its mapping is
removed here and a new connector entry takes over; agents do not change.

Optional sidecar metadata:
* ``index_files``: a JSON index listing items (for example the Confluence
  ``_space_index.json``) whose fields are attached to matching files.
* ``sidecars``: a path template (``{stem}``) for a per-item metadata file (for
  example the Sauron ``_metadata_catalogue``).
"""

from __future__ import annotations

import fnmatch
import json
from collections.abc import Iterable
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from nkp.connectors.base import register
from nkp.models import ItemRef, RawItem

_FORMAT_BY_SUFFIX = {
    ".pdf": "pdf",
    ".csv": "csv",
    ".json": "json",
    ".jsonl": "jsonl",
    ".xlsx": "xlsx",
    ".log": "log",
    ".py": "py",
    ".yaml": "yaml",
    ".yml": "yaml",
    ".md": "md",
    ".txt": "txt",
}


def _match(path: str, pattern: str) -> bool:
    return fnmatch.fnmatch(path, pattern)


@register("filedrop")
class FileDropConnector:
    def __init__(self, spec: dict[str, Any], base_dir: Path):
        self.name: str = spec["name"]
        self.root = (base_dir / spec["root"]).resolve()
        self.exclude: list[str] = spec.get("exclude", [])
        self.mappings: list[dict[str, Any]] = spec.get("mappings", [])
        self.index_files: list[dict[str, Any]] = spec.get("index_files", [])
        self.sidecars: list[dict[str, Any]] = spec.get("sidecars", [])
        self._index_cache: dict[str, dict[str, Any]] | None = None

    # -- helpers ---------------------------------------------------------
    def _mapping_for(self, rel: str) -> dict[str, Any] | None:
        for m in self.mappings:
            if _match(rel, m["match"]):
                return m
        return None

    def _index(self) -> dict[str, dict[str, Any]]:
        if self._index_cache is None:
            cache: dict[str, dict[str, Any]] = {}
            for idx in self.index_files:
                p = self.root / idx["file"]
                if not p.exists():
                    continue
                data = json.loads(p.read_text())
                for row in data.get(idx.get("list_key", "items"), []):
                    key = row.get(idx.get("key_field", "file"))
                    if key:
                        rel = str(Path(idx["file"]).parent / key)
                        cache[rel] = row
            self._index_cache = cache
        return self._index_cache

    def _sidecar_meta(self, rel: str) -> dict[str, Any]:
        out: dict[str, Any] = {}
        for sc in self.sidecars:
            if _match(rel, sc["match"]):
                p = self.root / sc["path"].format(stem=Path(rel).stem)
                if p.exists():
                    try:
                        out["catalogue"] = json.loads(p.read_text())
                    except json.JSONDecodeError:
                        pass
        return out

    # -- contract ----------------------------------------------------------
    def discover(self, since: datetime | None = None) -> Iterable[ItemRef]:
        if not self.root.exists():
            raise FileNotFoundError(f"filedrop root not found: {self.root}")
        for path in sorted(self.root.rglob("*")):
            if not path.is_file():
                continue
            rel = path.relative_to(self.root).as_posix()
            if any(_match(rel, pat) for pat in self.exclude):
                continue
            mapping = self._mapping_for(rel)
            if mapping is None:
                continue
            if since is not None:
                mtime = datetime.fromtimestamp(path.stat().st_mtime, tz=timezone.utc)
                if mtime <= since:
                    continue
            fmt = mapping.get("format") or _FORMAT_BY_SUFFIX.get(path.suffix.lower(), "txt")
            meta: dict[str, Any] = {"relative_path": rel}
            meta.update(mapping.get("metadata", {}))
            if rel in self._index():
                meta["index"] = self._index()[rel]
            meta.update(self._sidecar_meta(rel))
            location = meta.get("index", {}).get("source_url") or f"{self.name}/{rel}"
            yield ItemRef(
                connector=self.name,
                item_id=rel,
                source_system=mapping["source_system"],
                data_class=mapping["data_class"],
                location=location,
                format=fmt,
                metadata=meta,
            )

    def fetch(self, ref: ItemRef) -> RawItem:
        return RawItem(ref=ref, content=(self.root / ref.item_id).read_bytes())
