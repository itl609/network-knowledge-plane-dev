"""Domain registry.

Only the acronyms are used in code and data. The long names exist for prompts
and page titles. ``SHARED`` is not a domain: it holds knowledge that applies to
every domain (planning-wide policy, platform data quality, shared tooling).
Teams such as NPA (performance analytics) or Demand Forecast are recorded as
``team:<name>`` tags on entries, never as domains.
"""

from __future__ import annotations

DOMAINS: dict[str, str] = {
    "METRO": "Metro (access GEA, backhaul, metro aggregation)",
    "CDN": "Content Delivery Network (caches, CDN aggregation, offload)",
    "SC": "SuperCore (national backbone, core refresh)",
    "POP": "Point of Presence (TA, BNG, PR, AR at PoP sites)",
    "PNT": "Peering and Transit (PNI, IXP, transit contracts)",
    "MOBILE": "Mobile (mobile network; joining NDSS, may have no data yet)",
}

SHARED = "SHARED"
ALL_SCOPES: list[str] = [*DOMAINS.keys(), SHARED]

# Short codes for entry ids: METRO-RULE-0001
TYPE_CODES: dict[str, str] = {
    "fact": "FACT",
    "relationship": "REL",
    "rule": "RULE",
    "practice": "PRAC",
    "decision": "DEC",
    "definition": "DEF",
    "lesson": "LES",
    "issue": "ISS",
}

TEAMS = ["NPA", "FCST"]  # tagged as team:NPA, team:FCST


def domain_title(code: str) -> str:
    if code == SHARED:
        return "Shared (applies to all domains)"
    return DOMAINS.get(code, code)


def normalise_domain(value: str | None) -> str:
    """Map free-form LLM output onto a known scope, defaulting to SHARED."""
    if not value:
        return SHARED
    v = value.strip().upper().replace("&", "N").replace(" ", "")
    aliases = {
        "SUPERCORE": "SC",
        "CORE": "SC",
        "P&T": "PNT",
        "PNT": "PNT",
        "PEERINGANDTRANSIT": "PNT",
        "PEERING": "PNT",
        "TRANSIT": "PNT",
        "POINTOFPRESENCE": "POP",
        "CONTENTDELIVERYNETWORK": "CDN",
        "ALL": SHARED,
        "GLOBAL": SHARED,
        "CROSS-DOMAIN": SHARED,
    }
    v = aliases.get(v, v)
    return v if v in ALL_SCOPES else SHARED
