"""Connector contract.

A connector knows how to list and fetch items from one source system. It knows
nothing about knowledge, domains or LLMs. To add a real source (Confluence,
PlanNet, Sauron/Trino, BigQuery, Jira, GitHub), implement ``discover`` and
``fetch`` and register the class with ``@register("<type>")``. Then point a
``connectors:`` entry in ``sources.yaml`` at it. No agent code changes.
"""

from __future__ import annotations

from collections.abc import Iterable
from datetime import datetime
from pathlib import Path
from typing import Any, Protocol, runtime_checkable

import yaml

from nkp.models import ItemRef, RawItem


@runtime_checkable
class Connector(Protocol):
    name: str

    def discover(self, since: datetime | None = None) -> Iterable[ItemRef]:
        """List items available now (optionally only those changed since a time)."""
        ...

    def fetch(self, ref: ItemRef) -> RawItem:
        """Return the bytes and metadata of one item."""
        ...


_REGISTRY: dict[str, type] = {}


def register(type_name: str):
    def deco(cls: type) -> type:
        _REGISTRY[type_name] = cls
        return cls

    return deco


def build_connectors(sources_file: Path, base_dir: Path | None = None) -> tuple[list[Connector], dict[str, Any]]:
    """Instantiate every connector listed in ``sources.yaml``.

    Returns the connectors and the rest of the file (join keys, etc.).
    """
    # Import built-in connectors so they self-register.
    from nkp.connectors import filedrop  # noqa: F401

    spec = yaml.safe_load(Path(sources_file).read_text()) or {}
    base = base_dir or Path(sources_file).resolve().parent
    connectors: list[Connector] = []
    for entry in spec.get("connectors", []):
        if entry.get("enabled", True) is False:
            continue
        ctype = entry["type"]
        if ctype not in _REGISTRY:
            raise ValueError(
                f"Unknown connector type '{ctype}'. Known: {sorted(_REGISTRY)}. "
                "Implement it in nkp/connectors and decorate with @register."
            )
        connectors.append(_REGISTRY[ctype](entry, base))
    return connectors, {k: v for k, v in spec.items() if k != "connectors"}
